"""Store contract and records shared by both backends."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class DocRecord:
    doc_id: str
    set_id: str
    title: str
    source_path: str
    url: str
    doc_version: str
    content_hash: str


@dataclass(frozen=True)
class ChunkRecord:
    chunk_id: str
    doc_id: str
    ordinal: int
    text: str
    section_path: str
    heading: str
    char_start: int
    char_end: int
    token_count: int
    content_hash: str
    embedding_model: str
    chunker_version: int


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    doc_id: str
    score: float
    rank: int
    retriever: str
    text: str = ""
    title: str = ""
    section_path: str = ""
    source_path: str = ""
    url: str = ""

    def with_rank(self, rank: int, retriever: str | None = None) -> SearchHit:
        return SearchHit(
            chunk_id=self.chunk_id,
            doc_id=self.doc_id,
            score=self.score,
            rank=rank,
            retriever=retriever or self.retriever,
            text=self.text,
            title=self.title,
            section_path=self.section_path,
            source_path=self.source_path,
            url=self.url,
        )


class Store(Protocol):
    backend: str

    def reset(self) -> None: ...

    def ingest_lock(self):
        """Serialise corpus ingestion. No-op unless the backend supports it.

        Two ingests against one database interleave their reads of `existing_hashes`
        and then write the same rows; the Postgres backend takes an advisory lock so
        the second one waits instead of racing.
        """
        return contextlib.nullcontext()

    def upsert_document(self, doc: DocRecord) -> None: ...
    def upsert_chunks(self, chunks: Sequence[ChunkRecord], vectors: np.ndarray) -> int: ...
    def existing_hashes(self, doc_id: str) -> set[str]: ...
    # --- reconciliation (KB-15): nothing is hard-deleted, everything is flagged ---
    def retire_stale_chunks(self, doc_id: str, keep_hashes: set[str]) -> int: ...
    def retire_document(self, doc_id: str) -> int: ...
    def reconcile_documents(self, set_id: str, live_doc_ids: set[str]) -> dict[str, int]: ...
    def counts(self) -> dict[str, int]: ...
    def dense_search(self, vector: np.ndarray, top_k: int, model: str) -> list[SearchHit]: ...
    def keyword_search(self, query: str, top_k: int) -> list[SearchHit]: ...
    # --- tickets (Phase 2) ---
    def create_ticket(
        self,
        customer_id: str,
        session_id: str,
        subject: str,
        description: str,
        category: str,
        severity: str,
        idempotency_key: str,
    ) -> dict[str, object]: ...
    def find_ticket_by_idempotency(self, key: str) -> dict[str, object] | None: ...
    def get_ticket(self, ticket_id: str) -> dict[str, object] | None: ...
    def escalate_ticket(
        self, ticket_id: str, reason: str, urgency: str, actor: str
    ) -> dict[str, object]: ...
    def list_tickets(self, customer_id: str) -> list[dict[str, object]]: ...
    # --- demo sandbox (OD-04) ---
    def reset_customer_data(self) -> dict[str, int]:
        """Delete customer-generated rows, keep the index. Returns deleted counts."""
        ...

    # --- document administration (KB-08) ---
    def list_documents(
        self, include_retired: bool = False, limit: int = 200
    ) -> list[dict[str, object]]: ...
    def restore_document(self, doc_id: str) -> int: ...

    # --- tool audit (ACT-14) ---
    def record_tool_audit(
        self,
        principal: str,
        session_id: str,
        tool: str,
        args_hash: str,
        phase: str,
        outcome_code: str = "",
        latency_ms: float = 0.0,
    ) -> dict[str, object]: ...
    def list_tool_audit(self, limit: int = 50) -> list[dict[str, object]]: ...

    # --- idempotency (API-13) ---
    def remember_idempotent(
        self, principal: str, key: str, fingerprint: str, payload: str
    ) -> None: ...
    def find_idempotent(self, principal: str, key: str) -> dict[str, object] | None: ...

    # --- feedback (CHAT-05) ---
    def record_feedback(
        self,
        principal: str,
        request_id: str,
        rating: int,
        reason_code: str | None,
        free_text: str | None,
    ) -> dict[str, object]: ...
    def feedback_summary(self) -> dict[str, int]: ...
    def get_index_meta(self) -> dict[str, object]: ...
    def set_index_meta(self, meta: dict[str, object]) -> None: ...
    def close(self) -> None: ...
