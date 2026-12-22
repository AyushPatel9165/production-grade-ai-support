"""Deterministic tool routing on the abstain path (ACT-04, ACT-14).

A ticket request is serviced by a tool, not by documentation, so a documentation
gate must not close it. The router is narrow on purpose: it never invents an ID.
"""

from __future__ import annotations

import pytest
from app.core.gate import GroundingGate
from app.core.tools import router
from app.services.chat import ChatService


def test_status_intent_requires_a_well_formed_ticket_id() -> None:
    assert router.detect("What is the ticket status of TKT-0007?") == (
        "get_ticket_status",
        {"ticket_id": "TKT-0007"},
    )
    assert router.detect("what is the status of 1234?") is None


def test_escalation_wins_over_status() -> None:
    name, args = router.detect("This is urgent, please escalate TKT-0012 to a human agent")  # type: ignore[misc]
    assert name == "escalate_ticket"
    assert args["ticket_id"] == "TKT-0012"
    assert args["urgency"] == "high"


def test_create_intent() -> None:
    name, args = router.detect("the docs are broken, please create a ticket")  # type: ignore[misc]
    assert name == "create_support_ticket"
    assert args["severity"] == "high"


@pytest.mark.parametrize(
    "message",
    [
        "This is urgent, please escalate TKT-0001 to a human agent",
        "What is the ticket status of TKT-0001?",
        "the docs are broken, please create a ticket",
        "open a ticket, the example is down",
    ],
)
def test_router_output_always_passes_schema_validation(message: str, store) -> None:
    """Drift guard: the router proposes, the registry must still accept it."""
    from app.core.tools.registry import ToolExecutor

    intent = router.detect(message)
    assert intent is not None
    name, args = intent
    parsed, error = ToolExecutor(store).validate(name, args)
    assert parsed is not None, f"{name} rejected its own router's arguments: {error}"


def test_documentation_question_is_not_a_tool_intent() -> None:
    assert router.detect("How do I add CORS middleware?") is None


def strict_service(settings, store):
    from app.embed.base import HashEmbedder
    from app.llm.mock import MockLLM
    from app.retrieval import Retriever

    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    # A gate that refuses everything: only tool routing can answer the turn.
    gate = GroundingGate(999.0, 999.0, 0.0, 0.0, scorer=None)
    return ChatService(settings, store, retriever, MockLLM(), gate, canary="CANARY-TEST")


def test_status_lookup_survives_a_closed_documentation_gate(settings, store) -> None:
    service = strict_service(settings, store)
    ticket = store.create_ticket(
        customer_id="cust-router",
        session_id="s1",
        subject="Router status lookup",
        description="status must work even when the docs say nothing",
        category="bug",
        severity="medium",
        idempotency_key="router-key-1",
    )
    response = service.handle(
        "cust-router", None, f"What is the ticket status of {ticket['ticket_id']}?"
    )
    assert not response.abstained
    assert response.tool_result is not None
    assert response.tool_result["status"] == "ok"
    assert str(ticket["ticket_id"]) in response.answer


def test_create_via_router_still_requires_confirmation(settings, store) -> None:
    service = strict_service(settings, store)
    pending = service.handle("cust-router2", None, "please create a ticket about broken links")
    assert pending.tool_call is not None
    assert pending.tool_call["tool"] == "create_support_ticket"
    assert store.list_tickets("cust-router2") == []

    token = str(pending.tool_call["confirmation_token"])
    done = service.handle("cust-router2", pending.session_id, None, confirmation_token=token)
    assert done.tool_result is not None
    assert done.tool_result["status"] == "ok"
    assert len(store.list_tickets("cust-router2")) == 1


def test_unrelated_question_still_abstains(settings, store) -> None:
    service = strict_service(settings, store)
    response = service.handle("cust-router3", None, "how do I bake sourdough bread?")
    assert response.abstained
    assert response.tool_call is None
    assert response.abstain_reason in {"LOW_SCORE", "NO_RESULTS", "LOW_COVERAGE"}


@pytest.mark.parametrize("message", ["TKT-9999 is broken", "status of TKT-9999 please"])
def test_router_never_invents_ids(settings, store, message) -> None:
    service = strict_service(settings, store)
    response = service.handle("cust-router4", None, message)
    if response.tool_result is not None:
        assert "TKT-9999" in str(response.tool_result)
