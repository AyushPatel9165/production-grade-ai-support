"""Tool contracts: allowlist, strict schemas, ownership, idempotency (ACT-04..14)."""

from __future__ import annotations

import pytest
from app.core.tools.registry import ToolExecutor
from app.core.tools.schemas import CreateTicketArgs, EscalateArgs, TicketStatusArgs
from pydantic import ValidationError


def test_only_allowlisted_tools_pass(store) -> None:
    executor = ToolExecutor(store)
    assert executor.is_allowed("create_support_ticket")
    assert not executor.is_allowed("delete_account")
    args, error = executor.validate("delete_account", {})
    assert args is None
    assert "not allowlisted" in (error or "")


def test_extra_fields_are_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        CreateTicketArgs(
            subject="Key rotation fails",
            description="a long enough description",
            customer_id="attacker",
        )
    assert exc.value.errors()[0]["type"] == "extra_forbidden"


def test_ticket_id_pattern_is_enforced() -> None:
    with pytest.raises(ValidationError):
        TicketStatusArgs(ticket_id="12345")
    with pytest.raises(ValidationError):
        EscalateArgs(ticket_id="TKT-1", reason="not long enough to matter")


def test_state_changing_classification() -> None:
    assert ToolExecutor.is_state_changing("create_support_ticket")
    assert ToolExecutor.is_state_changing("escalate_ticket")
    assert not ToolExecutor.is_state_changing("get_ticket_status")


def test_create_is_idempotent_for_the_same_request(store) -> None:
    executor = ToolExecutor(store)
    args = CreateTicketArgs(
        subject="Cannot rotate my API key",
        description="The rotation endpoint returns 500 every time.",
    )
    first = executor.run("create_support_ticket", args, "cust-idem", "sess-1")
    second = executor.run("create_support_ticket", args, "cust-idem", "sess-1")
    assert first.data["ticket_id"] == second.data["ticket_id"]
    assert second.code == "DUPLICATE_RETURNED"


def test_server_assigns_ids_and_priority(store) -> None:
    executor = ToolExecutor(store)
    args = CreateTicketArgs(
        subject="Urgent outage", description="Everything is down right now.", severity="urgent"
    )
    outcome = executor.run("create_support_ticket", args, "cust-prio", "sess-2")
    assert outcome.data["status"] == "open"
    assert outcome.data["priority"] == "P0"
    assert str(outcome.data["ticket_id"]).startswith("TKT-")


def test_escalation_updates_status_and_records_event(store) -> None:
    executor = ToolExecutor(store)
    created = executor.run(
        "create_support_ticket",
        CreateTicketArgs(subject="Need human help", description="Please escalate this to a human."),
        "cust-esc",
        "sess-3",
    )
    ticket_id = str(created.data["ticket_id"])
    escalated = executor.run(
        "escalate_ticket",
        EscalateArgs(
            ticket_id=ticket_id, reason="Customer asked for a human agent", urgency="high"
        ),
        "cust-esc",
        "sess-3",
    )
    assert escalated.data["status"] == "escalated"
    assert escalated.data["escalated_at"]
