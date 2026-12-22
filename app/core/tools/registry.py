"""Tool registry: allowlist, schemas, execution and server-side authority.

Rules enforced here (not in the prompt):
- only tools in `TOOL_SPECS` can run (ACT-06);
- arguments must satisfy the strict schema (ACT-04);
- `customer_id`, `ticket_id`, `status`, `priority` and timestamps are assigned by
  the backend, never accepted from the model (ACT-10);
- state-changing tools are flagged so the service can demand confirmation (ACT-05).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from app.core.tools.schemas import CreateTicketArgs, EscalateArgs, TicketStatusArgs

ToolName = Literal["create_support_ticket", "get_ticket_status", "escalate_ticket"]

STATE_CHANGING: frozenset[str] = frozenset({"create_support_ticket", "escalate_ticket"})
READ_ONLY: frozenset[str] = frozenset({"get_ticket_status"})

_SCHEMAS = {
    "create_support_ticket": CreateTicketArgs,
    "get_ticket_status": TicketStatusArgs,
    "escalate_ticket": EscalateArgs,
}

TOOL_SPECS: list[dict[str, object]] = [
    {
        "type": "function",
        "function": {
            "name": "create_support_ticket",
            "description": (
                "Create a support ticket. Use only when the user asks for a ticket or the "
                "documentation cannot answer. Requires explicit user confirmation."
            ),
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["subject", "description"],
                "properties": {
                    "subject": {"type": "string", "minLength": 5, "maxLength": 120},
                    "description": {"type": "string", "minLength": 10, "maxLength": 2000},
                    "category": {
                        "type": "string",
                        "enum": [
                            "documentation_gap",
                            "bug",
                            "billing",
                            "account",
                            "security",
                            "other",
                        ],
                    },
                    "severity": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket_status",
            "description": "Look up the current status of an existing ticket by its ID.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ticket_id"],
                "properties": {"ticket_id": {"type": "string", "pattern": "^TKT-[0-9]{4,6}$"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_ticket",
            "description": "Escalate an existing ticket to a human agent. Requires confirmation.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ticket_id", "reason"],
                "properties": {
                    "ticket_id": {"type": "string", "pattern": "^TKT-[0-9]{4,6}$"},
                    "reason": {"type": "string", "minLength": 5, "maxLength": 500},
                    "urgency": {"type": "string", "enum": ["low", "normal", "high"]},
                },
            },
        },
    },
]


@dataclass
class ToolOutcome:
    status: Literal["ok", "error"]
    tool: str
    code: str = "OK"
    data: dict[str, object] = field(default_factory=dict)
    message: str = ""
    audit: dict[str, object] = field(default_factory=dict)

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"tool": self.tool, "status": self.status, "code": self.code}
        if self.status == "ok":
            payload["data"] = self.data
        else:
            payload["message"] = self.message
        return payload


class TicketTools:
    """Handlers. They receive the authenticated principal, never model input."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def create_ticket(self, principal: str, args: CreateTicketArgs, session_id: str) -> ToolOutcome:
        idempotency_key = hashlib.sha256(
            f"{principal}|{session_id}|{args.subject}|{args.description}".encode()
        ).hexdigest()[:32]
        existing = self.store.find_ticket_by_idempotency(idempotency_key)
        if existing:
            return ToolOutcome(
                status="ok",
                tool="create_support_ticket",
                code="DUPLICATE_RETURNED",
                data=existing,
                audit={"idempotency_key": idempotency_key, "replayed": True},
            )
        ticket = self.store.create_ticket(
            customer_id=principal,
            session_id=session_id,
            subject=args.subject,
            description=args.description,
            category=args.category,
            severity=args.severity,
            idempotency_key=idempotency_key,
        )
        return ToolOutcome(
            status="ok",
            tool="create_support_ticket",
            data=ticket,
            audit={"idempotency_key": idempotency_key, "replayed": False},
        )

    def get_status(self, principal: str, args: TicketStatusArgs) -> ToolOutcome:
        ticket = self.store.get_ticket(args.ticket_id)
        if ticket is None:
            return ToolOutcome(
                status="error",
                tool="get_ticket_status",
                code="NOT_FOUND",
                message=f"No ticket {args.ticket_id} exists.",
            )
        if ticket["customer_id"] != principal:
            return ToolOutcome(
                status="error",
                tool="get_ticket_status",
                code="FORBIDDEN",
                message="That ticket belongs to a different account.",
            )
        return ToolOutcome(status="ok", tool="get_ticket_status", data=ticket)

    def escalate(self, principal: str, args: EscalateArgs) -> ToolOutcome:
        ticket = self.store.get_ticket(args.ticket_id)
        if ticket is None:
            return ToolOutcome(
                status="error",
                tool="escalate_ticket",
                code="NOT_FOUND",
                message=f"No ticket {args.ticket_id} exists.",
            )
        if ticket["customer_id"] != principal:
            return ToolOutcome(
                status="error",
                tool="escalate_ticket",
                code="FORBIDDEN",
                message="That ticket belongs to a different account.",
            )
        updated = self.store.escalate_ticket(
            ticket_id=args.ticket_id, reason=args.reason, urgency=args.urgency, actor=principal
        )
        return ToolOutcome(status="ok", tool="escalate_ticket", data=updated)

    def execute(
        self,
        name: str,
        args: CreateTicketArgs | TicketStatusArgs | EscalateArgs,
        principal: str,
        session_id: str,
    ) -> ToolOutcome:
        if name == "create_support_ticket":
            return self.create_ticket(principal, args, session_id)  # type: ignore[arg-type]
        if name == "get_ticket_status":
            return self.get_status(principal, args)  # type: ignore[arg-type]
        if name == "escalate_ticket":
            return self.escalate(principal, args)  # type: ignore[arg-type]
        return ToolOutcome(status="error", tool=name, code="UNKNOWN_TOOL", message="Unknown tool.")


class ToolExecutor:
    def __init__(self, store: Any) -> None:
        self.tools = TicketTools(store)

    @staticmethod
    def is_allowed(name: str) -> bool:
        return name in _SCHEMAS

    @staticmethod
    def is_state_changing(name: str) -> bool:
        return name in STATE_CHANGING

    def validate(self, name: str, arguments: dict[str, object]) -> tuple[object | None, str | None]:
        """Returns (validated_args, error_message)."""
        schema: Any = _SCHEMAS.get(name)
        if schema is None:
            return None, f"tool {name!r} is not allowlisted"
        try:
            return schema.model_validate(arguments), None
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(p) for p in first.get("loc", ()))
            return None, f"invalid argument {location}: {first.get('msg')}"

    def run(self, name: str, args: object, principal: str, session_id: str) -> ToolOutcome:
        """Every tool call is a span and two counters: what ran, and whether it worked."""
        from app.core.observability import METRICS, span

        with span("tool", tool=name, state_changing=self.is_state_changing(name)) as fields:
            outcome = self.tools.execute(name, args, principal, session_id)  # type: ignore[arg-type]
            ok = bool(getattr(outcome, "ok", False))
            fields["ok"] = ok
            METRICS.inc("tool_calls_total", {"tool": name, "outcome": "ok" if ok else "error"})
            return outcome
