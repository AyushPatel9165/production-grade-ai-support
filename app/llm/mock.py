"""Deterministic, extractive LLM used for tests, CI and offline demos.

It is deliberately *extractive*: it selects sentences from the retrieved context
and cites their chunk numbers. That makes the pipeline end-to-end testable and
keeps generation $0, but it also means answer-quality metrics measured with this
adapter describe the harness, not a model - every report says which provider
produced it. Real numbers require LLM_PROVIDER=openai|ollama.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from typing import Any

from app.core.citations import content_tokens
from app.llm.base import ContextChunk, LLMRequest, LLMResult, ToolCallRequest, estimate_usage

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Lines lifted from mkdocs assets (`{* ../docs_src/x.py hl[6] *}`, `/// note`) are
# not prose: an extractive answer must not quote them.
_CODEISH = re.compile(r"docs_src|\{\*|^\s*//|```|hl\[")
_TICKET = re.compile(r"\bTKT-(\d{4})\b")

_CREATE_HINTS = (
    "create a ticket",
    "open a ticket",
    "raise a ticket",
    "file a ticket",
    "new ticket",
)
_STATUS_HINTS = ("ticket status", "status of", "what is the status", "check the ticket")
_ESCALATE_HINTS = ("escalate", "human agent", "talk to a person")


class MockLLM:
    name = "mock"
    model = "mock-extractive-v1"

    def _tool_intent(self, request: LLMRequest) -> ToolCallRequest | None:
        q = request.question.lower()
        ticket_match = _TICKET.search(request.question.upper())
        ticket_id = f"TKT-{ticket_match.group(1)}" if ticket_match else None

        if any(h in q for h in _ESCALATE_HINTS) and ticket_id:
            return ToolCallRequest(
                name="escalate_ticket",
                arguments={
                    "ticket_id": ticket_id,
                    "reason": request.question[:300],
                    "urgency": "high" if "urgent" in q else "normal",
                },
            )
        if any(h in q for h in _CREATE_HINTS):
            return ToolCallRequest(
                name="create_support_ticket",
                arguments={
                    "subject": request.question[:100],
                    "description": request.question[:1000],
                    "category": "documentation_gap",
                    "severity": "high"
                    if any(w in q for w in ("urgent", "down", "broken"))
                    else "medium",
                },
            )
        if ticket_id and any(h in q for h in _STATUS_HINTS):
            return ToolCallRequest(name="get_ticket_status", arguments={"ticket_id": ticket_id})
        return None

    def _extractive_answer(self, request: LLMRequest) -> str:
        if not request.context:
            return "I don't know - the documentation does not cover that."
        wanted = content_tokens(request.question)
        scored: list[tuple[float, int, str]] = []
        for chunk in request.context[:4]:
            for sentence in _SENTENCE.split(chunk.text):
                sentence = " ".join(sentence.split())
                if len(sentence) < 40 or _CODEISH.search(sentence):
                    continue
                # Context windows are truncated, so a chunk can end mid-sentence;
                # quoting half a sentence would look like a broken citation.
                if not sentence.rstrip().endswith((".", "!", "?", "`", '"')):
                    continue
                overlap = len(wanted & content_tokens(sentence))
                if overlap:
                    scored.append((overlap, chunk.n, sentence))
        if not scored:
            return "I don't know - I could not find a passage that answers this."
        scored.sort(key=lambda item: (-item[0], item[1], item[2]))
        # Prefer two sentences from two *different* chunks: one citation per claim
        # is what makes the answer checkable.
        picked: list[tuple[int, str]] = []
        for want_distinct in (True, False):
            for _, n, sentence in scored:
                if len(picked) == 2:
                    break
                if any(sentence == existing[1] for existing in picked):
                    continue
                if want_distinct and any(n == existing[0] for existing in picked):
                    continue
                picked.append((n, sentence))
            if len(picked) == 2:
                break
        body = " ".join(f"{sentence} [{n}]" for n, sentence in picked)
        return f"{body}"

    def _from_tool_result(self, request: LLMRequest) -> str:
        result: dict[str, Any] = dict(request.tool_result or {})
        status = result.get("status")
        data: dict[str, Any] = dict(result.get("data") or {})
        if status == "error":
            return f"I could not complete that action: {result.get('message', 'unknown error')}."
        if result.get("tool") == "create_support_ticket":
            return (
                f"Your support ticket {data.get('ticket_id')} has been created with status "
                f"{data.get('status')} (category {data.get('category')}, severity "
                f"{data.get('severity')}). A human agent will pick it up from here."
            )
        if result.get("tool") == "get_ticket_status":
            return (
                f"Ticket {data.get('ticket_id')} is currently {data.get('status')}, opened on "
                f"{data.get('created_at')}. Priority: {data.get('priority')}."
            )
        if result.get("tool") == "escalate_ticket":
            return (
                f"Ticket {data.get('ticket_id')} has been escalated to a human agent "
                f"(urgency: {data.get('urgency')})."
            )
        return "Done."

    def generate(self, request: LLMRequest, prompt: str) -> LLMResult:
        started = time.perf_counter()
        tool_call = None if request.tool_result else self._tool_intent(request)

        if request.tool_result is not None:
            text = self._from_tool_result(request)
        elif tool_call is not None:
            text = ""
        else:
            text = self._extractive_answer(request)

        tokens_in, tokens_out, cost = estimate_usage(prompt, text)
        return LLMResult(
            text=text,
            tool_call=tool_call,
            model=self.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
            finish_reason="tool_calls" if tool_call else "stop",
        )

    def stream(self, request: LLMRequest, prompt: str) -> Iterator[str]:
        """Replay the deterministic answer word by word.

        No artificial sleep: the point of this adapter is that CI can exercise the
        streaming path without a network or a clock dependency.
        """
        # Streaming never carries a tool call: a tool call only exists once the
        # stream has finished. Always produce text so the caller is not left mute.
        text = (
            self._from_tool_result(request)
            if request.tool_result is not None
            else self._extractive_answer(request)
        )
        for index, word in enumerate(text.split(" ")):
            yield word if index == 0 else f" {word}"

    def render_prompt(self, request: LLMRequest, template: str) -> str:
        from app.core.prompting import render

        return render(template, request)


def _chunk_text(chunk: ContextChunk) -> str:  # pragma: no cover - helper for parity
    return f"{chunk.title} > {chunk.section_path}\n{chunk.text}"
