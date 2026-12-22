"""Deterministic tool routing for turns where the documentation says nothing.

"Where is my ticket TKT-0007?" has no answer in the knowledge base, so the
grounding gate correctly refuses to generate from documents. But the request is
perfectly serviceable - it is answered by a *tool*, not by documentation.

This module recognises those requests from their surface form (a formatted ticket
ID plus an action verb). It is deliberately narrow and deterministic:

  * it never invents arguments - a ticket ID must match `TKT-\\d{4,6}`;
  * it only *proposes*; the registry still validates, authorises and (for
    state-changing tools) demands a confirmation token;
  * with a real model, tool selection is model-driven; this router is the
    fallback that keeps the abstain path useful instead of dead.

Requirement: ACT-04 (tool allowlist), ACT-14 (no invented identifiers).
"""

from __future__ import annotations

import re

TICKET_ID = re.compile(r"\bTKT-\d{4,6}\b")
_ESCALATE = ("escalate", "human agent", "human being", "talk to a person", "real person")
_STATUS = ("status", "state of", "update on", "where is my", "what happened to")
_CREATE = ("create a ticket", "open a ticket", "raise a ticket", "file a ticket", "new ticket")


_HOW_TO = ("how ", "what ", "why ", "when ", "where ", "can i ", "should i ", "does ")


def detect(message: str) -> tuple[str, dict[str, object]] | None:
    """Return `(tool_name, arguments)` for an unambiguous ticket request."""
    text = message.lower()
    ticket = TICKET_ID.search(message.upper())
    asking_a_question = text.lstrip().startswith(_HOW_TO) or "?" in text

    if ticket and any(hint in text for hint in _ESCALATE):
        return (
            "escalate_ticket",
            {
                "ticket_id": ticket.group(0),
                "reason": message[:280],
                "urgency": "high",
            },
        )
    if ticket and any(hint in text for hint in _STATUS):
        return ("get_ticket_status", {"ticket_id": ticket.group(0)})
    # "How do I create a ticket?" is a documentation question, not an instruction.
    if asking_a_question and ticket is None:
        return None
    if any(hint in text for hint in _CREATE):
        return (
            "create_support_ticket",
            {
                "subject": message[:100],
                "description": message[:1000],
                "category": "documentation_gap",
                "severity": (
                    "high" if any(w in text for w in ("urgent", "down", "broken")) else "medium"
                ),
            },
        )
    return None
