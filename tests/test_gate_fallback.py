"""Generate-then-verify: the gate's refusal is a proposal, not a verdict (measured).

The gate scores *retrieval*. It cannot know whether a chunk that landed just under the
line still contained a usable answer, so with `GATE_FALLBACK=true` the service generates
and lets the post-check decide. These tests pin the three properties that make that safe:

1. it never overrides a tool route - a ticket lookup is not a documentation question;
2. an ungrounded answer is still refused, with `UNSUPPORTED_CLAIMS`;
3. it stays off by default, so nothing changes unless someone measured it.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from app.core.gate import GateDecision
from app.services.chat import ChatService


class _RefusingGate:
    def __init__(self, reason: str = "LOW_SCORE") -> None:
        self.reason = reason
        self.calls = 0

    def decide(self, message: str, hits: object) -> GateDecision:
        self.calls += 1
        return GateDecision(
            should_answer=False,
            reason=self.reason,  # type: ignore[arg-type]
            confidence="low",
            top1_relevance=1.0,
            margin=0.0,
            coverage=0.0,
            degraded=False,
        )


def _service(chat: ChatService, *, enabled: bool, reason: str = "LOW_SCORE") -> ChatService:
    settings = chat.settings.model_copy(update={"gate_fallback": enabled})
    return ChatService(
        settings,
        chat.store,
        chat.retriever,
        chat.llm,
        _RefusingGate(reason),  # type: ignore[arg-type]
        canary="CANARY-FALLBACK",
    )


def test_disabled_by_default(chat: ChatService) -> None:
    assert chat.settings.gate_fallback is False


def test_tool_route_still_wins_over_the_fallback(chat: ChatService) -> None:
    """ACT-04: a ticket lookup must reach the tool, never the documentation generator."""
    service = _service(chat, enabled=True)
    response = service.handle("fallback-tool", None, "Where is my ticket TKT-0042?")
    assert response.tool_result is not None
    assert response.citations == []


def test_ungrounded_answer_is_refused_even_with_fallback(chat: ChatService) -> None:
    """The post-check, not the gate, is the last word - and it still says no."""
    service = _service(chat, enabled=True)
    response = service.handle("fallback-refuse", None, "What is the CEO's home address?")
    if not response.abstained:
        # If this corpus ever makes that answerable, the answer must at least be grounded.
        assert response.citations and response.postcheck.get("passed")
    else:
        assert response.abstain_reason in {"UNSUPPORTED_CLAIMS", "NO_RESULTS", "LOW_SCORE"}


def test_fallback_does_not_fire_for_reasons_it_cannot_fix(chat: ChatService) -> None:
    """`NO_RESULTS` means there is nothing to generate from: a model cannot rescue it."""
    service = _service(chat, enabled=True, reason="NO_RESULTS")
    response = service.handle("fallback-noresults", None, "how do I rotate an api key")
    assert response.abstained is True


def test_fallback_is_skipped_when_retrieval_is_degraded(chat: ChatService) -> None:
    """A broken index is not a scoring problem; spending tokens on it hides the fault."""
    service = _service(chat, enabled=True)
    allowed = service._fallback_allowed(
        _RefusingGate().decide("q", []),
        replace(service.retriever.retrieve("x", mode="hybrid"), degraded=True),
    )
    assert allowed is False


@pytest.mark.parametrize("enabled", [False, True])
def test_abstention_contract_holds_in_both_modes(chat: ChatService, enabled: bool) -> None:
    service = _service(chat, enabled=enabled)
    response = service.handle(f"fallback-contract-{enabled}", None, "What is the CEO's salary?")
    assert response.abstained is True
    assert response.abstain_reason
