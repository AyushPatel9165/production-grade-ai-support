"""Retrieval evaluation runner.

Produces a committed artifact per run: JSON (full, per question) + Markdown table
for the README. Nothing here invents a number: every metric comes from a
recorded run and the artifact carries the config that produced it (EVAL-13).

Usage:
    python -m eval.run --split dev --modes dense hybrid hybrid_rerank
    python -m eval.run --split test --modes hybrid_rerank --tag final
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.metrics import bootstrap_ci, mean, mrr_at_k, ndcg_at_k, percentile, recall_at_k
from eval.provenance import provenance

REPORTS = Path("eval/reports")
MODES = ("dense", "hybrid", "hybrid_rerank")
EVAL_TOP_K = 10  # retrieve 10, then score @5 and @10 from the same ranking


def _git_sha() -> str:
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            or "unknown"
        )
    except Exception:
        return "unknown"


def evaluate_mode(retriever, questions, mode: str) -> dict[str, object]:
    per_question: list[dict[str, object]] = []
    latencies: list[float] = []

    for q in questions:
        result = retriever.retrieve(q.question, mode=mode, top_k=EVAL_TOP_K)  # type: ignore[arg-type]
        # Doc-level metrics: a document ranks by its best-placed chunk, so three
        # chunks of the same page cannot triple-count as three relevant hits.
        ranked = list(dict.fromkeys(hit.doc_id for hit in result.hits))
        gold = frozenset(q.gold_doc_ids)
        latencies.append(float(result.timings_ms.get("total", 0.0)))
        record: dict[str, object] = {
            "id": q.id,
            "question": q.question,
            "category": q.category,
            "split": q.split,
            "scoreable": q.scoreable,
            "gold_doc_ids": list(q.gold_doc_ids),
            "ranked_doc_ids": ranked,
            "first_relevant_rank": next(
                (i for i, d in enumerate(ranked, start=1) if d in gold), None
            ),
            "degraded": result.degraded,
            "timings_ms": result.timings_ms,
        }
        if q.scoreable:
            record.update(
                {
                    "recall@5": recall_at_k(ranked, gold, 5),
                    "recall@10": recall_at_k(ranked, gold, 10),
                    "mrr@5": mrr_at_k(ranked, gold, 5),
                    "ndcg@5": ndcg_at_k(ranked, gold, 5),
                }
            )
        per_question.append(record)

    scored = [r for r in per_question if r["scoreable"]]
    summary: dict[str, object] = {
        "mode": mode,
        "n_questions": len(per_question),
        "n_scored": len(scored),
        "recall@5": round(mean([float(r["recall@5"]) for r in scored]), 4),
        "recall@10": round(mean([float(r["recall@10"]) for r in scored]), 4),
        "mrr@5": round(mean([float(r["mrr@5"]) for r in scored]), 4),
        "ndcg@5": round(mean([float(r["ndcg@5"]) for r in scored]), 4),
        "latency_p50_ms": round(percentile(latencies, 50), 1),
        "latency_p95_ms": round(percentile(latencies, 95), 1),
        "degraded_runs": sum(1 for r in per_question if r["degraded"]),
        "failures": sum(1 for r in scored if r["first_relevant_rank"] is None),
    }
    for metric in ("recall@5", "mrr@5", "ndcg@5"):
        lo, hi = bootstrap_ci([float(r[metric]) for r in scored])
        summary[f"{metric}_ci95"] = [lo, hi]
    return {"summary": summary, "per_question": per_question}


def _markdown(report: dict[str, object]) -> str:
    modes = report["modes"]  # type: ignore[index]
    lines = [
        f"# Retrieval evaluation - {report['dataset']['version']} ({report['split']} split)",  # type: ignore[index]
        "",
        f"- run id: `{report['run_id']}`",
        f"- dataset sha256: `{report['dataset']['sha256'][:16]}`",  # type: ignore[index]
        f"- git: `{report['git_sha']}`",
        f"- store: `{report['config']['store_backend']}`,"
        f" embeddings: `{report['config']['embedding_model']}`",
        f"- questions scored: {report['counts']['answerable']} answerable of "
        f"{report['counts']['questions']} in this split "
        f"(dataset: {report['dataset']['counts']['total']} questions)",
        "",
        "| metric | " + " | ".join(modes) + " |",
        "|---|" + "---:|" * len(modes),
    ]
    for key, label in [
        ("recall@5", "Recall@5"),
        ("recall@10", "Recall@10"),
        ("mrr@5", "MRR@5"),
        ("ndcg@5", "nDCG@5"),
        ("latency_p50_ms", "latency p50 (ms)"),
        ("latency_p95_ms", "latency p95 (ms)"),
        ("failures", "questions with no relevant hit in top-10"),
    ]:
        row = " | ".join(str(report["modes"][m]["summary"][key]) for m in modes)  # type: ignore[index]
        lines.append(f"| {label} | {row} |")
    lines += ["", "## Biggest misses (hybrid_rerank)", ""]
    misses = [
        r
        for r in report["modes"].get("hybrid_rerank", {}).get("per_question", [])  # type: ignore[union-attr]
        if r["scoreable"] and r["first_relevant_rank"] is None
    ]
    if not misses:
        lines.append("None - every scored question had a relevant chunk in the top 10.")
    for r in misses[:10]:
        lines.append(f"- `{r['id']}` {r['question']}")
        lines.append(f"  - gold: {r['gold_doc_ids'][0]}")
        lines.append(f"  - retrieved: {', '.join(r['ranked_doc_ids'][:3])}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run retrieval evaluation")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--modes", nargs="+", default=list(MODES), choices=list(MODES))
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument("--tag", default="", help="suffix for the artifact name")
    parser.add_argument(
        "--force-rerank",
        action="store_true",
        help="enable the reranker for the hybrid_rerank mode even when FEATURE_RERANK=false "
        "(used for the ablation, which must measure the reranker itself)",
    )
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.embed.base import get_embedder
    from app.retrieval import Retriever
    from app.store import open_store

    settings = get_settings()
    if args.force_rerank:
        settings.feature_rerank = True  # ablation: measure the reranker, not the flag
    dataset = load_dataset(args.dataset)
    questions = [q for q in dataset.split(args.split)]
    if not questions:
        print(f"no questions in split {args.split!r}", file=sys.stderr)
        return 1

    store = open_store(settings)
    counts = store.counts()
    if counts["chunks"] == 0:
        print("index is empty - run `python -m app.cli ingest` first", file=sys.stderr)
        return 1
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    retriever = Retriever(settings, store, embedder)

    started = datetime.now(UTC)
    run_id = f"{args.split}_{started.strftime('%Y%m%dT%H%M%SZ')}" + (
        f"_{args.tag}" if args.tag else ""
    )

    results = {}
    for mode in args.modes:
        print(f"[eval] mode={mode} on {len(questions)} questions ...", flush=True)
        results[mode] = evaluate_mode(retriever, questions, mode)
        s = results[mode]["summary"]
        print(
            f"[eval]   recall@5={s['recall@5']} mrr@5={s['mrr@5']} ndcg@5={s['ndcg@5']} "  # type: ignore[index]
            f"p95={s['latency_p95_ms']}ms",  # type: ignore[index]
            flush=True,
        )

    report = {
        "run_id": run_id,
        "created_at": started.isoformat(timespec="seconds"),
        "provenance": provenance(settings, dataset=args.dataset),
        "split": args.split,
        "counts": {
            "questions": len(questions),
            "answerable": sum(1 for q in questions if q.scoreable),
            "unanswerable": sum(1 for q in questions if not q.scoreable),
        },
        "git_sha": _git_sha(),
        "dataset": {
            "version": dataset.version,
            "sha256": dataset.sha256,
            "counts": dataset.counts(),
        },
        "config": {
            "store_backend": store.backend,
            "embedding_model": embedder.name,
            "retrieval": settings.retrieval_params,
            "chunk_params": settings.chunk_params,
            "index": {**counts, "meta": store.get_index_meta()},
        },
        "modes": results,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS / f"retrieval_{run_id}.json"
    md_path = REPORTS / f"retrieval_{run_id}.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(_markdown(report), encoding="utf-8")

    print(f"[eval] wrote {json_path} and {md_path}")
    store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
