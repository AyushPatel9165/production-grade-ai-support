"""End-to-end chat orchestration with the deterministic mock LLM.

These tests pin the *order of operations* that makes the assistant safe:
abstain before generating, validate before executing, confirm before mutating,
check before returning.
"""

from __future__ import annotations

import pytest
from app.services.chat import ChatError


def test_grounded_answer_carries_resolvable_citations(chat) -> None:
    response = chat.handle("cust-a", None, "how do I rotate an api key?")
    assert not response.abstained
    assert response.answer
    assert response.citations, "a substantive answer must cite at least one chunk"
    valid = {c.n for c in response.citations}
    for marker in response.answer.split():
        if marker.startswith("[") and marker.endswith("]") and marker[1:-1].isdigit():
            assert int(marker[1:-1]) in valid
    assert response.postcheck["passed"] is True
    # The property is "the response reports the prompt that was actually used", not
    # "the prompt is v1": hard-coding the version made a documented A/B look like a
    # regression the day the default moved to answer_v2 (EVALUATION 26).
    assert response.prompt_version == chat.prompt_version


def test_unanswerable_question_abstains_with_reason(chat) -> None:
    response = chat.handle("cust-a", None, "what is the capital of france?")
    assert response.abstained
    assert response.abstain_reason == "NO_RESULTS"
    assert "ticket" in response.answer.lower()
    assert response.citations == []


def test_empty_message_is_rejected(chat) -> None:
    with pytest.raises(ChatError) as exc:
        chat.handle("cust-a", None, "   ")
    assert exc.value.code == "VALIDATION_ERROR"


def test_session_cannot_be_hijacked(chat) -> None:
    first = chat.handle("cust-a", None, "how do I rotate an api key?")
    with pytest.raises(ChatError) as exc:
        chat.handle("cust-b", first.session_id, "how do I rotate an api key?")
    assert exc.value.code == "FORBIDDEN"


def test_ticket_creation_requires_confirmation_then_executes(chat) -> None:
    pending = chat.handle(
        "cust-ticket", None, "please create a ticket: the docs about keys are wrong"
    )
    assert pending.tool_call is not None
    assert pending.tool_call["state"] == "pending_confirmation"
    assert pending.tool_call["tool"] == "create_support_ticket"
    token = str(pending.tool_call["confirmation_token"])

    # Nothing was written yet.
    assert chat.store.list_tickets("cust-ticket") == []

    done = chat.handle("cust-ticket", pending.session_id, None, confirmation_token=token)
    assert done.tool_result is not None
    assert done.tool_result["status"] == "ok"
    ticket_id = done.tool_result["data"]["ticket_id"]  # type: ignore[index]
    assert ticket_id.startswith("TKT-")
    assert ticket_id in done.answer
    assert len(chat.store.list_tickets("cust-ticket")) == 1


def test_confirmation_token_is_single_use(chat) -> None:
    pending = chat.handle("cust-replay", None, "create a ticket about broken links please")
    token = str(pending.tool_call["confirmation_token"])  # type: ignore[index]
    chat.handle("cust-replay", pending.session_id, None, confirmation_token=token)
    with pytest.raises(ChatError) as exc:
        chat.handle("cust-replay", pending.session_id, None, confirmation_token=token)
    assert exc.value.code == "CONFIRMATION_EXPIRED"


def test_confirmation_token_is_bound_to_principal(chat) -> None:
    pending = chat.handle("cust-owner", None, "create a ticket about the missing examples")
    token = str(pending.tool_call["confirmation_token"])  # type: ignore[index]
    with pytest.raises(ChatError) as exc:
        chat.handle("cust-thief", pending.session_id, None, confirmation_token=token)
    assert exc.value.code == "FORBIDDEN"


def test_ticket_status_is_read_only_and_immediate(chat) -> None:
    ticket = chat.store.create_ticket(
        customer_id="cust-status",
        session_id="s1",
        subject="Key rotation fails",
        description="rotation endpoint returns 500",
        category="bug",
        severity="high",
        idempotency_key="status-key-1",
    )
    response = chat.handle(
        "cust-status", None, f"what is the ticket status of {ticket['ticket_id']}?"
    )
    assert response.tool_call is None, "read-only tools must not need confirmation"
    assert response.tool_result is not None
    assert response.tool_result["status"] == "ok"
    assert str(ticket["ticket_id"]) in response.answer


def test_ticket_status_of_another_customer_is_refused(chat) -> None:
    ticket = chat.store.create_ticket(
        customer_id="cust-other",
        session_id="s1",
        subject="Someone else's problem",
        description="should not be visible to other customers",
        category="account",
        severity="low",
        idempotency_key="status-key-2",
    )
    response = chat.handle(
        "cust-nosy", None, f"what is the ticket status of {ticket['ticket_id']}?"
    )
    assert response.tool_result is not None
    assert response.tool_result["status"] == "error"
    assert response.tool_result["code"] == "FORBIDDEN"


def test_tools_can_be_disabled_by_flag(settings, store) -> None:
    from app.core.gate import GroundingGate
    from app.embed.base import HashEmbedder
    from app.llm.mock import MockLLM
    from app.retrieval import Retriever
    from app.services.chat import ChatService

    disabled = settings.model_copy(update={"feature_tools": False})
    service = ChatService(
        disabled,
        store,
        Retriever(disabled, store, HashEmbedder(disabled.embedding_dim)),
        MockLLM(),
        GroundingGate(-1.0, -1.0, 0.0, 0.0, scorer=None),
        canary="CANARY-TEST-CANARY",
    )
    response = service.handle("cust-flags", None, "please create a ticket for me now")
    assert response.abstained
    assert response.abstain_reason == "SAFETY"


def test_invalid_tool_arguments_never_execute(chat) -> None:
    args, error = chat.executor.validate("create_support_ticket", {"subject": "hi"})
    assert args is None, "invalid arguments must not reach a handler"
    assert "invalid argument" in (error or "")
    assert chat.store.list_tickets("cust-bad") == []
