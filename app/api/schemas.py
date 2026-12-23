"""HTTP request/response models (API-04, API-12)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str | None = Field(default=None, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)
    confirmation_token: str | None = Field(default=None, max_length=128)


class CitationOut(BaseModel):
    n: int
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    url: str
    quote: str
    score: float


class ToolCallOut(BaseModel):
    state: Literal["pending_confirmation"]
    tool: str
    args_preview: dict[str, object]
    confirmation_token: str
    expires_in: int


class ChatResponseBody(BaseModel):
    request_id: str
    session_id: str
    answer: str
    citations: list[CitationOut]
    abstained: bool
    abstain_reason: str | None
    confidence: dict[str, object]
    gate: dict[str, object]
    degraded: bool
    degraded_reason: str | None
    tool_call: ToolCallOut | None
    tool_result: dict[str, object] | None
    usage: dict[str, object]
    latency_ms: dict[str, float]
    postcheck: dict[str, object]
    prompt_version: str
    model: str
    retrieval_mode: str
    # Masked credential-shaped strings, if any (SEC-11). Empty is the normal case.
    redactions: list[str] = []
    # True when this body is a replay of an earlier identical request (API-13).
    idempotent_replay: bool = False


class DocumentUploadBody(BaseModel):
    """Upload one Markdown page into the corpus and index it (KB-08).

    Path is validated against the corpus root in the ingester - an admin endpoint that can
    write anywhere is a remote code execution primitive wearing a badge.
    """

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._/-]+\.md$")
    content: str = Field(min_length=1, max_length=200_000)


class SummaryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=64)
    message: str | None = Field(default=None, max_length=4000)


class OpsSummaryOut(BaseModel):
    """One JSON document for the operator dashboard (OBS-06).

    The dashboard is a *view*: every number here is produced elsewhere (counters, store,
    settings) and re-used, never recomputed, so the page cannot disagree with /metrics.
    """

    environment: str
    version: str
    store_backend: str
    model: str
    index: dict[str, int]
    readiness: dict[str, object]
    metrics: dict[str, float]
    feedback: dict[str, int]
    sampling: dict[str, object]
    pricing: dict[str, str]


class FeedbackBody(BaseModel):
    """Answer feedback (CHAT-05, PRD §8.5).

    `request_id` is the id the chat response already returned, so feedback attaches to a
    specific answer rather than to "the last thing the user saw". `rating` is -1/0/1 because
    0 is a real signal - "seen, no opinion" - and it must be distinguishable from missing.
    """

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=64)
    rating: Literal[-1, 0, 1]
    reason_code: str | None = Field(default=None, max_length=64)
    free_text: str | None = Field(default=None, max_length=1000)


class FeedbackOut(BaseModel):
    feedback_id: str
    request_id: str
    rating: int
    reason_code: str | None
    created_at: str


class TicketOut(BaseModel):
    ticket_id: str
    customer_id: str
    subject: str
    description: str
    category: str
    severity: str
    status: str
    priority: str
    created_at: str | None = None
    updated_at: str | None = None
    escalated_at: str | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    details: dict[str, object] = Field(default_factory=dict)


class SessionMessagesOut(BaseModel):
    """`GET /v1/sessions/{session_id}/messages` (PRD §17.1).

    Sessions are in-process and owner-scoped (CHAT-02), so this is the *current process's*
    view of a conversation - which is exactly what the chat UI needs and exactly why the
    response says so instead of implying durable storage.
    """

    session_id: str
    messages: list[dict[str, str]]
    count: int
    durable: bool = False


class EscalateTicketBody(BaseModel):
    """`POST /v1/tickets/{ticket_id}/escalate` (PRD §17.1) - the HTTP form of the chat tool."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="Escalated by the customer", min_length=1, max_length=280)
    urgency: Literal["low", "normal", "high"] = "high"


class ReindexOut(BaseModel):
    """`POST /v1/admin/reindex` (PRD §17.1).

    Re-running against an unchanged corpus must add **0** chunks (KB-07); the counters are
    returned so the operator can see that instead of taking it on trust.
    """

    set_id: str
    documents: int
    chunks: int
    chunks_added: int
    chunks_unchanged: int
    documents_added: int
    documents_unchanged: int
    duration_ms: float
    reset: bool
