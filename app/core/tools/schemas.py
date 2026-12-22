"""Strict tool argument schemas.

`extra="forbid"` and pattern/enum constraints mean a model cannot smuggle extra
fields (customer_id, status, ticket_id) into a tool call: validation rejects the
call before any handler runs (ACT-04, ACT-10).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TicketCategory = Literal["documentation_gap", "bug", "billing", "account", "security", "other"]
Severity = Literal["low", "medium", "high", "urgent"]
Urgency = Literal["low", "normal", "high"]

TICKET_ID_PATTERN = r"^TKT-\d{4,6}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateTicketArgs(StrictModel):
    subject: str = Field(min_length=5, max_length=120)
    description: str = Field(min_length=10, max_length=2000)
    category: TicketCategory = "other"
    severity: Severity = "medium"


class TicketStatusArgs(StrictModel):
    ticket_id: str = Field(pattern=TICKET_ID_PATTERN)


class EscalateArgs(StrictModel):
    ticket_id: str = Field(pattern=TICKET_ID_PATTERN)
    reason: str = Field(min_length=5, max_length=500)
    urgency: Urgency = "normal"


class FeedbackArgs(StrictModel):
    message_id: str = Field(min_length=1, max_length=64)
    rating: Literal[-1, 0, 1]
    reason_code: str | None = Field(default=None, max_length=64)
