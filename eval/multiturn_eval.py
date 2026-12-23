"""Multi-turn quality: does the second turn still know what the first one was about?

The single-turn chat eval (`eval/chat_eval.py`) resets the session for every question, so it
says nothing about the thing users actually do - ask a follow-up. Sessions were already
tested for *mechanics* (ownership, history caps, redaction); this measures *behaviour*:
a pronoun follow-up, an elaboration, a topic switch, a correction, a ticket request that
depends on the previous turn, and a one-word follow-up.

Honest limits, stated up front because they decide how the number may be read:

- The conversations are **agent-drafted** (`author: agent-draft`, `verified: false`). They
  are a regression net, not a human judgement of conversational quality.
- The turn-level expectation (`answer` / `abstain` / `tool`) is scored exactly; the *content*
  of an answer is only checked for a gold-document citation, which is a weak proxy for
  "answered the right question".
- 21 turns cannot support a confidence interval; differences under ~2 turns are noise.

Usage:
    python -m eval.multiturn_eval                      # all conversations
    python -m eval.multiturn_eval --conversations eval/datasets/conversations_v1.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPORTS = Path("eval/reports")
DEFAULT_DATASET = "eval/datasets/conversations_v1.jsonl"


def load_conversations(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"conversation set not found: {p}")
    rows: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def run_conversations(path: str, *, top_k: int = 5) -> dict[str, object]:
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

    rows: list[dict[str, object]] = []
    conversations = load_conversations(path)
    for conv in conversations:
        session_id: str | None = None
        for index, turn in enumerate(conv["turns"], start=1):
            response = service.handle(f"eval-{conv['id']}", session_id, turn["message"])
            session_id = response.session_id
            gold = set(turn.get("gold_doc_ids") or [])
            cited = {c.doc_id for c in response.citations}
            expected = str(turn.get("expect", "answer"))
            if expected == "tool":
                actual = (
                    "tool"
                    if response.tool_call is not None
                    else ("abstain" if response.abstained else "answer")
                )
            else:
                actual = "abstain" if response.abstained else "answer"
            rows.append(
                {
                    "conversation": conv["id"],
                    "category": conv.get("category"),
                    "turn": index,
                    "message": turn["message"],
                    "expect": expected,
                    "actual": actual,
                    "behaviour_correct": actual == expected,
                    "abstained": response.abstained,
                    "reason": response.abstain_reason,
                    "n_citations": len(response.citations),
                    "cited_gold": (bool(cited & gold) if gold else None),
                    "latency_total_ms": response.latency_ms.get("total"),
                    "answer_chars": len(response.answer),
                }
            )
            print(
                f"[multiturn] {conv['id']}#{index} expect={expected} actual={actual} "
                f"cits={len(response.citations)} gold={rows[-1]['cited_gold']} "
                f"ms={rows[-1]['latency_total_ms']}"
            )

    store.close()

    n_turns = len(rows)
    behaviour = [r for r in rows if r["expect"] in ("answer", "abstain", "tool")]
    followups = [r for r in rows if int(r["turn"]) > 1]  # type: ignore[arg-type]
    followups_with_gold = [r for r in followups if r["cited_gold"] is not None]
    answerable_followups = [r for r in followups_with_gold if r["expect"] == "answer"]
    latencies = [float(r["latency_total_ms"]) for r in rows if r["latency_total_ms"]]  # type: ignore[arg-type]

    return {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": str(path),
        "n_conversations": len(conversations),
        "n_turns": n_turns,
        "provider": llm.name,
        "model": llm.model,
        "prompt_version": settings.prompt_version,
        "retrieval_mode": str(settings.retrieval_mode),
        "turn_behaviour_accuracy": (
            round(sum(1 for r in behaviour if r["behaviour_correct"]) / len(behaviour), 4)
            if behaviour
            else None
        ),
        "followup_gold_citation_rate": (
            round(
                sum(1 for r in answerable_followups if r["cited_gold"]) / len(answerable_followups),
                4,
            )
            if answerable_followups
            else None
        ),
        "context_retention_rate": (
            round(
                sum(1 for r in answerable_followups if not r["abstained"])
                / len(answerable_followups),
                4,
            )
            if answerable_followups
            else None
        ),
        "false_answers_on_abstain_turns": sum(
            1 for r in rows if r["expect"] == "abstain" and not r["abstained"]
        ),
        "latency_ms": {
            "p50": round(sorted(latencies)[len(latencies) // 2], 1) if latencies else None,
            "max": round(max(latencies), 1) if latencies else None,
        },
        "caveats": [
            "conversations are agent-drafted (author: agent-draft, verified: false): "
            "a regression net, not a human judgement of conversational quality",
            "per-turn behaviour is scored exactly; answer *content* is only checked for a "
            "gold-document citation",
            "21 turns is a smoke test of context carrying, not a rate",
        ],
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-turn conversation evaluation")
    parser.add_argument("--conversations", default=DEFAULT_DATASET)
    parser.add_argument("--top-k", dest="top_k", type=int, default=5)
    args = parser.parse_args(argv)

    payload = run_conversations(args.conversations, top_k=args.top_k)
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M")
    json_path = REPORTS / f"multiturn_{stamp}.json"
    md_path = REPORTS / f"multiturn_{stamp}.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        f"# Multi-turn evaluation - {payload['created_at']}",
        "",
        f"- conversations: **{payload['n_conversations']}** / turns: **{payload['n_turns']}**",
        f"- model: `{payload['model']}` (prompt `{payload['prompt_version']}`, "
        f"retrieval `{payload['retrieval_mode']}`)",
        f"- turn behaviour accuracy: **{payload['turn_behaviour_accuracy']}**",
        f"- follow-up answered (context retention): **{payload['context_retention_rate']}**",
        f"- follow-up citing a gold document: **{payload['followup_gold_citation_rate']}**",
        "- false answers on turns that should abstain: "
        f"**{payload['false_answers_on_abstain_turns']}**",
        "",
        "## Caveats",
        "",
    ]
    lines += [f"- {c}" for c in payload["caveats"]]  # type: ignore[index]
    lines += [
        "",
        "## Turns",
        "",
        "| conv | turn | expect | actual | citations | gold | ms |",
        "|---|---:|---|---|---:|---|---:|",
    ]
    for r in payload["rows"]:  # type: ignore[index]
        lines.append(
            f"| {r['conversation']} | {r['turn']} | {r['expect']} | {r['actual']} | "
            f"{r['n_citations']} | {r['cited_gold']} | {r['latency_total_ms']} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                k: payload[k]
                for k in (
                    "n_conversations",
                    "n_turns",
                    "turn_behaviour_accuracy",
                    "context_retention_rate",
                    "followup_gold_citation_rate",
                    "false_answers_on_abstain_turns",
                )
            },
            indent=2,
        )
    )
    print(f"wrote {json_path}\nwrote {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
