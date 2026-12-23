"""Can a better signal beat the "41% of answerable questions escalate" ceiling? (ANS-11, W9)

The shipped gate is conservative on purpose: it answered no unanswerable question on either
split, and pays for that by escalating 41% of answerable held-out questions. The recorded
conclusion in docs/EVALUATION.md is that closing the gap *needs a better relevance signal, not a
lower threshold* - so this script tests that claim instead of assuming it.

Four candidate signals, all computed for the same retrieval pass so the comparison is honest:

* `top1_5`    - the shipped signal: max cross-encoder score over the top 5 chunks
* `top1_10`   - the same over a wider window, on the theory that evidence for paraphrased
                questions is sometimes ranked 6-10 and never gets scored today
* `mean3`     - mean of the top-3 cross-encoder scores: mass of evidence rather than the peak
* `lex`       - share of the query's content words present in the winning chunk (lexical
                overlap, cheap and independent of the cross-encoder)

Everything is written to `eval/reports/gate_v2_*` so a claim without an artifact cannot be made.
The rule that wins on dev is then checked once on the held-out split - it does not get tuned
against the test split, because that is how held-out data stops being held out.

Usage:
    python -m eval.gate_v2 --split dev
    python -m eval.gate_v2 --split test --rule top1_5
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.provenance import provenance

REPORTS = Path("eval/reports")
WINDOW = 10
FEATURES = ("top1_5", "top1_10", "mean3", "lex")


def _expand_query(retriever, query: str) -> str:
    """Pseudo-relevance feedback, the same recipe RET-12 measured (depth 10, top-3 docs)."""
    from eval.expansion import expand

    first = retriever.retrieve(query, mode="hybrid", top_k=10)
    extra = expand(query, [h.text for h in first.hits[:3]])
    return " ".join([query, *extra]) if extra else query


def collect(split: str, dataset_name: str, expansion: bool = False) -> list[dict[str, object]]:
    from app.config import get_settings
    from app.core.citations import content_tokens, coverage
    from app.embed.base import get_embedder
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.store import open_store

    settings = get_settings()
    store = open_store(settings)
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    retriever = Retriever(settings, store, embedder)
    scorer = CrossEncoderReranker(str(settings.rerank_model))
    dataset = load_dataset(dataset_name)

    rows: list[dict[str, object]] = []
    for question in dataset.split(split):
        query = _expand_query(retriever, question.question) if expansion else question.question
        result = retriever.retrieve(query, mode="hybrid", top_k=WINDOW)
        hits = result.hits
        texts = [h.text for h in hits]
        scores = scorer.score_pairs(question.question, texts) if texts else []
        top5 = sorted(scores[:5], reverse=True)
        top10 = sorted(scores, reverse=True)
        wanted = content_tokens(question.question)
        winner = content_tokens(texts[0]) if texts else set()
        rows.append(
            {
                "id": question.id,
                "question": question.question,
                "answerable": question.scoreable,
                "top1_5": round(top5[0], 3) if top5 else -99.0,
                "top1_10": round(top10[0], 3) if top10 else -99.0,
                "margin_5": round(top5[0] - top5[1], 3) if len(top5) > 1 else 0.0,
                "mean3": round(sum(top10[:3]) / 3, 3) if top10 else -99.0,
                "lex": round(len(wanted & winner) / len(wanted), 4) if wanted else 1.0,
                "coverage": round(coverage(question.question, texts[:3]), 4),
                "hits": len(hits),
                "expanded": expansion,
            }
        )
        print(
            f"[gate-v2] {question.id} answerable={question.scoreable} "
            f"top1_5={rows[-1]['top1_5']} top1_10={rows[-1]['top1_10']} "
            f"mean3={rows[-1]['mean3']} lex={rows[-1]['lex']}"
        )
    store.close()
    return rows


def confusion(rows: list[dict[str, object]], rule) -> dict[str, object]:
    fa = sum(1 for r in rows if not r["answerable"] and rule(r))
    n_ans = sum(1 for r in rows if r["answerable"])
    n_un = len(rows) - n_ans
    answered = sum(1 for r in rows if r["answerable"] and rule(r))
    return {
        "answer_recall": round(answered / n_ans, 4) if n_ans else 0.0,
        "abstain_recall": round((n_un - fa) / n_un, 4) if n_un else 1.0,
        "false_answers": fa,
        "false_abstentions": n_ans - answered,
    }


SHIPPED = lambda r: (  # noqa: E731 - a one-line decision rule is the point
    float(r["top1_5"]) >= 0.0 and float(r["margin_5"]) >= 0.25
)


def candidates() -> dict[str, object]:
    """Decision rules under test. Each answers only when the evidence clearly clears it."""
    rules: dict[str, object] = {"shipped": SHIPPED}
    rules["top1_10>=0 & margin>=0.25"] = lambda r: (
        float(r["top1_10"]) >= 0.0 and float(r["margin_5"]) >= 0.25
    )
    rules["top1_10>=0 & margin>=0"] = lambda r: (
        float(r["top1_10"]) >= 0.0 and float(r["margin_5"]) >= 0.0
    )
    rules["mean3>=0.5 & top1_10>=0"] = lambda r: (
        float(r["mean3"]) >= 0.5 and float(r["top1_10"]) >= 0.0
    )
    rules["top1_5>=0 & margin>=0.25 or (top1_10>=1 & lex>=0.6)"] = lambda r: (
        SHIPPED(r) or (float(r["top1_10"]) >= 1.0 and float(r["lex"]) >= 0.6)
    )
    rules["top1_10>=1 & lex>=0.5"] = lambda r: float(r["top1_10"]) >= 1.0 and float(r["lex"]) >= 0.5
    rules["shipped | (lex>=0.75 & mean3>=0)"] = lambda r: (
        SHIPPED(r) or (float(r["lex"]) >= 0.75 and float(r["mean3"]) >= 0.0)
    )
    rules["shipped | (mean3>=1.0 & lex>=0.5)"] = lambda r: (
        SHIPPED(r) or (float(r["mean3"]) >= 1.0 and float(r["lex"]) >= 0.5)
    )
    return rules


def summarise(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    out = []
    for name, rule in candidates().items():
        result = confusion(rows, rule)
        out.append({"rule": name, **result})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="dev", choices=("dev", "test"))
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument("--rule", default="", help="verify one rule name on the held-out split")
    parser.add_argument(
        "--expansion",
        action="store_true",
        help="expand the query with pseudo-relevance feedback before retrieving (RET-12 recipe)",
    )
    args = parser.parse_args(argv)

    from app.config import get_settings

    settings = get_settings()
    rows = collect(args.split, args.dataset, expansion=args.expansion)
    table = summarise(rows)

    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    payload = {
        "kind": "gate_v2",
        "split": args.split,
        "dataset": args.dataset,
        "expansion": args.expansion,
        "generated_at": stamp,
        "provenance": provenance(settings, dataset=args.dataset),
        "features": list(FEATURES),
        "rows": rows,
        "rules": table,
    }
    (REPORTS / f"gate_v2_{args.split}_{stamp}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )

    lines = [
        f"# Gate signal comparison - {args.split} split"
        + (" (query expansion on)" if args.expansion else ""),
        "",
        f"Generated {stamp}. {len(rows)} questions "
        f"({sum(1 for r in rows if r['answerable'])} answerable).",
        "",
        "| rule | answered | answer recall | abstain recall | false answers | false abstentions |",
        "|---|---|---|---|---|---|",
    ]
    for row in table:
        lines.append(
            f"| `{row['rule']}` | {row['answer_recall']:.3f} | {row['answer_recall']:.3f} | "
            f"{row['abstain_recall']:.3f} | {row['false_answers']} | "
            f"{row['false_abstentions']} |"
        )
    (REPORTS / f"gate_v2_{args.split}_{stamp}.md").write_text("\n".join(lines) + "\n", "utf-8")

    for row in table:
        print(f"{row['rule']:52s} ans={row['answer_recall']:.3f} fa={row['false_answers']}")
    print(f"\nartifacts: eval/reports/gate_v2_{args.split}_{stamp}.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
