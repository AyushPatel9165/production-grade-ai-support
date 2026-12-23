"""Calibrate the grounding gate on the dev split (RET-13, ANS-11).

The gate decides "answer or abstain". Its thresholds are measured, not guessed:
this script records the relevance / margin / coverage signals for every question
in a split, sweeps the thresholds, and writes an artifact with the chosen values
and the balanced accuracy they achieve.

Method:
  * choose on **dev**, verify on the held-out **test** split (`--use-dev`);
  * balanced accuracy is the objective, because false answers and false
    abstentions are both failures for a support assistant;
  * the "theoretical" boundary of an MS MARCO cross-encoder (`relevance >= 0`) is
    reported alongside the fitted choice, so an over-fitted threshold on a small
    sample is visible rather than hidden.

Usage:
    python -m eval.gate --split dev                 # calibrate
    python -m eval.gate --split test --use-dev      # held-out verification
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.metrics import mean
from eval.provenance import provenance

REPORTS = Path("eval/reports")
SIGNALS_DIR = REPORTS  # one signals file per split: gate_signals_<split>.json
COVERAGE_GRID = (0.0, 0.2, 0.3)
MARGIN_GRID = (0.0, 0.25, 0.3, 0.5)


def collect_signals(
    split: str, dataset_name: str, mode: str | None = None
) -> list[dict[str, object]]:
    """Run retrieval + cross-encoder scoring for every question.

    `mode` defaults to the mode the *service* is configured with. Hardcoding
    "hybrid" here was a measurement bug: the calibration could then never score
    the configuration that actually ships, so a change to RETRIEVAL_MODE moved
    the service and the number that claims to describe it in opposite
    directions.
    """
    from app.config import get_settings
    from app.core.citations import coverage
    from app.embed.base import get_embedder
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.store import open_store

    settings = get_settings()
    retrieve_mode = mode or str(settings.retrieval_mode)
    store = open_store(settings)
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    retriever = Retriever(settings, store, embedder)
    scorer = CrossEncoderReranker(str(settings.rerank_model))
    dataset = load_dataset(dataset_name)

    rows: list[dict[str, object]] = []
    for question in dataset.split(split):
        result = retriever.retrieve(question.question, mode=retrieve_mode, top_k=5)
        texts = [h.text for h in result.hits]
        scores = sorted(scorer.score_pairs(question.question, texts), reverse=True) if texts else []
        rows.append(
            {
                "id": question.id,
                "question": question.question,
                "answerable": question.scoreable,
                "top1": round(scores[0], 3) if scores else -99.0,
                "top2": round(scores[1], 3) if len(scores) > 1 else -99.0,
                "margin": round(scores[0] - scores[1], 3) if len(scores) > 1 else 0.0,
                "coverage": round(coverage(question.question, texts[:3]), 4),
                "hits": len(result.hits),
            }
        )
        print(
            f"[gate] {question.id} answerable={question.scoreable} "
            f"top1={rows[-1]['top1']} margin={rows[-1]['margin']} cov={rows[-1]['coverage']}"
        )
    store.close()
    SIGNALS_DIR.mkdir(parents=True, exist_ok=True)
    signals_path = SIGNALS_DIR / f"gate_signals_{split}.json"
    signals_path.write_text(json.dumps({"split": split, "rows": rows}, indent=2), encoding="utf-8")
    return rows


def score_thresholds(
    rows: list[dict[str, object]], t_rel: float, t_cov: float, t_margin: float
) -> dict[str, object]:
    tp = fp = tn = fn = 0
    for row in rows:
        answered = (
            float(row["top1"]) >= t_rel  # type: ignore[arg-type]
            and float(row["coverage"]) >= t_cov  # type: ignore[arg-type]
            and float(row["margin"]) >= t_margin  # type: ignore[arg-type]
        )
        answerable = bool(row["answerable"])
        if answerable and answered:
            tp += 1
        elif answerable:
            fn += 1
        elif answered:
            fp += 1
        else:
            tn += 1
    answer_recall = tp / (tp + fn) if (tp + fn) else 0.0
    abstain_recall = tn / (tn + fp) if (tn + fp) else 0.0
    return {
        "t_rel": t_rel,
        "t_cov": t_cov,
        "t_margin": t_margin,
        "balanced_accuracy": round((answer_recall + abstain_recall) / 2, 4),
        "answer_recall": round(answer_recall, 4),
        "abstain_recall": round(abstain_recall, 4),
        "false_abstain": fn,
        "false_answer": fp,
    }


def weighted_cost(
    metrics: dict[str, object], n_answerable: int, n_unanswerable: int, w_false_answer: float
) -> float:
    """Cost per query: a wrong answer is worse than a needless escalation.

    Normalised per class so that a split with few negatives is not dominated by
    the answerable majority.
    """
    fa = float(metrics["false_abstain"]) / max(1, n_answerable)  # type: ignore[arg-type]
    fw = float(metrics["false_answer"]) / max(1, n_unanswerable)  # type: ignore[arg-type]
    return round(fa + w_false_answer * fw, 4)


def sweep(
    rows: list[dict[str, object]],
    w_false_answer: float = 3.0,
    max_false_answers: int = 1,
) -> list[dict[str, object]]:
    rel_grid = sorted({round(float(r["top1"]), 2) for r in rows} | {-1.0, 0.0, 1.0, 2.0})
    results: list[dict[str, object]] = []
    for t_rel in rel_grid:
        for t_cov in COVERAGE_GRID:
            for t_margin in MARGIN_GRID:
                results.append(score_thresholds(rows, t_rel, t_cov, t_margin))
    n_answerable = sum(1 for r in rows if r["answerable"])
    n_unanswerable = sum(1 for r in rows if not r["answerable"])
    for row in results:
        row["cost"] = weighted_cost(row, n_answerable, n_unanswerable, w_false_answer)

    within_budget = [r for r in results if int(r["false_answer"]) <= max_false_answers]  # type: ignore[arg-type]
    pool = within_budget or results

    # Objective: maximise balanced accuracy inside the false-answer budget; break
    # ties toward the model's theoretical boundary (0.0) so the threshold is not an
    # artefact of a small sample.
    pool.sort(
        key=lambda r: (
            -float(r["balanced_accuracy"]),  # type: ignore[arg-type]
            abs(float(r["t_rel"])),  # type: ignore[arg-type]
            float(r["cost"]),  # type: ignore[arg-type]
        )
    )
    return pool


def _write_markdown(payload: dict[str, object], path: Path) -> None:
    metrics = payload["metrics"]  # type: ignore[index]
    chosen = payload["chosen"]  # type: ignore[index]
    lines = [
        f"# Gate calibration - {payload['split']} split",
        "",
        f"- dataset: `{payload['dataset']}`, {payload['n_questions']} questions "
        f"({payload['n_answerable']} answerable, {payload['n_unanswerable']} unanswerable)",
        f"- mean top-1 cross-encoder relevance: answerable "
        f"**{payload['mean_top1_answerable']}**, "
        f"unanswerable **{payload['mean_top1_unanswerable']}**",
        f"- thresholds: relevance_min **{chosen['relevance_min']}**, "  # type: ignore[index]
        f"coverage_min **{chosen['coverage_min']}**, margin_min **{chosen['margin_min']}**",  # type: ignore[index]
        f"- balanced accuracy **{metrics['balanced_accuracy']}** "  # type: ignore[index]
        f"(answer recall {metrics['answer_recall']}, "  # type: ignore[index]
        f"abstain recall {metrics['abstain_recall']})",  # type: ignore[index]
        f"- false abstentions {metrics['false_abstain']}, "  # type: ignore[index]
        f"false answers {metrics['false_answer']}",  # type: ignore[index]
        f"- selection: {payload['objective']['selection']}",  # type: ignore[index]
        "",
        "| candidate | relevance_min | coverage_min | margin_min | balanced acc | p05 |"
        " answer recall | abstain recall | false abstain | false answer |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in payload["sweep_top"]:  # type: ignore[index]
        bootstrap = row.get("bootstrap") or {}
        lines.append(
            f"| {row.get('name', '-')} | {row.get('t_rel', row.get('relevance_min'))} | "
            f"{row.get('t_cov', row.get('coverage_min'))} | "
            f"{row.get('t_margin', row.get('margin_min'))} | "
            f"{row['balanced_accuracy']} | {bootstrap.get('p05', '-')} | "
            f"{row['answer_recall']} | {row['abstain_recall']} | "
            f"{row['false_abstain']} | {row['false_answer']} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _get_settings() -> object:
    from app.config import get_settings

    return get_settings()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate the grounding gate")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument(
        "--use-dev", action="store_true", help="apply dev thresholds (held-out check)"
    )
    parser.add_argument(
        "--mode",
        default=None,
        choices=["dense", "hybrid", "hybrid_rerank"],
        help="retrieval mode to calibrate against (default: the configured RETRIEVAL_MODE)",
    )
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="compare candidate thresholds with a seeded bootstrap on recorded signals",
    )
    parser.add_argument(
        "--max-false-answers",
        type=int,
        default=1,
        help="hard safety budget: wrong answers tolerated on this split (default 1)",
    )
    parser.add_argument(
        "--w-false-answer",
        type=float,
        default=3.0,
        help="cost of a wrong answer relative to a needless abstention (default 3.0)",
    )
    args = parser.parse_args(argv)

    if args.bootstrap:
        signals_path = REPORTS / f"gate_signals_{args.split}.json"
        if not signals_path.is_file():
            print(f"run `python -m eval.gate --split {args.split}` first", file=sys.stderr)
            return 1
        rows = json.loads(signals_path.read_text(encoding="utf-8"))["rows"]
        comparison = compare_candidates(rows)
        settings = _get_settings()
        payload = {
            "split": args.split,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "provenance": provenance(settings),
            "n_questions": len(rows),
            "selection": "highest 5th percentile of bootstrap balanced accuracy on this split",
            "candidates": comparison,
        }
        path = REPORTS / f"gate_robustness_{args.split}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        lines = [
            f"# Gate robustness - {args.split} split (bootstrap, n={len(rows)})",
            "",
            "| candidate | relevance | coverage | margin | balanced acc | p05 | p50 | p95 |"
            " ans R | abst R | FA | FW |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for c in comparison:
            b = c["bootstrap"]
            lines.append(
                f"| {c['name']} | {c['relevance_min']} | {c['coverage_min']} | "
                f"{c['margin_min']} | {c['balanced_accuracy']} | {b['p05']} | {b['p50']} | "
                f"{b['p95']} | {c['answer_recall']} | {c['abstain_recall']} | "
                f"{c['false_abstain']} | {c['false_answer']} |"
            )
        (REPORTS / f"gate_robustness_{args.split}.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        print(json.dumps(comparison, indent=2)[:1800])
        print(f"wrote {path}")
        return 0

    rows = collect_signals(args.split, args.dataset, mode=args.mode)

    if args.use_dev:
        dev_path = REPORTS / "gate_calibration_dev.json"
        if not dev_path.is_file():
            print("run `python -m eval.gate --split dev` first", file=sys.stderr)
            return 1
        chosen = json.loads(dev_path.read_text(encoding="utf-8"))["chosen"]
        best = score_thresholds(
            rows,
            float(chosen["relevance_min"]),
            float(chosen["coverage_min"]),
            float(chosen["margin_min"]),
        )
        suffix = "test_verify"
        top10 = [best]
    else:
        comparison = compare_candidates(rows)
        chosen_candidate = comparison[0]
        best = {
            "t_rel": chosen_candidate["relevance_min"],
            "t_cov": chosen_candidate["coverage_min"],
            "t_margin": chosen_candidate["margin_min"],
            **{
                k: chosen_candidate[k]
                for k in (
                    "balanced_accuracy",
                    "answer_recall",
                    "abstain_recall",
                    "false_abstain",
                    "false_answer",
                )
            },
        }
        top10 = comparison
        suffix = args.split

    payload: dict[str, object] = {
        "split": args.split,
        "dataset": args.dataset,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provenance": provenance(_get_settings()),
        "n_questions": len(rows),
        "n_answerable": sum(1 for r in rows if r["answerable"]),
        "n_unanswerable": sum(1 for r in rows if not r["answerable"]),
        "chosen": {
            "relevance_min": best["t_rel"],
            "coverage_min": best["t_cov"],
            "margin_min": best["t_margin"],
        },
        "metrics": {k: v for k, v in best.items() if not k.startswith("t_")},
        "sweep_top": top10,
        "objective": {
            "selection": (
                "highest 5th percentile of bootstrap balanced accuracy (seeded, 2000 "
                "iterations) among pre-registered candidates; the point estimate is "
                "reported but not selected on"
            ),
            "reported_cost": "false_abstain_rate + w * false_answer_rate",
            "w_false_answer": args.w_false_answer,
        },
        "mean_top1_answerable": round(mean([float(r["top1"]) for r in rows if r["answerable"]]), 3),
        "mean_top1_unanswerable": round(
            mean([float(r["top1"]) for r in rows if not r["answerable"]]), 3
        ),
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS / f"gate_calibration_{suffix}.json"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _write_markdown(payload, REPORTS / f"gate_calibration_{suffix}.md")

    print(json.dumps({"chosen": payload["chosen"], "metrics": payload["metrics"]}, indent=2))
    print(f"wrote {json_path}")
    return 0


def bootstrap_balanced_accuracy(
    rows: list[dict[str, object]],
    t_rel: float,
    t_cov: float,
    t_margin: float,
    *,
    iterations: int = 2000,
    seed: int = 42,
) -> dict[str, float]:
    """Resample the dev rows to see how much a threshold's score is noise.

    Selecting the best of ~200 grid points on 56 questions is a machine for
    overfitting; the 5th percentile of the bootstrap distribution is what we pick
    on, not the point estimate.
    """
    import random

    rng = random.Random(seed)  # noqa: S311 - deterministic bootstrap, not crypto
    n = len(rows)
    scores: list[float] = []
    for _ in range(iterations):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        metrics = score_thresholds(sample, t_rel, t_cov, t_margin)
        scores.append(float(metrics["balanced_accuracy"]))
    scores.sort()
    return {
        "mean": round(mean(scores), 4),
        "p05": round(scores[int(0.05 * iterations)], 4),
        "p50": round(scores[int(0.50 * iterations)], 4),
        "p95": round(scores[int(0.95 * iterations)], 4),
    }


def compare_candidates(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    candidates = [
        {"name": "fitted (relevance fitted on dev, margin rule on)", "cfg": None},
        {"name": "plain (relevance 0.0, no margin, no coverage floor)", "cfg": (0.0, 0.0, 0.0)},
        {"name": "strict (relevance 0.0, margin 0.25)", "cfg": (0.0, 0.0, 0.25)},
        {"name": "strict+coverage (0.0, 0.2, 0.3)", "cfg": (0.0, 0.2, 0.3)},
        {"name": "lenient (-2.0, no margin)", "cfg": (-2.0, 0.0, 0.0)},
    ]
    best = sweep(rows)[0]
    out: list[dict[str, object]] = []
    for candidate in candidates:
        cfg = candidate["cfg"] or (
            float(best["t_rel"]),  # type: ignore[arg-type]
            float(best["t_cov"]),  # type: ignore[arg-type]
            float(best["t_margin"]),  # type: ignore[arg-type]
        )
        metrics = score_thresholds(rows, *cfg)  # type: ignore[misc]
        out.append(
            {
                "name": candidate["name"],
                "relevance_min": cfg[0],
                "coverage_min": cfg[1],
                "margin_min": cfg[2],
                **metrics,
                "bootstrap": bootstrap_balanced_accuracy(rows, *cfg),  # type: ignore[misc]
            }
        )
    out.sort(key=lambda r: -float(r["bootstrap"]["p05"]))  # type: ignore[index]
    return out


if __name__ == "__main__":
    sys.exit(main())
