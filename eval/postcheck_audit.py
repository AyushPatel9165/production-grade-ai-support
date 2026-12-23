"""Why did the post-check retract this answer? (ANS-05, ANS-10 audit)

With a real generator the biggest single loss channel after the gate is `UNSUPPORTED_CLAIMS`:
13-14 answers per split are thrown away *after* the gate let them through. The post-check's
definition of "unsupported" is mechanical - a substantive sentence with no `[n]` marker - so it
cannot tell a made-up claim from a correct sentence the model forgot to cite. That distinction is
the difference between a safety feature and a formatting tax, and it is worth counting.

For every question the gate answers, this script captures the draft the post-check would have
retracted and classifies each marker-less sentence by how much of it is actually present in the
cited chunks:

* `grounded`  - >= 80% of the sentence's content words appear in the best cited chunk
* `partial`   - 50-80%
* `ungrounded`- < 50% (this is what the check exists to catch)

Usage:
    python -m eval.postcheck_audit --split dev
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.provenance import provenance

REPORTS = Path("eval/reports")
GROUNDED = 0.8
PARTIAL = 0.5


def _coverage(sentence: str, chunks: list[str]) -> float:
    from app.core.citations import content_tokens

    wanted = content_tokens(sentence)
    if not wanted:
        return 1.0
    best = 0.0
    for chunk in chunks:
        best = max(best, len(wanted & content_tokens(chunk)) / len(wanted))
    return round(best, 4)


def _classify(ratio: float) -> str:
    if ratio >= GROUNDED:
        return "grounded"
    return "partial" if ratio >= PARTIAL else "ungrounded"


def run(split: str, dataset_name: str, top_k: int) -> dict[str, object]:
    from app.config import get_settings
    from app.core.citations import build_citations, substantive_sentences
    from app.core.gate import GroundingGate
    from app.core.postcheck import check
    from app.core.prompting import render
    from app.embed.base import get_embedder
    from app.llm.base import get_llm
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.services.chat import ChatService
    from app.store import open_store

    settings = get_settings()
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
    service = ChatService(settings, store, retriever, llm, gate)
    dataset = load_dataset(dataset_name)

    rows: list[dict[str, object]] = []
    for question in dataset.split(split):
        retrieval = retriever.retrieve(
            question.question, mode=str(settings.retrieval_mode), top_k=5
        )
        decision = gate.decide(question.question, retrieval.hits)
        row: dict[str, object] = {
            "id": question.id,
            "question": question.question,
            "answerable": question.scoreable,
            "gate_answered": decision.should_answer,
            "reason": decision.reason,
            "postcheck_failures": [],
            "sentences": [],
        }
        if decision.should_answer:
            citations = build_citations(retrieval.hits, quote_chars=600)
            request = service._build_request(question.question, citations, [])
            prompt = render(service._template, request)
            try:
                result = llm.generate(request, prompt)
            except Exception as exc:
                row["generation_error"] = f"{type(exc).__name__}: {exc}"
                rows.append(row)
                continue
            verdict = check(answer=result.text, citations=citations, unsupported_max=0.2)
            row["postcheck_failures"] = list(verdict.failures)
            row["unsupported_ratio"] = verdict.unsupported_ratio
            row["passed"] = verdict.passed
            chunks = [hit.text for hit in retrieval.hits]
            marked = {
                id(c): c for c in citations
            }  # markers are resolved by number in the text, not by object identity
            for sentence in substantive_sentences(verdict.answer):
                if "[" in sentence:
                    continue  # it carries a marker; the check is satisfied
                ratio = _coverage(sentence, chunks)
                row["sentences"].append(  # type: ignore[union-attr]
                    {
                        "text": sentence[:300],
                        "coverage": ratio,
                        "class": _classify(ratio),
                    }
                )
            del marked
        rows.append(row)
        print(
            f"[audit] {question.id} gate={row['gate_answered']} "
            f"failures={row['postcheck_failures']} unmarked={len(row['sentences'])}"
        )
    store.close()
    return rows


def summarise(rows: list[dict[str, object]]) -> dict[str, object]:
    answered = [r for r in rows if r["gate_answered"]]
    failed = [r for r in answered if r.get("postcheck_failures")]
    unsupported = [
        r for r in failed if any("unsupported_ratio" in f for f in r["postcheck_failures"])
    ]
    classes: dict[str, int] = {"grounded": 0, "partial": 0, "ungrounded": 0}
    for row in unsupported:
        for sentence in row["sentences"]:  # type: ignore[union-attr]
            classes[sentence["class"]] += 1
    repairable = [
        row
        for row in unsupported
        if row["sentences"] and all(s["class"] == "grounded" for s in row["sentences"])
    ]
    return {
        "n_questions": len(rows),
        "gate_answered": len(answered),
        "postcheck_failures": len(failed),
        "unsupported_claims_retractions": len(unsupported),
        "unmarked_sentence_classes": classes,
        "retractions_that_are_fully_grounded": len(repairable),
        "answered_rate_now": round(
            sum(1 for r in answered if r.get("passed")) / max(1, len(rows)), 4
        ),
        "answered_rate_if_repaired": round(
            (sum(1 for r in answered if r.get("passed")) + len(repairable)) / max(1, len(rows)), 4
        ),
        "retraction_ids": [r["id"] for r in unsupported],
        "repairable_ids": [r["id"] for r in repairable],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="dev", choices=("dev", "test"))
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument("--top-k", dest="top_k", type=int, default=5)
    args = parser.parse_args(argv)

    from app.config import get_settings

    settings = get_settings()
    rows = run(args.split, args.dataset, args.top_k)
    summary = summarise(rows)

    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    payload = {
        "kind": "postcheck_audit",
        "split": args.split,
        "generated_at": stamp,
        "model": str(settings.llm_model),
        "provenance": provenance(settings, dataset=args.dataset),
        "thresholds": {"grounded": GROUNDED, "partial": PARTIAL},
        "summary": summary,
        "rows": rows,
    }
    (REPORTS / f"postcheck_audit_{args.split}_{stamp}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    lines = [
        f"# Post-check retraction audit - {args.split} split",
        "",
        f"Generated {stamp} with `{settings.llm_model}`. {summary['n_questions']} questions, "
        f"{summary['gate_answered']} reached generation.",
        "",
        "| metric | value |",
        "|---|---:|",
        f"| post-check failures | {summary['postcheck_failures']} |",
        f"| retractions for `UNSUPPORTED_CLAIMS` | {summary['unsupported_claims_retractions']} |",
        f"| unmarked sentences: grounded / partial / ungrounded | "
        f"{summary['unmarked_sentence_classes']['grounded']} / "
        f"{summary['unmarked_sentence_classes']['partial']} / "
        f"{summary['unmarked_sentence_classes']['ungrounded']} |",
        f"| retractions where *every* unmarked sentence is grounded | "
        f"{summary['retractions_that_are_fully_grounded']} |",
        f"| answered rate now / if those were repaired | {summary['answered_rate_now']} / "
        f"{summary['answered_rate_if_repaired']} |",
        "",
        f"Retracted: {', '.join(summary['retraction_ids']) or 'none'}",
        "",
        f"Fully grounded: {', '.join(summary['repairable_ids']) or 'none'}",
    ]
    (REPORTS / f"postcheck_audit_{args.split}_{stamp}.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    print(f"\nartifacts: eval/reports/postcheck_audit_{args.split}_{stamp}.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
