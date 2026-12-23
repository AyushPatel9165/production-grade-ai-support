"""Deterministic tool routing for turns where the documentation says nothing.

"Where is my ticket TKT-0007?" has no answer in the knowledge base, so the
grounding gate correctly refuses to generate from documents. But the request is
perfectly serviceable - it is answered by a *tool*, not by documentation.

This module recognises those requests from their surface form (a formatted ticket
ID plus an action verb). It is deliberately narrow and deterministic:

  * it never invents arguments - a ticket ID must match `TKT-\\d{4,6}`, and the ID it uses is
    the one written next to the action it chose, not merely the first one in the message;
  * it only *proposes*; the registry still validates, authorises and (for
    state-changing tools) demands a confirmation token;
  * with a real model, tool selection is model-driven; this router is the
    fallback that keeps the abstain path useful instead of dead.

Messages that ask for two things are read **clause by clause** (EVALUATION §23). The first
clause that names an action decides, and a clause whose action is conditional ("check X and if
it is still open, escalate it") resolves to the read, because acting before knowing the state is
exactly the mistake the confirmation flow exists to prevent. Before that, the router picked the
first *verb it recognised* anywhere in the text and the first ticket ID anywhere in the text,
which on a two-intent message is wrong twice over: the wrong tool with the wrong ID.

Requirement: ACT-04 (tool allowlist), ACT-14 (no invented identifiers).
"""

from __future__ import annotations

import re

TICKET_ID = re.compile(r"\bTKT-\d{4,6}\b")

_ESCALATE = (
    "escalate",
    "human agent",
    "human being",
    "talk to a person",
    "real person",
    "a human",
    "human support",
)
_STATUS = (
    "status",
    "state of",
    "update on",
    "where is my",
    "what happened to",
    "look up",
    "lookup",
    "check",
    "check on",
)
_CREATE = (
    "create a ticket",
    "create a support ticket",
    "open a ticket",
    "raise a ticket",
    "file a ticket",
    "new ticket",
)

# A clause that only asks how the product works is documentation, not an instruction.
_HOW_TO = re.compile(r"^\s*(how (do|can|should|would) (i|we)|what is the best way to)\b", re.I)
_CONDITIONAL = ("if ", "once ", "in case ", "provided ")

_CLAUSE_SPLIT = re.compile(
    r"(?:[,;?!]\s*(?:and\s+)?(?:then|also|after that)?\s*|\bthen\b|\band also\b|\band\b|"
    r"\.\s+)",
    re.I,
)


def _clauses(message: str) -> list[str]:
    parts = [part.strip() for part in _CLAUSE_SPLIT.split(message)]
    return [part for part in parts if part]


def _escalation_args(match: str, message: str) -> dict[str, object]:
    return {"ticket_id": match, "reason": message[:280], "urgency": "high"}


def detect(message: str) -> tuple[str, dict[str, object]] | None:
    """Return `(tool_name, arguments)` for the first action the message asks for.

    `None` when the message asks for no action, or nothing the router can serve with the IDs it
    was actually given.
    """
    text = message.lower()
    clauses = _clauses(message)
    if not clauses:
        clauses = [message]
    all_ids = TICKET_ID.findall(message.upper())

    for index, clause in enumerate(clauses):
        lowered = clause.lower()
        ids = TICKET_ID.findall(clause.upper())
        ticket = ids[0] if ids else (all_ids[0] if all_ids else None)
        escalate = any(hint in lowered for hint in _ESCALATE)
        status = any(hint in lowered for hint in _STATUS)
        create = any(hint in lowered for hint in _CREATE)
        conditional = any(hint in lowered for hint in _CONDITIONAL) or any(
            later.lower().strip().startswith(_CONDITIONAL)
            for later in clauses[index + 1 : index + 2]
        )

        if escalate and ticket and (status or conditional):
            # "Check X first and if it is still open escalate it": read before acting.
            return ("get_ticket_status", {"ticket_id": ticket})
        if escalate and ticket:
            return ("escalate_ticket", _escalation_args(ticket, message))
        if status and ticket:
            return ("get_ticket_status", {"ticket_id": ticket})
        if create and not _HOW_TO.match(clause):
            severity = (
                "high" if any(word in text for word in ("urgent", "down", "broken")) else "medium"
            )
            return (
                "create_support_ticket",
                {
                    "subject": message[:100],
                    "description": message[:1000],
                    "category": "documentation_gap",
                    "severity": severity,
                },
            )
        if ticket and escalate:
            # an escalation with no ID yet: the caller must supply one
            return None
    return None
