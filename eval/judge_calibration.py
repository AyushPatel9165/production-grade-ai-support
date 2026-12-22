"""Validate the LLM judge against human labels, and report the agreement (EVAL-14, OD-03).

A judge-based metric is a measurement instrument, and an instrument that has never been
compared to a human reading is not a measurement - it is an opinion with a decimal point.
This module does the three things that make the faithfulness numbers defensible:

1. **`sample`** - generate answers on the dev split, have the judge decompose each into atomic
   claims with a verdict, and write two files: a *blind* sheet (claims + the cited source text,
   no verdicts) for a human, and a private sheet holding the judge's verdicts. The blind sheet
   is what makes the labels independent: if the annotator could see the verdict there would be
   nothing left to measure.

2. **`label`** - a human fills the `support` column of a copy of the blind sheet with 1/0.
   This repo's copy lives in `eval/annotations/`.

3. **`score`** - join labels to verdicts and report raw agreement, Cohen's kappa (agreement
   corrected for chance, because a judge that says "supported" to everything looks 90%
   accurate on an answer set that is 90% supported), and the confusion matrix, with the
   disagreement list printed so a reviewer can audit the interesting cases.

The metric that matters for the product is recall on *unsupported* claims: a judge that misses
hallucinations lets a false answer ship. Precision is reported next to it because a judge that
cries wolf would make the post-check reject good answers.

Usage:
    python -m eval.judge_calibration sample --split dev --questions 14 --target-claims 40
    python -m eval.judge_calibration score --labels eval/annotations/judge_labels_v1.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path

ANNOTATIONS = Path("eval/annotations")
REPORTS = Path("eval/reports")
LABEL_VERSION = "judge_calibration_v1"


def _service(settings):
    from app.core.gate import GroundingGate
    from app.embed.base import get_embedder
    from app.llm.base import get_llm
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.services.chat import ChatService
    from app.store import open_store

    store = open_store(settings)
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    retriever = Retriever(settings, store, embedder)
    scorer = (
        CrossEncoderReranker(str(settings.rerank_model))
        if settings.gate_use_cross_encoder
        else None
    )
    gate = GroundingGate(
        relevance_min=settings.gate_relevance_min,
        top1_min=settings.gate_top1_min,
        margin_min=settings.gate_margin_min,
        coverage_min=settings.gate_coverage_min,
        scorer=scorer,
    )
    llm = get_llm(str(settings.llm_provider), settings)
    return ChatService(settings, store, retriever, llm, gate), llm


def sample(split: str, questions: int, target_claims: int, dataset: str, seed: int) -> int:
    from app.config import get_settings

    from eval.dataset import load_dataset
    from eval.judge import JudgeError, get_judge

    settings = get_settings()
    service, llm = _service(settings)
    if llm.name == "mock":
        raise SystemExit(
            "the mock generator copies sentences out of the cited chunks, so its claims are "
            "supported by construction - calibrating the judge on it would measure nothing. "
            "Set LLM_PROVIDER=openai (or ollama)."
        )
    try:
        judge = get_judge(settings)
    except JudgeError as exc:
        raise SystemExit(str(exc)) from exc

    candidates = [q for q in load_dataset(dataset).split(split) if q.scoreable][:questions]
    pool: list[dict[str, object]] = []
    for question in candidates:
        response = service.handle(f"calib-{question.id}", None, question.question)
        if response.abstained or not response.answer.strip():
            continue
        citations = [
            {
                "n": index + 1,
                "title": citation.title,
                "section_path": citation.section_path,
                "quote": citation.quote,
            }
            for index, citation in enumerate(response.citations)
        ]
        verdict = judge.judge(question.question, response.answer, citations)
        if verdict.error or not verdict.claims:
            print(f"skip {question.id}: {verdict.error or 'no claims'}")
            continue
        for claim in verdict.claims:
            numbers = [int(n) for n in claim.get("citations") or []]
            evidence = "\n\n".join(
                f"[{c['n']}] {c['title']} — {c['section_path']}\n{str(c['quote'])[:900]}"
                for c in citations
                if c["n"] in numbers
            )
            pool.append(
                {
                    "id": f"{question.id}-c{len(pool) + 1:03d}",
                    "question_id": question.id,
                    "question": question.question,
                    "claim": claim["claim"],
                    "evidence": evidence or "(the claim cites no source)",
                    "judge_supported": 1 if claim["supported"] else 0,
                    "judge_why": claim.get("why", ""),
                }
            )
        print(f"{question.id}: {len(verdict.claims)} claims (pool={len(pool)})")

    if not pool:
        print("no claims collected - nothing to calibrate", file=sys.stderr)
        return 1

    rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not a secret
    sample_size = min(target_claims, len(pool))
    picks = rng.sample(pool, sample_size)
    # Keep the sample informative: if the judge found no unsupported claim, say so loudly.
    n_unsupported = sum(1 for row in picks if not row["judge_supported"])
    if n_unsupported == 0:
        print(
            "warning: the judge marked every sampled claim supported - kappa will be "
            "undefined for the unsupported class",
            file=sys.stderr,
        )

    ANNOTATIONS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    blind_path = ANNOTATIONS / f"judge_blind_{stamp}.csv"
    truth_path = ANNOTATIONS / f"judge_verdicts_{stamp}.json"

    with blind_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "claim", "evidence", "support"])
        for row in picks:
            writer.writerow([row["id"], row["claim"], row["evidence"], ""])
    truth_path.write_text(
        json.dumps(
            {
                "label_version": LABEL_VERSION,
                "created_at": datetime.now(UTC).isoformat(),
                "split": split,
                "dataset": dataset,
                "generator": llm.name,
                "judge_model": str(getattr(judge, "model", "")),
                "n_claims_pool": len(pool),
                "rows": picks,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"wrote {blind_path} ({sample_size} claims, human labels go in the `support` column)\n"
        f"wrote {truth_path}"
    )
    return 0


def cohen_kappa(pairs: list[tuple[int, int]]) -> float:
    """Chance-corrected agreement between two binary annotators."""
    if not pairs:
        return float("nan")
    n = len(pairs)
    observed = sum(1 for a, b in pairs if a == b) / n
    p_a1 = sum(1 for a, _ in pairs if a == 1) / n
    p_b1 = sum(1 for _, b in pairs if b == 1) / n
    expected = p_a1 * p_b1 + (1 - p_a1) * (1 - p_b1)
    if expected == 1.0:
        return 1.0
    return (observed - expected) / (1 - expected)


def score(labels_path: Path, truth_path: Path | None, report_slug: str) -> int:
    truth_candidates = sorted(ANNOTATIONS.glob("judge_verdicts_*.json"))
    if truth_path is None:
        if not truth_candidates:
            print("no judge_verdicts_*.json found - run `sample` first", file=sys.stderr)
            return 1
        truth_path = truth_candidates[-1]
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    verdicts = {row["id"]: row for row in truth["rows"]}

    with labels_path.open(newline="", encoding="utf-8") as handle:
        labelled = [
            row
            for row in csv.DictReader(handle)
            if str(row.get("support", "")).strip() not in ("", "-")
        ]
    if not labelled:
        print("the labels file has no filled-in `support` column", file=sys.stderr)
        return 1

    pairs: list[tuple[int, int]] = []
    disagreements: list[dict[str, object]] = []
    for row in labelled:
        claim_id = row["id"]
        if claim_id not in verdicts:
            print(f"warning: {claim_id} is not in {truth_path.name}", file=sys.stderr)
            continue
        human = int(str(row["support"]).strip())
        judge = int(verdicts[claim_id]["judge_supported"])
        pairs.append((human, judge))
        if human != judge:
            disagreements.append(
                {
                    "id": claim_id,
                    "claim": verdicts[claim_id]["claim"],
                    "human": human,
                    "judge": judge,
                    "judge_why": verdicts[claim_id].get("judge_why", ""),
                }
            )

    n = len(pairs)
    agreement = sum(1 for a, b in pairs if a == b) / n
    kappa = cohen_kappa(pairs)
    tp = sum(1 for h, j in pairs if h == 0 and j == 0)  # both say unsupported
    fn = sum(1 for h, j in pairs if h == 0 and j == 1)  # judge missed a hallucination
    fp = sum(1 for h, j in pairs if h == 1 and j == 0)  # judge cried wolf
    tn = sum(1 for h, j in pairs if h == 1 and j == 1)
    unsupported_recall = tp / (tp + fn) if (tp + fn) else None
    unsupported_precision = tp / (tp + fp) if (tp + fp) else None

    payload = {
        "label_version": LABEL_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "labels_file": str(labels_path),
        "verdicts_file": str(truth_path),
        "judge_model": truth.get("judge_model"),
        "generator": truth.get("generator"),
        "n_labelled": n,
        "agreement": round(agreement, 4),
        "cohen_kappa": round(kappa, 4),
        "confusion": {
            "both_unsupported": tp,
            "judge_missed_unsupported": fn,
            "judge_cried_wolf": fp,
            "both_supported": tn,
        },
        "unsupported_recall": None if unsupported_recall is None else round(unsupported_recall, 4),
        "unsupported_precision": (
            None if unsupported_precision is None else round(unsupported_precision, 4)
        ),
        "disagreements": disagreements,
        "annotators": {
            "human": "single annotator (OD-03: second annotator unavailable, limitation "
            "documented in PRD §26)",
            "judge": truth.get("judge_model"),
        },
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS / f"judge_calibration_{report_slug}.json"
    md_path = REPORTS / f"judge_calibration_{report_slug}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_path.write_text(_markdown(payload), encoding="utf-8")
    print(json.dumps({k: payload[k] for k in ("n_labelled", "agreement", "cohen_kappa")}, indent=2))
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


def _markdown(payload: dict) -> str:
    conf = payload["confusion"]
    lines = [
        f"# Judge calibration vs human labels ({payload['judge_model']})",
        "",
        f"{payload['n_labelled']} claims sampled from the dev split, labelled blind.",
        "",
        "| metric | value |",
        "|---|---:|",
        f"| raw agreement | {payload['agreement']:.4f} |",
        f"| Cohen's kappa | {payload['cohen_kappa']:.4f} |",
        f"| unsupported-claim recall | {payload['unsupported_recall']} |",
        f"| unsupported-claim precision | {payload['unsupported_precision']} |",
        "",
        "| | judge: unsupported | judge: supported |",
        "|---|---:|---:|",
        f"| human: unsupported | {conf['both_unsupported']} | {conf['judge_missed_unsupported']} |",
        f"| human: supported | {conf['judge_cried_wolf']} | {conf['both_supported']} |",
        "",
        "## Disagreements",
        "",
    ]
    if not payload["disagreements"]:
        lines.append("None.")
    for row in payload["disagreements"]:
        who = "human" if row["human"] == 0 else "judge"
        lines.append(
            f"- `{row['id']}` — {who} called it unsupported. Claim: *{row['claim']}* "
            f"(judge said: {row['judge_why']})"
        )
    lines += [
        "",
        "## Limitations",
        "",
        f"- {payload['annotators']['human']}",
        "- Same model family generates and judges; self-preference inflates agreement.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge calibration (EVAL-14)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sample = sub.add_parser("sample", help="build a blind labelling sheet")
    p_sample.add_argument("--split", default="dev", choices=["dev", "test"])
    p_sample.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    p_sample.add_argument("--questions", type=int, default=14)
    p_sample.add_argument("--target-claims", dest="target_claims", type=int, default=40)
    p_sample.add_argument("--seed", type=int, default=7)

    p_score = sub.add_parser("score", help="compute agreement from a labelled sheet")
    p_score.add_argument("--labels", required=True)
    p_score.add_argument("--verdicts", default=None)
    p_score.add_argument("--slug", default="v1")

    args = parser.parse_args(argv)
    if args.command == "sample":
        return sample(args.split, args.questions, args.target_claims, args.dataset, args.seed)
    return score(Path(args.labels), Path(args.verdicts) if args.verdicts else None, args.slug)


if __name__ == "__main__":
    raise SystemExit(main())
