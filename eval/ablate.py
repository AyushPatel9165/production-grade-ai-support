"""Chunk-size and k ablations (EVAL-17).

The repo's headline retrieval numbers come from one configuration: 400-token chunks
retrieved at k=5. A single configuration cannot tell you whether the number is a property of
the *system* or of the *knob setting*, and "we used 400 because it felt right" is exactly the
kind of claim §14 exists to stop.

This runner re-ingests the same corpus at several chunk targets, rebuilds the index from
scratch for each, and scores the identical question set at several k values - so the report
answers two questions with measurements instead of intuition:

  * does chunk size move recall@k (and at what index cost)?
  * does k move recall, and how does latency pay for it?

Every configuration gets a fresh SQLite database. Nothing is reused between arms, because an
ablation that quietly reads the previous arm's chunks is not an ablation.

Usage:
    python -m eval.ablate --split dev --chunk-sizes 256 400 1024 --top-ks 3 5 8
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.metrics import mrr_at_k, ndcg_at_k, recall_at_k
from eval.provenance import provenance

REPORTS = Path("eval/reports")
RETRIEVE_DEPTH = 10


def _config_env(chunk_size: int, db_path: Path) -> dict[str, str]:
    return {
        "CHUNK_TARGET_TOKENS": str(chunk_size),
        "CHUNK_MIN_TOKENS": str(min(50, max(10, chunk_size // 4))),
        "CHUNK_MAX_TOKENS": str(max(chunk_size * 2, 200)),
        "STORE_BACKEND": "sqlite",
        "SQLITE_PATH": str(db_path),
    }


def _build(chunk_size: int, db_path: Path):
    """Fresh settings, fresh store, fresh index for one arm."""
    if db_path.exists():
        db_path.unlink()
    os.environ.update(_config_env(chunk_size, db_path))

    from app.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()

    from app.embed.base import get_embedder
    from app.ingest import ingest_corpus
    from app.store import open_store

    store = open_store(settings)
    store.reset()
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)

    started = time.perf_counter()
    report = ingest_corpus(settings, store, embedder, reset=False)
    ingest_s = time.perf_counter() - started

    from app.retrieval import Retriever

    retriever = Retriever(settings, store, embedder)
    return settings, store, retriever, report, ingest_s


def run(split: str, chunk_sizes: list[int], top_ks: list[int], dataset: str, mode: str) -> dict:
    questions = [q for q in load_dataset(dataset).split(split) if q.gold_doc_ids]
    arms: list[dict[str, object]] = []

    for chunk_size in chunk_sizes:
        db_path = Path(f"data/index/ablate_{chunk_size}.db")
        _settings, store, retriever, ingest_report, ingest_s = _build(chunk_size, db_path)
        counts = store.counts()

        rows: list[dict[str, object]] = []
        latencies: list[float] = []
        for question in questions:
            started = time.perf_counter()
            result = retriever.retrieve(question.question, mode=mode, top_k=RETRIEVE_DEPTH)
            latencies.append((time.perf_counter() - started) * 1000)
            ranked = [hit.doc_id for hit in result.hits]  # type: ignore[attr-defined]
            gold = frozenset(question.gold_doc_ids)
            row = {"id": question.id, "ranked_doc_ids": ranked}
            for k in top_ks:
                row[f"recall@{k}"] = recall_at_k(ranked, gold, k)
                row[f"mrr@{k}"] = mrr_at_k(ranked, gold, k)
                row[f"ndcg@{k}"] = ndcg_at_k(ranked, gold, k)
            rows.append(row)

        summary: dict[str, object] = {
            "chunk_target_tokens": chunk_size,
            "chunk_params": ingest_report.params,
            "documents": counts["documents"],
            "chunks": counts["chunks"],
            "dry_run_skip": False,
            "ingest_seconds": round(ingest_s, 1),
            "latency_p50_ms": round(statistics.median(latencies), 1),
            "latency_p95_ms": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1),
            "n_questions": len(questions),
            "mode": mode,
        }
        for k in top_ks:
            summary[f"recall@{k}"] = round(
                sum(float(r[f"recall@{k}"]) for r in rows) / len(rows), 4
            )
            summary[f"mrr@{k}"] = round(sum(float(r[f"mrr@{k}"]) for r in rows) / len(rows), 4)
            summary[f"ndcg@{k}"] = round(sum(float(r[f"ndcg@{k}"]) for r in rows) / len(rows), 4)
        arms.append({"summary": summary, "per_question": rows})
        if hasattr(store, "close"):
            store.close()
        print(
            f"chunk={chunk_size:>4}  chunks={counts['chunks']:>5}  "
            + "  ".join(f"r@{k}={summary[f'recall@{k}']:.4f}" for k in top_ks)
            + f"  ({ingest_s:.0f}s ingest)"
        )

    return {
        "split": split,
        "dataset": dataset,
        "mode": mode,
        "created_at": datetime.now(UTC).isoformat(),
        "retrieve_depth": RETRIEVE_DEPTH,
        "provenance": provenance(_settings),
        "chunk_sizes": chunk_sizes,
        "top_ks": top_ks,
        "arms": arms,
        "caveats": [
            "each arm re-indexes the corpus from scratch into its own SQLite file",
            "chunk size and k are swept independently; their interaction is not modelled",
            "one split only - the test split is not read here, so no tuning against it",
        ],
    }


def write_markdown(payload: dict, path: Path) -> None:
    top_ks = payload["top_ks"]
    lines = [
        f"# Chunk-size / k ablation ({payload['split']} split, {payload['mode']})",
        "",
        f"Generated {payload['created_at']} · dataset `{payload['dataset']}` · "
        f"{payload['arms'][0]['summary']['n_questions']} questions",
        "",
        "| chunk target | chunks | "
        + " | ".join(f"recall@{k}" for k in top_ks)
        + " | "
        + " | ".join(f"ndcg@{k}" for k in top_ks)
        + " | ingest (s) | p95 (ms) |",
        "|---:|---:|" + "---:|" * (2 * len(top_ks)) + "---:|---:|",
    ]
    for arm in payload["arms"]:
        s = arm["summary"]
        lines.append(
            f"| {s['chunk_target_tokens']} | {s['chunks']} | "
            + " | ".join(f"{s[f'recall@{k}']:.4f}" for k in top_ks)
            + " | "
            + " | ".join(f"{s[f'ndcg@{k}']:.4f}" for k in top_ks)
            + f" | {s['ingest_seconds']:.0f} | {s['latency_p95_ms']:.1f} |"
        )
    lines += ["", "Caveats:", ""] + [f"- {c}" for c in payload["caveats"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def merge_reports(paths: list[Path], out_dir: Path = REPORTS) -> tuple[Path, Path]:
    """Combine single-arm reports produced by separate processes.

    Each arm re-indexes the corpus, and on a 2 GB runner three ingests in one process do not
    fit. Running them one at a time and merging keeps the measurement identical while making
    the memory ceiling a non-issue.
    """
    payloads = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    first = payloads[0]
    for payload in payloads[1:]:
        for key in ("split", "dataset", "mode"):
            if payload[key] != first[key]:
                raise SystemExit(f"cannot merge reports with different {key}")
    merged = {
        **{k: first[k] for k in ("split", "dataset", "mode", "created_at", "retrieve_depth")},
        "provenance": first["provenance"],
        "chunk_sizes": sorted(
            arm["summary"]["chunk_target_tokens"] for p in payloads for arm in p["arms"]
        ),
        "top_ks": first["top_ks"],
        "arms": sorted(
            (arm for payload in payloads for arm in payload["arms"]),
            key=lambda arm: arm["summary"]["chunk_target_tokens"],
        ),
        "caveats": first["caveats"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    json_path = out_dir / f"ablation_{first['split']}_{stamp}_all.json"
    md_path = out_dir / f"ablation_{first['split']}_{stamp}_all.md"
    json_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    write_markdown(merged, md_path)
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chunk-size and k ablations (EVAL-17)")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument("--chunk-sizes", dest="chunk_sizes", type=int, nargs="+", default=None)
    parser.add_argument("--top-ks", dest="top_ks", type=int, nargs="+", default=None)
    parser.add_argument("--mode", default="hybrid", choices=["dense", "hybrid", "hybrid_rerank"])
    parser.add_argument(
        "--merge",
        nargs="+",
        default=None,
        help="merge per-arm reports written by separate runs instead of measuring",
    )
    args = parser.parse_args(argv)

    if args.merge:
        json_path, md_path = merge_reports([Path(p) for p in args.merge])
        print(f"wrote {json_path}\nwrote {md_path}")
        return 0

    chunk_sizes = args.chunk_sizes or [256, 400, 1024]
    top_ks = args.top_ks or [3, 5, 8]

    payload = run(args.split, chunk_sizes, top_ks, args.dataset, args.mode)
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    json_path = REPORTS / f"ablation_{args.split}_{stamp}.json"
    md_path = REPORTS / f"ablation_{args.split}_{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_markdown(payload, md_path)
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
