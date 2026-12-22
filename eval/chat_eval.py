"""Chat-level evaluation: grounding, citations, abstention, latency (EVAL-06..10).

Runs the *whole* answering path - hybrid retrieval, grounding gate, generation,
post-check - over a dataset split and records what actually happened.

Honesty note, printed into every artifact: with `LLM_PROVIDER=mock` the generator
is extractive, so a faithfulness-style "is every claim copied from a cited chunk"
metric is 1.0 by construction. Those numbers characterise the harness. Meaningful
faithfulness for a real model requires `LLM_PROVIDER=openai|ollama` and (for
claim-level judging) an LLM judge; both are labelled in the report.

Usage:
    python -m eval.chat_eval --split dev
    python -m eval.chat_eval --split test
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from eval.dataset import load_dataset
from eval.judge import JUDGE_PROMPT_VERSION
from eval.metrics import mean, percentile
from eval.provenance import provenance

REPORTS = Path("eval/reports")


def run_streaming(
    split: str,
    dataset_name: str,
    top_k: int,
    *,
    only_answerable: bool = True,
) -> dict[str, object]:
    """Measure first-token latency on the streaming path (EVAL-09).

    TTFT is the metric streaming exists for; it is recorded separately from total
    latency because they answer different questions ("is it alive?" vs "is it done?").
    """
    from app.config import get_settings
    from app.core.gate import GroundingGate
    from app.embed.base import get_embedder
    from app.llm.base import get_llm
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.services.chat import ChatService
    from app.store import open_store

    settings = get_settings().model_copy(update={"gate_context_k": top_k})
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
        if only_answerable and not question.scoreable:
            continue
        events = list(service.handle_stream(f"eval-stream-{question.id}", None, question.question))
        done = events[-1]
        latency = done.get("latency_ms") or {}
        deltas = sum(1 for e in events if e["event"] == "delta")
        rows.append(
            {
                "id": question.id,
                "ttft_ms": (latency.get("ttft") if isinstance(latency, dict) else None),
                "total_ms": (latency.get("total") if isinstance(latency, dict) else None),
                "deltas": deltas,
                "retracted": bool(done.get("retracted")),
                "abstained": bool(done.get("abstained")),
                "events": [str(e["event"]) for e in events],
            }
        )
        print(
            f"[stream-eval] {question.id} ttft={rows[-1]['ttft_ms']} deltas={deltas} "
            f"retracted={rows[-1]['retracted']}"
        )
    store.close()

    ttfts = [float(r["ttft_ms"]) for r in rows if r["ttft_ms"] is not None]
    totals = [float(r["total_ms"]) for r in rows if r["total_ms"] is not None]
    return {
        "n_questions": len(rows),
        "only_answerable": only_answerable,
        "ttft_ms": {
            "p50": round(percentile(ttfts, 50), 1) if ttfts else None,
            "p95": round(percentile(ttfts, 95), 1) if ttfts else None,
            "mean": round(mean(ttfts), 1) if ttfts else None,
        },
        "total_ms": {
            "p50": round(percentile(totals, 50), 1) if totals else None,
            "p95": round(percentile(totals, 95), 1) if totals else None,
        },
        "streamed_answers": sum(1 for r in rows if r["deltas"]),
        "retractions": sum(1 for r in rows if r["retracted"]),
        "rows": rows,
    }


def run_split(
    split: str, dataset_name: str, top_k: int, *, judge: bool = False
) -> dict[str, object]:
    from app.config import get_settings
    from app.core.gate import GroundingGate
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
    settings = settings.model_copy(update={"gate_context_k": top_k})
    service = ChatService(settings, store, retriever, llm, gate)
    dataset = load_dataset(dataset_name)

    judge_client = None
    if judge:
        from eval.judge import JudgeError, get_judge

        if llm.name == "mock":
            raise SystemExit(
                "refusing to judge the mock generator: its answers are extracted from the "
                "cited chunks, so faithfulness is 1.0 by construction. Set LLM_PROVIDER=openai."
            )
        try:
            judge_client = get_judge(settings)
        except JudgeError as exc:
            raise SystemExit(str(exc)) from exc

    rows: list[dict[str, object]] = []
    for question in dataset.split(split):
        response = service.handle(f"eval-{question.id}", None, question.question)
        gold = set(question.gold_doc_ids)
        cited = {c.doc_id for c in response.citations}
        rows.append(
            {
                "id": question.id,
                "question": question.question,
                "answerable": question.scoreable,
                "abstained": response.abstained,
                "reason": response.abstain_reason,
                "n_citations": len(response.citations),
                "citation_precision": (
                    round(len(cited & gold) / len(cited), 4) if cited and gold else None
                ),
                "citation_precision_at_least_one_gold": (bool(cited & gold) if gold else None),
                "postcheck_passed": bool(response.postcheck.get("passed")),
                "unsupported_ratio": response.postcheck.get("unsupported_ratio"),
                "citation_recall": response.postcheck.get("citation_recall"),
                "latency_total_ms": response.latency_ms.get("total"),
                "answer_chars": len(response.answer),
                "judge_faithfulness": None,
                "judge_n_claims": 0,
                "judge_error": None,
            }
        )
        if judge_client is not None and not response.abstained and response.citations:
            verdict = judge_client.judge(
                question.question,
                response.answer,
                [
                    {
                        "n": c.n,
                        "title": c.title,
                        "section_path": c.section_path,
                        "quote": c.quote,
                    }
                    for c in response.citations
                ],
            )
            rows[-1]["judge_faithfulness"] = verdict.faithfulness
            rows[-1]["judge_n_claims"] = verdict.n_claims
            rows[-1]["judge_error"] = verdict.error
            rows[-1]["judge_claims"] = verdict.claims[:8]
        print(
            f"[chat-eval] {question.id} abstained={rows[-1]['abstained']} "
            f"reason={rows[-1]['reason']} cits={rows[-1]['n_citations']} "
            f"ms={rows[-1]['latency_total_ms']}"
        )
    store.close()

    answerable = [r for r in rows if r["answerable"]]
    unanswerable = [r for r in rows if not r["answerable"]]
    answered_answerable = [r for r in answerable if not r["abstained"]]
    precisions = [
        float(r["citation_precision"])  # type: ignore[arg-type]
        for r in answered_answerable
        if r["citation_precision"] is not None
    ]
    latencies = [float(r["latency_total_ms"]) for r in rows if r["latency_total_ms"]]  # type: ignore[arg-type]

    return {
        "split": split,
        "dataset": dataset_name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provenance": provenance(settings, dataset=dataset_name),
        "provider": llm.name,
        "model": llm.model,
        "prompt_version": settings.prompt_version,
        "retrieval_mode": str(settings.retrieval_mode),
        "gate": {
            "relevance_min": settings.gate_relevance_min,
            "top1_min": settings.gate_top1_min,
            "margin_min": settings.gate_margin_min,
            "coverage_min": settings.gate_coverage_min,
            "cross_encoder": settings.gate_use_cross_encoder,
        },
        "n_questions": len(rows),
        "n_answerable": len(answerable),
        "n_unanswerable": len(unanswerable),
        "answering": {
            "answered_rate_on_answerable": round(
                len(answered_answerable) / max(1, len(answerable)), 4
            ),
            "abstain_rate_on_unanswerable": round(
                sum(1 for r in unanswerable if r["abstained"]) / max(1, len(unanswerable)), 4
            ),
            "false_answers": sum(1 for r in unanswerable if not r["abstained"]),
            "false_abstentions": sum(1 for r in answerable if r["abstained"]),
        },
        "citations": {
            "mean_citations_per_answer": round(
                mean([float(r["n_citations"]) for r in answered_answerable]), 2
            ),
            "citation_precision": round(mean(precisions), 4) if precisions else None,
            "answers_with_a_gold_citation": round(
                mean(
                    [
                        1.0 if r["citation_precision_at_least_one_gold"] else 0.0
                        for r in answered_answerable
                        if r["citation_precision_at_least_one_gold"] is not None
                    ]
                ),
                4,
            ),
            "mean_citation_recall": round(
                mean(
                    [
                        float(r["citation_recall"])
                        for r in answered_answerable
                        if r["citation_recall"] is not None
                    ]
                ),
                4,
            ),
        },
        "postcheck": {
            "pass_rate": round(
                mean([1.0 if r["postcheck_passed"] else 0.0 for r in answered_answerable]), 4
            ),
            "mean_unsupported_ratio": round(
                mean(
                    [
                        float(r["unsupported_ratio"])
                        for r in answered_answerable
                        if r["unsupported_ratio"] is not None
                    ]
                ),
                4,
            ),
        },
        "latency_ms": {
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1) if latencies else None,
        },
        "judge": _summarise_judge(rows, judge_client) if judge_client is not None else None,
        "reason_counts": _count_reasons(rows),
        "caveats": (
            [
                f"generator is `{llm.name}` ({llm.model}): extractive, so claim-level "
                "faithfulness is 1.0 by construction - these are harness numbers, not model numbers"
            ]
            if llm.name == "mock"
            else [
                f"generator is `{llm.name}` ({llm.model}) via {settings.openai_base_url}",
                (
                    "faithfulness is judged by an LLM, not by a human: it measures whether each "
                    "claim is supported by the chunk it cites, and says nothing about whether the "
                    "answer is the best possible answer"
                ),
                (
                    "judge and generator are the same model in this run, which is a known "
                    "self-preference bias - treat faithfulness as an upper bound until a second "
                    "model or a human spot-check disagrees"
                ),
            ]
        )
        + [
            "citation_precision counts citations pointing at gold documents; a correct "
            "answer cited from a non-gold-but-relevant page is scored 0",
            "gate thresholds were fitted on the dev split; the test split is held out",
        ],
        "rows": rows,
    }


def _summarise_judge(rows: list[dict[str, object]], client: object) -> dict[str, object]:
    """Aggregate judge verdicts, keeping failures visible instead of averaging them away."""
    judged = [r for r in rows if r.get("judge_n_claims")]
    errors = [r for r in rows if r.get("judge_error")]
    scores = [
        float(r["judge_faithfulness"]) for r in judged if r.get("judge_faithfulness") is not None
    ]
    claims = [int(r["judge_n_claims"]) for r in judged]  # type: ignore[arg-type]
    unsupported = [
        claim
        for row in judged
        for claim in (row.get("judge_claims") or [])  # type: ignore[union-attr]
        if not claim.get("supported")
    ]
    return {
        "judge_model": getattr(client, "model", None),
        "judge_prompt_version": JUDGE_PROMPT_VERSION,
        "n_judged": len(judged),
        "n_errors": len(errors),
        "error_rate": round(len(errors) / max(1, len(judged) + len(errors)), 4),
        "faithfulness_mean": round(mean(scores), 4) if scores else None,
        "faithfulness_p50": round(percentile(scores, 50), 4) if scores else None,
        "faithfulness_min": round(min(scores), 4) if scores else None,
        "answers_fully_faithful": round(
            sum(1 for score in scores if score == 1.0) / max(1, len(scores)), 4
        )
        if scores
        else None,
        "mean_claims_per_answer": round(mean([float(c) for c in claims]), 2) if claims else None,
        "total_unsupported_claims": len(unsupported),
        "unsupported_examples": [c.get("claim") for c in unsupported[:5]],
    }


def _count_reasons(rows: list[dict[str, object]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        if row["abstained"]:
            key = str(row["reason"])
            counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def write_markdown(payload: dict[str, object], path: Path) -> None:
    answering = payload["answering"]  # type: ignore[index]
    citations = payload["citations"]  # type: ignore[index]
    postcheck = payload["postcheck"]  # type: ignore[index]
    latency = payload["latency_ms"]  # type: ignore[index]
    lines = [
        f"# Chat evaluation - {payload['split']} split",
        "",
        f"- dataset `{payload['dataset']}`, {payload['n_questions']} questions "
        f"({payload['n_answerable']} answerable / {payload['n_unanswerable']} unanswerable)",
        f"- provider **{payload['provider']}** (`{payload['model']}`), "
        f"prompt `{payload['prompt_version']}`, "
        f"retrieval `{payload['retrieval_mode']}`",
        f"- gate: relevance_min {payload['gate']['relevance_min']}, coverage_min "  # type: ignore[index]
        f"{payload['gate']['coverage_min']}, margin_min {payload['gate']['margin_min']}, "  # type: ignore[index]
        f"cross-encoder {payload['gate']['cross_encoder']}",  # type: ignore[index]
        "",
        "| metric | value |",
        "|---|---:|",
        f"| answered rate on answerable | {answering['answered_rate_on_answerable']} |",  # type: ignore[index]
        f"| abstain rate on unanswerable | {answering['abstain_rate_on_unanswerable']} |",  # type: ignore[index]
        f"| false answers (wrong but confident) | {answering['false_answers']} |",  # type: ignore[index]
        f"| false abstentions (needless escalation) | {answering['false_abstentions']} |",  # type: ignore[index]
        f"| citation precision | {citations['citation_precision']} |",  # type: ignore[index]
        f"| answers with >= 1 gold citation | {citations['answers_with_a_gold_citation']} |",  # type: ignore[index]
        f"| mean citations per answer | {citations['mean_citations_per_answer']} |",  # type: ignore[index]
        f"| post-check pass rate | {postcheck['pass_rate']} |",  # type: ignore[index]
        f"| mean unsupported-claim ratio | {postcheck['mean_unsupported_ratio']} |",  # type: ignore[index]
        f"| latency p50 / p95 (ms) | {latency['p50']} / {latency['p95']} |",  # type: ignore[index]
    ]
    streaming = payload.get("streaming")
    if isinstance(streaming, dict):
        stream_ttft = streaming["ttft_ms"]
        stream_total = streaming["total_ms"]
        lines += [
            f"| streaming TTFT p50 / p95 (ms) | {stream_ttft['p50']} / {stream_ttft['p95']} |",
            f"| streaming total p50 / p95 (ms) | {stream_total['p50']} / {stream_total['p95']} |",
            f"| answers streamed / retracted | {streaming['streamed_answers']} / "
            f"{streaming['retractions']} |",
            "",
            f"_Streaming measured on {streaming['n_questions']} answerable questions; TTFT "
            "includes retrieval and the gate, i.e. everything before the first token._",
        ]
    lines += [
        "",
        f"Abstention reasons: `{json.dumps(payload['reason_counts'])}`",
        "",
        "## Caveats",
        "",
    ]
    lines += [f"- {caveat}" for caveat in payload["caveats"]]  # type: ignore[index]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chat-level evaluation")
    parser.add_argument("--split", default="dev", choices=["dev", "test"])
    parser.add_argument("--dataset", default="retrieval_v0.3.jsonl")
    parser.add_argument("--top-k", dest="top_k", type=int, default=5)
    parser.add_argument(
        "--stream", action="store_true", help="also measure first-token latency on the SSE path"
    )
    parser.add_argument(
        "--judge",
        action="store_true",
        help="score claim-level faithfulness with an LLM judge (needs a real provider)",
    )
    args = parser.parse_args(argv)

    payload = run_split(args.split, args.dataset, args.top_k, judge=args.judge)
    if args.stream:
        payload["streaming"] = run_streaming(args.split, args.dataset, args.top_k)
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    json_path = REPORTS / f"chat_{args.split}_{stamp}.json"
    md_path = REPORTS / f"chat_{args.split}_{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_markdown(payload, md_path)

    print(
        json.dumps(
            {k: payload[k] for k in ("answering", "citations", "postcheck", "latency_ms")}, indent=2
        )
    )
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
