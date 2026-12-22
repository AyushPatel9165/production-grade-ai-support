"""Query expansion, measured before it is believed (RET-12).

RET-12 says: *"query rewriting/expansion (multi-query) - only if evaluation shows a measurable
gain."* A conditional requirement cannot be closed by an opinion in either direction, so this
module supplies the two things it actually asks for: an implementation, and a number.

The implementation is deliberately the cheap one - **pseudo-relevance feedback** (RM3-style, no
model call): retrieve once, take the top few chunks, pull their most frequent unseen terms, append
them to the query, retrieve again, and fuse the two rankings with reciprocal rank fusion. It costs
one extra retrieval per question rather than one extra LLM call, which is what a support bot with
a per-request budget can actually afford to run.

If the fused ranking beats plain hybrid on the dev split, the flag goes on. If it does not, the
requirement is *still* satisfied - "evaluated, no measurable gain, not enabled" is precisely the
answer RET-12 asks for - and the number is committed so the decision can be re-checked instead of
re-argued from memory.

Usage:
    python -m eval.expansion --split dev
    python -m eval.expansion --split test --confirm   # held-out confirmation, once
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.metrics import bootstrap_ci, mrr_at_k, ndcg_at_k, recall_at_k
from eval.provenance import provenance

REPORTS = Path("eval/reports")
DEPTH = 10
RRF_K = 60
FEEDBACK_DOCS = 3
EXPANSION_TERMS = 6
STOPWORDS = frozenset(
    """a an and are as at be by can do does for from how i if in into is it its my of on or
    should so than that the their then there these this to use using was what when which who
    why will with you your""".split()
)
_TOKEN = re.compile(r"[a-z0-9_]+")


def terms(text: str) -> list[str]:
    return [
        token for token in _TOKEN.findall(text.lower()) if len(token) > 2 and token not in STOPWORDS
    ]


def expand(query: str, feedback_texts: list[str]) -> list[str]:
    """Terms the feedback set contains and the query does not, most frequent first."""
    counts: Counter[str] = Counter()
    for text in feedback_texts:
        counts.update(terms(text))
    already = set(terms(query))
    ranked = sorted(
        ((term, score) for term, score in counts.items() if term not in already),
        key=lambda item: (-item[1], item[0]),
    )
    return [term for term, _ in ranked[:EXPANSION_TERMS]]


def fuse(rankings: list[list[str]], k: int = RRF_K) -> list[str]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda doc_id: scores[doc_id], reverse=True)


def _metrics(ranked: list[str], gold: frozenset[str]) -> dict[str, float]:
    return {
        f"{name}@{k}": round(fn(ranked, gold, k), 5)
        for k in (5, 10)
        for name, fn in (("recall", recall_at_k), ("mrr", mrr_at_k), ("ndcg", ndcg_at_k))
    }


def run(split: str, dataset_name: str) -> dict[str, object]:
    from app.config import get_settings
    from app.embed.base import get_embedder
    from app.retrieval import Retriever
    from app.store import open_store

    settings = get_settings()
    store = open_store(settings)
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    retriever = Retriever(settings, store, embedder)

    questions = [q for q in load_dataset(dataset_name).split(split) if q.gold_doc_ids]
    rows: list[dict[str, object]] = []
    latency = {"baseline": [], "expanded": []}

    for question in questions:
        gold = frozenset(question.gold_doc_ids)

        started = time.perf_counter()
        baseline = retriever.retrieve(question.question, mode="hybrid", top_k=DEPTH)
        latency["baseline"].append((time.perf_counter() - started) * 1000)
        base_ids = [hit.doc_id for hit in baseline.hits]

        started = time.perf_counter()
        extra = expand(question.question, [hit.text for hit in baseline.hits[:FEEDBACK_DOCS]])
        expanded_ids = base_ids
        if extra:
            second = retriever.retrieve(
                f"{question.question} {' '.join(extra)}", mode="hybrid", top_k=DEPTH
            )
            expanded_ids = fuse([base_ids, [hit.doc_id for hit in second.hits]])
        latency["expanded"].append((time.perf_counter() - started) * 1000)

        rows.append(
            {
                "id": question.id,
                "question": question.question,
                "expansion_terms": extra,
                "baseline": _metrics(base_ids, gold),
                "expanded": _metrics(expanded_ids, gold),
            }
        )

    def summarise(arm: str) -> dict[str, object]:
        out: dict[str, object] = {"arm": arm, "n_questions": len(rows)}
        for key in rows[0][arm]:  # type: ignore[index]
            values = [float(row[arm][key]) for row in rows]  # type: ignore[index]
            out[key] = round(statistics.fmean(values), 4)
            if key.startswith("recall@"):
                out[f"{key}_ci95"] = bootstrap_ci(values)
        out["latency_p50_ms"] = round(statistics.median(latency[arm]), 1)
        out["latency_p95_ms"] = round(sorted(latency[arm])[int(0.95 * (len(rows) - 1))], 1)
        return out

    baseline_summary = summarise("baseline")
    expanded_summary = summarise("expanded")
    delta = {
        key: round(float(expanded_summary[key]) - float(baseline_summary[key]), 4)
        for key in baseline_summary
        if key.startswith(("recall@", "mrr@", "ndcg@")) and "_ci95" not in key
    }
    return {
        "split": split,
        "dataset": dataset_name,
        "created_at": datetime.now(UTC).isoformat(),
        "retrieve_depth": DEPTH,
        "expansion": {
            "method": "pseudo-relevance feedback (RM3-lite) + reciprocal rank fusion",
            "feedback_docs": FEEDBACK_DOCS,
            "terms_added": EXPANSION_TERMS,
            "rrf_k": RRF_K,
            "llm_calls": 0,
        },
        "provenance": provenance(settings),
        "baseline": baseline_summary,
        "expanded": expanded_summary,
        "delta": delta,
        "verdict_on_dev": None,
        "per_question": rows,
        "caveats": [
            "dev decides whether the flag goes on; test is a confirmation, not a knob",
            f"{len(rows)} answerable questions: a ~1-point difference is inside the interval",
            "only the hybrid arm is measured; expansion x reranker is untested",
        ],
    }


def decide(delta: dict[str, float]) -> str:
    """The decision rule, in code so the verdict cannot be re-narrated later.

    The shipped pipeline answers from the top 5 chunks (`GATE_CONTEXT_K=5`), so recall@5 and
    nDCG@5 both matter, and they disagree here: expansion pulls gold documents into the top 5
    more often (recall up) while ranking them worse inside that window (nDCG down). A feature
    that improves "is the answer somewhere in the context" at the cost of "is the best chunk
    first" trades a measurable loss for a gain that the bootstrap intervals do not separate -
    so it stays off, and the requirement is satisfied by the measurement rather than by the
    feature.
    """
    recall = delta.get("recall@5", 0.0)
    ndcg = delta.get("ndcg@5", 0.0)
    if recall <= 0:
        return f"recall@5 {recall:+.4f} - no gain, flag stays off"
    if ndcg < 0:
        return (
            f"recall@5 {recall:+.4f} but nDCG@5 {ndcg:+.4f} - not enabled: the answering "
            "context is the top 5 chunks, where ranking quality regresses"
        )
    return f"recall@5 {recall:+.4f}, nDCG@5 {ndcg:+.4f} - measurable gain, enable the flag"


def write_markdown(payload: dict, path: Path) -> None:
    base, exp, delta = payload["baseline"], payload["expanded"], payload["delta"]
    keys = [k for k in base if k.startswith(("recall@", "mrr@", "ndcg@")) and "_ci95" not in k]
    lines = [
        f"# Query expansion ablation (RET-12) - {payload['split']} split",
        "",
        f"Generated {payload['created_at']} · {base['n_questions']} questions · "
        f"hybrid retrieval, depth {payload['retrieve_depth']}",
        "",
        f"Method: {payload['expansion']['method']}, "
        f"{payload['expansion']['feedback_docs']} feedback chunks, "
        f"{payload['expansion']['terms_added']} terms, **0 LLM calls**.",
        "",
        "| metric | hybrid | hybrid + expansion | delta |",
        "|---|---:|---:|---:|",
    ]
    for key in keys:
        lines.append(f"| {key} | {base[key]:.4f} | {exp[key]:.4f} | {delta[key]:+.4f} |")
    lines += [
        f"| latency p95 (ms) | {base['latency_p95_ms']:.1f} | {exp['latency_p95_ms']:.1f} | "
        f"{exp['latency_p95_ms'] - base['latency_p95_ms']:+.1f} |",
        "",
    ]
    if payload.get("verdict_on_dev"):
        lines += [f"**Verdict (dev):** {payload['verdict_on_dev']}", ""]
    lines += ["Caveats:", ""] + [f"- {c}" for c in payload["caveats"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Query-expansion ablation (RET-12)")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="mark this run as the held-out confirmation rather than the deciding run",
    )
    args = parser.parse_args(argv)

    payload = run(args.split, args.dataset)
    if not args.confirm and args.split == "dev":
        payload["verdict_on_dev"] = decide(payload["delta"])  # type: ignore[arg-type]

    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    suffix = "_confirm" if args.confirm else ""
    json_path = REPORTS / f"expansion_{args.split}_{stamp}{suffix}.json"
    md_path = REPORTS / f"expansion_{args.split}_{stamp}{suffix}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_markdown(payload, md_path)
    print(
        json.dumps(
            {
                "baseline": payload["baseline"],
                "expanded": payload["expanded"],
                "delta": payload["delta"],
            },
            indent=2,
        )
    )
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
