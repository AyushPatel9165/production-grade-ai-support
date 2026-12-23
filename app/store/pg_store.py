"""Postgres + pgvector backend (production path, D1/D2 in PRD section 7.4).

Dense search uses an HNSW cosine index; lexical search uses Postgres full-text
ranking (`ts_rank_cd`) over a generated `tsvector`. All statements are static SQL
with bound parameters - no string interpolation of user values.

Integration tests for this backend are marked `integration` and skip when no
database is reachable (see tests/integration/test_pg_store.py).
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Sequence
from typing import ClassVar

import numpy as np

from app.store.base import ChunkRecord, DocRecord, SearchHit

_DSN_DRIVER = re.compile(r"^(postgresql|postgres)\+[A-Za-z0-9_]+://")


def _normalise_dsn(dsn: str) -> str:
    """Strip a SQLAlchemy driver suffix: `postgresql+psycopg://` -> `postgresql://`.

    psycopg.connect() takes a libpq DSN, but DATABASE_URL is conventionally written
    in SQLAlchemy form; one string should work for both.
    """
    return _DSN_DRIVER.sub(r"\1://", dsn)


# Arbitrary but fixed: any constant works as long as every process uses the same one.
_SCHEMA_INIT_LOCK = 9_281_337


def render_ddl(dim: int) -> str:
    """Render the schema for a given embedding dimension.

    Deliberately a token replace, not `str.format()`: the DDL contains a literal JSON default
    (`'{}'::jsonb`), and `format()` reads that as positional field 0. The result was an
    `IndexError` at startup for *every* Postgres deployment - invisible to the sqlite-backed
    test suite and to `docker build`, and found the first time `docker compose up` actually ran
    (AC-16). `tests/test_pg_ddl.py` now renders the DDL without a database.
    """
    return _DDL.replace("__DIM__", str(int(dim)))


_DDL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS documents (
    doc_id       TEXT PRIMARY KEY,
    set_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    source_path  TEXT NOT NULL,
    url          TEXT NOT NULL DEFAULT '',
    doc_version  TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_current   BOOLEAN NOT NULL DEFAULT true,
    retired_at   TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id        TEXT PRIMARY KEY,
    doc_id          TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    text            TEXT NOT NULL,
    section_path    TEXT NOT NULL DEFAULT '',
    heading         TEXT NOT NULL DEFAULT '',
    char_start      INTEGER NOT NULL DEFAULT 0,
    char_end        INTEGER NOT NULL DEFAULT 0,
    token_count     INTEGER NOT NULL DEFAULT 0,
    content_hash    TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    chunker_version INTEGER NOT NULL DEFAULT 1,
    embedding       vector(__DIM__) NOT NULL,
    is_current      BOOLEAN NOT NULL DEFAULT true,
    retired_at      TIMESTAMPTZ,
    tsv             tsvector GENERATED ALWAYS AS (
                        to_tsvector('english', section_path || ' ' || text)
                    ) STORED,
    UNIQUE (doc_id, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks
    USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON chunks USING gin (tsv);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id         TEXT PRIMARY KEY,
    customer_id       TEXT NOT NULL,
    session_id        TEXT NOT NULL DEFAULT '',
    subject           TEXT NOT NULL,
    description       TEXT NOT NULL,
    category          TEXT NOT NULL,
    severity          TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'open',
    priority          TEXT NOT NULL DEFAULT 'P2',
    idempotency_key   TEXT NOT NULL UNIQUE,
    escalation_reason TEXT NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    escalated_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets(customer_id);
CREATE TABLE IF NOT EXISTS ticket_events (
    id         BIGSERIAL PRIMARY KEY,
    ticket_id  TEXT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload    JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor      TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tool_audit (
    audit_id     TEXT PRIMARY KEY,
    principal    TEXT NOT NULL,
    session_id   TEXT NOT NULL DEFAULT '',
    tool         TEXT NOT NULL,
    args_hash    TEXT NOT NULL,
    phase        TEXT NOT NULL,
    outcome_code TEXT NOT NULL DEFAULT '',
    latency_ms   DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tool_audit_created ON tool_audit(created_at);
CREATE TABLE IF NOT EXISTS idempotency (
    principal   TEXT NOT NULL,
    idem_key    TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (principal, idem_key)
);
CREATE TABLE IF NOT EXISTS feedback (
    feedback_id TEXT PRIMARY KEY,
    request_id  TEXT NOT NULL,
    principal   TEXT NOT NULL,
    rating      INTEGER NOT NULL CHECK (rating IN (-1, 0, 1)),
    reason_code TEXT,
    free_text   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (request_id, principal)
);
CREATE INDEX IF NOT EXISTS idx_feedback_request ON feedback(request_id);
CREATE TABLE IF NOT EXISTS index_meta (
    key   TEXT PRIMARY KEY,
    value JSONB NOT NULL
);
"""

_COLS = "c.chunk_id, c.doc_id, c.text, c.section_path, d.title, d.source_path, d.url"


def _as_float(value: object) -> float:
    """psycopg returns numerics as Decimal/float depending on the expression."""
    return float(str(value))


def _vec_literal(vector: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.7f}" for x in vector) + "]"


# Arbitrary but constant: the lock is per database, not per process.
_INGEST_LOCK_KEY = 726_314


class PgStore:
    backend = "postgres"

    def __init__(self, dsn: str, dim: int) -> None:
        # `postgresql+psycopg://` is a SQLAlchemy URL; psycopg.connect wants a
        # plain libpq DSN. Accepting both means one DATABASE_URL works everywhere.
        dsn = _normalise_dsn(dsn)
        import psycopg  # imported lazily so sqlite-only environments stay light

        if not 8 <= dim <= 8192:
            raise ValueError(f"unreasonable embedding dimension: {dim}")
        self.dsn = dsn
        self.dim = dim
        self._conn = psycopg.connect(dsn, autocommit=True)
        with self._conn.cursor() as cur:
            # Serialise schema initialisation. `CREATE EXTENSION IF NOT EXISTS` is *not* safe
            # under concurrency: two containers booting at once (the API and the one-shot
            # ingester, which is exactly what `make docker-up` starts) race on the catalogue's
            # unique index for extension names and one of them dies with
            # `UniqueViolation: pg_extension_name_index`. A transaction-scoped advisory lock
            # costs one round trip at startup and removes the race entirely.
            cur.execute("SELECT pg_advisory_lock(%s)", (_SCHEMA_INIT_LOCK,))
            try:
                cur.execute(render_ddl(dim))
                # Same reasoning as the SQLite backend: CREATE TABLE IF NOT EXISTS leaves an
                # old table alone, so the flag is added explicitly for indexes built before
                # KB-15.
                for table in ("documents", "chunks"):
                    cur.execute(
                        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "
                        "is_current BOOLEAN NOT NULL DEFAULT true"
                    )
                    cur.execute(
                        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS retired_at TIMESTAMPTZ"
                    )
            finally:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_SCHEMA_INIT_LOCK,))
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunks_current ON chunks(chunk_id) WHERE is_current"
            )

    @contextlib.contextmanager
    def ingest_lock(self):
        """Postgres advisory lock so two ingests queue instead of colliding.

        The AC-16 compose smoke ran two ingests at once and one died on
        `chunks_doc_id_content_hash_key`; the same thing happens when an operator runs
        `make docker-ingest` while a deploy is still ingesting.
        """
        with self._conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (_INGEST_LOCK_KEY,))
        try:
            yield
        finally:
            with self._conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_INGEST_LOCK_KEY,))

    def reset(self) -> None:
        with self._conn.cursor() as cur:
            cur.execute("TRUNCATE chunks, documents, index_meta")

    def upsert_document(self, doc: DocRecord) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO documents (doc_id, set_id, title, source_path, url,
                       doc_version, content_hash)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (doc_id) DO UPDATE SET
                     title=EXCLUDED.title, source_path=EXCLUDED.source_path,
                     url=EXCLUDED.url, doc_version=EXCLUDED.doc_version,
                     content_hash=EXCLUDED.content_hash,
                     is_current=true, retired_at=NULL""",
                (
                    doc.doc_id,
                    doc.set_id,
                    doc.title,
                    doc.source_path,
                    doc.url,
                    doc.doc_version,
                    doc.content_hash,
                ),
            )

    def upsert_chunks(self, chunks: Sequence[ChunkRecord], vectors: np.ndarray) -> int:
        if not chunks:
            return 0
        rows = [
            (
                c.chunk_id,
                c.doc_id,
                c.ordinal,
                c.text,
                c.section_path,
                c.heading,
                c.char_start,
                c.char_end,
                c.token_count,
                c.content_hash,
                c.embedding_model,
                c.chunker_version,
                _vec_literal(v),
            )
            for c, v in zip(chunks, vectors, strict=True)
        ]
        with self._conn.cursor() as cur:
            # A chunk id we are about to write wins over any *other* row that still holds
            # the same (doc_id, content_hash). Without this the unique constraint fires on a
            # re-ingest whose chunk boundaries moved, on a retired row that comes back, and
            # when two ingests overlap - observed as a `chunks_doc_id_content_hash_key`
            # violation during the AC-16 compose smoke. `existing_hashes` only looks at
            # current rows, so it cannot see the retired half of that collision.
            cur.execute(
                "DELETE FROM chunks WHERE doc_id = ANY(%s) AND content_hash = ANY(%s) "
                "AND NOT (chunk_id = ANY(%s))",
                (
                    list({c.doc_id for c in chunks}),
                    list({c.content_hash for c in chunks}),
                    list({c.chunk_id for c in chunks}),
                ),
            )
            cur.executemany(
                """INSERT INTO chunks (chunk_id, doc_id, ordinal, text, section_path,
                       heading, char_start, char_end, token_count, content_hash,
                       embedding_model, chunker_version, embedding)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)
                   ON CONFLICT (chunk_id) DO UPDATE SET
                     text=EXCLUDED.text, section_path=EXCLUDED.section_path,
                     heading=EXCLUDED.heading, token_count=EXCLUDED.token_count,
                     content_hash=EXCLUDED.content_hash, embedding=EXCLUDED.embedding,
                     is_current=true, retired_at=NULL""",
                rows,
            )
        return len(rows)

    def existing_hashes(self, doc_id: str) -> set[str]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT content_hash FROM chunks WHERE doc_id = %s AND is_current", (doc_id,)
            )
            return {r[0] for r in cur.fetchall()}

    def retire_stale_chunks(self, doc_id: str, keep_hashes: set[str]) -> int:
        """Flag chunks a re-ingested document no longer produces (KB-15)."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE chunks SET is_current=false, retired_at=now() "
                "WHERE doc_id = %s AND is_current AND NOT (content_hash = ANY(%s))",
                (doc_id, list(keep_hashes)),
            )
            return int(cur.rowcount or 0)

    def retire_document(self, doc_id: str) -> int:
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE chunks SET is_current=false, retired_at=now() "
                "WHERE doc_id = %s AND is_current",
                (doc_id,),
            )
            retired = int(cur.rowcount or 0)
            cur.execute(
                "UPDATE documents SET is_current=false, retired_at=now() WHERE doc_id = %s",
                (doc_id,),
            )
        return retired

    def reconcile_documents(self, set_id: str, live_doc_ids: set[str]) -> dict[str, int]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT doc_id FROM documents "
                "WHERE set_id = %s AND is_current AND NOT (doc_id = ANY(%s)) ORDER BY doc_id",
                (set_id, sorted(live_doc_ids)),
            )
            orphaned = [str(r[0]) for r in cur.fetchall()]
        return {doc_id: self.retire_document(doc_id) for doc_id in orphaned}

    def counts(self) -> dict[str, int]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT (SELECT count(*) FROM documents WHERE is_current),"
                "       (SELECT count(*) FROM chunks WHERE is_current),"
                "       (SELECT count(*) FROM documents WHERE NOT is_current),"
                "       (SELECT count(*) FROM chunks WHERE NOT is_current)"
            )
            docs, chunks, docs_retired, chunks_retired = cur.fetchone()  # type: ignore[misc]
        return {
            "documents": int(docs),
            "chunks": int(chunks),
            "documents_retired": int(docs_retired),
            "chunks_retired": int(chunks_retired),
        }

    def reset_customer_data(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self._conn.cursor() as cur:
            for table in ("ticket_messages", "tickets", "tool_audit", "idempotency", "feedback"):
                cur.execute(f"DELETE FROM {table}")
                counts[table] = int(cur.rowcount or 0)
        return counts

    def list_documents(
        self, include_retired: bool = False, limit: int = 200
    ) -> list[dict[str, object]]:
        where = "" if include_retired else "WHERE d.is_current"
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT d.doc_id, d.title, d.source_path, d.url, d.is_current, d.retired_at, "
                "  (SELECT count(*) FROM chunks c WHERE c.doc_id = d.doc_id AND c.is_current), "
                "  (SELECT count(*) FROM chunks c WHERE c.doc_id = d.doc_id AND NOT c.is_current) "
                f"FROM documents d {where} ORDER BY d.source_path LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
        return [
            {
                "doc_id": str(r[0]),
                "title": str(r[1]),
                "source_path": str(r[2]),
                "url": str(r[3]),
                "is_current": int(bool(r[4])),
                "retired_at": r[5].isoformat() if r[5] else None,
                "chunks": int(r[6]),
                "chunks_retired": int(r[7]),
            }
            for r in rows
        ]

    def restore_document(self, doc_id: str) -> int:
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE chunks SET is_current=true, retired_at=NULL "
                "WHERE doc_id = %s AND NOT is_current",
                (doc_id,),
            )
            restored = int(cur.rowcount or 0)
            cur.execute(
                "UPDATE documents SET is_current=true, retired_at=NULL WHERE doc_id = %s",
                (doc_id,),
            )
        return restored

    def record_tool_audit(
        self,
        principal: str,
        session_id: str,
        tool: str,
        args_hash: str,
        phase: str,
        outcome_code: str = "",
        latency_ms: float = 0.0,
    ) -> dict[str, object]:
        import uuid

        audit_id = f"aud_{uuid.uuid4().hex[:12]}"
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO tool_audit (audit_id, principal, session_id, tool, args_hash,
                       phase, outcome_code, latency_ms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    audit_id,
                    principal,
                    session_id,
                    tool,
                    args_hash,
                    phase,
                    outcome_code,
                    latency_ms,
                ),
            )
        return {"audit_id": audit_id, "tool": tool, "phase": phase}

    def list_tool_audit(self, limit: int = 50) -> list[dict[str, object]]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id, principal, session_id, tool, args_hash, phase, "
                "outcome_code, latency_ms, created_at FROM tool_audit "
                "ORDER BY created_at DESC, audit_id LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
        return [
            {
                "audit_id": str(r[0]),
                "principal": str(r[1]),
                "session_id": str(r[2]),
                "tool": str(r[3]),
                "args_hash": str(r[4]),
                "phase": str(r[5]),
                "outcome_code": str(r[6]),
                "latency_ms": float(r[7]),
                "created_at": r[8].isoformat(),  # type: ignore[union-attr]
            }
            for r in rows
        ]

    def remember_idempotent(self, principal: str, key: str, fingerprint: str, payload: str) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO idempotency (principal, idem_key, fingerprint, payload)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (principal, idem_key) DO UPDATE SET
                     fingerprint=EXCLUDED.fingerprint, payload=EXCLUDED.payload,
                     created_at=now()""",
                (principal, key, fingerprint, payload),
            )

    def find_idempotent(self, principal: str, key: str) -> dict[str, object] | None:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT fingerprint, payload, created_at FROM idempotency "
                "WHERE principal = %s AND idem_key = %s",
                (principal, key),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "fingerprint": str(row[0]),
            "payload": str(row[1]),
            "created_at": row[2].isoformat(),  # type: ignore[union-attr]
        }

    def record_feedback(
        self,
        principal: str,
        request_id: str,
        rating: int,
        reason_code: str | None,
        free_text: str | None,
    ) -> dict[str, object]:
        import uuid

        feedback_id = f"fb_{uuid.uuid4().hex[:12]}"
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO feedback (feedback_id, request_id, principal, rating,
                       reason_code, free_text)
                   VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (request_id, principal) DO UPDATE SET
                     rating=EXCLUDED.rating, reason_code=EXCLUDED.reason_code,
                     free_text=EXCLUDED.free_text, updated_at=now()
                   RETURNING feedback_id, request_id, rating, reason_code, created_at""",
                (feedback_id, request_id, principal, rating, reason_code, free_text),
            )
            row = cur.fetchone()
        if row is None:  # pragma: no cover - RETURNING always yields a row
            raise RuntimeError("feedback upsert returned no row")
        return {
            "feedback_id": str(row[0]),
            "request_id": str(row[1]),
            "rating": int(row[2]),
            "reason_code": row[3],
            "created_at": row[4].isoformat(),  # type: ignore[union-attr]
        }

    def feedback_summary(self) -> dict[str, int]:
        with self._conn.cursor() as cur:
            cur.execute("SELECT rating, COUNT(*) FROM feedback GROUP BY rating")
            rows = cur.fetchall()
        summary = {"total": 0, "up": 0, "down": 0, "neutral": 0}
        for rating, count in rows:
            summary["total"] += int(count)
            key = "up" if int(rating) == 1 else "down" if int(rating) == -1 else "neutral"
            summary[key] += int(count)
        return summary

    def set_index_meta(self, meta: dict[str, object]) -> None:
        with self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO index_meta (key, value) VALUES (%s, %s::jsonb) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                [(k, json.dumps(v)) for k, v in meta.items()],
            )

    def get_index_meta(self) -> dict[str, object]:
        with self._conn.cursor() as cur:
            cur.execute("SELECT key, value FROM index_meta")
            return {k: json.loads(v) if isinstance(v, str) else v for k, v in cur.fetchall()}

    def dense_search(self, vector: np.ndarray, top_k: int, model: str) -> list[SearchHit]:
        lit = _vec_literal(vector)
        with self._conn.cursor() as cur:
            cur.execute(
                f"""SELECT {_COLS}, 1 - (c.embedding <=> %s::vector) AS score
                    FROM chunks c JOIN documents d ON d.doc_id = c.doc_id
                    WHERE c.embedding_model = %s AND c.is_current
                    ORDER BY c.embedding <=> %s::vector
                    LIMIT %s""",
                (lit, model, lit, top_k),
            )
            rows = cur.fetchall()
        return self._to_hits(rows, "dense")

    def keyword_search(self, query: str, top_k: int) -> list[SearchHit]:
        with self._conn.cursor() as cur:
            cur.execute(
                f"""SELECT {_COLS}, ts_rank_cd(c.tsv, plainto_tsquery('english', %s)) AS score
                    FROM chunks c JOIN documents d ON d.doc_id = c.doc_id
                    WHERE c.tsv @@ plainto_tsquery('english', %s) AND c.is_current
                    ORDER BY score DESC
                    LIMIT %s""",
                (query, query, top_k),
            )
            rows = cur.fetchall()
        return self._to_hits(rows, "bm25")

    @staticmethod
    def _to_hits(rows: Sequence[Sequence[object]], retriever: str) -> list[SearchHit]:
        return [
            SearchHit(
                chunk_id=str(r[0]),
                doc_id=str(r[1]),
                text=str(r[2]),
                section_path=str(r[3]),
                title=str(r[4]),
                source_path=str(r[5]),
                url=str(r[6]),
                score=_as_float(r[7]),
                rank=i,
                retriever=retriever,
            )
            for i, r in enumerate(rows, start=1)
        ]

    # ---------------------------------------------------------------- tickets
    _PRIORITY: ClassVar[dict[str, str]] = {
        "urgent": "P0",
        "high": "P1",
        "medium": "P2",
        "low": "P3",
    }
    _TICKET_COLS = (
        "ticket_id, customer_id, session_id, subject, description, category, severity, "
        "status, priority, created_at::text, updated_at::text, escalated_at::text"
    )

    def _next_ticket_id(self) -> str:
        with self._conn.cursor() as cur:
            cur.execute("SELECT ticket_id FROM tickets ORDER BY ticket_id DESC LIMIT 1")
            row = cur.fetchone()
        nxt = 1 if row is None else int(str(row[0]).split("-")[1]) + 1
        return f"TKT-{nxt:04d}"

    @staticmethod
    def _ticket_dict(row: Sequence[object]) -> dict[str, object]:
        return {
            "ticket_id": row[0],
            "customer_id": row[1],
            "session_id": row[2],
            "subject": row[3],
            "description": row[4],
            "category": row[5],
            "severity": row[6],
            "status": row[7],
            "priority": row[8],
            "created_at": row[9],
            "updated_at": row[10],
            "escalated_at": row[11],
        }

    def create_ticket(
        self,
        customer_id: str,
        session_id: str,
        subject: str,
        description: str,
        category: str,
        severity: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        ticket_id = self._next_ticket_id()
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO tickets (ticket_id, customer_id, session_id, subject, description,
                       category, severity, status, priority, idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'open',%s,%s)""",
                (
                    ticket_id,
                    customer_id,
                    session_id,
                    subject,
                    description,
                    category,
                    severity,
                    self._PRIORITY.get(severity, "P2"),
                    idempotency_key,
                ),
            )
            cur.execute(
                "INSERT INTO ticket_events (ticket_id, event_type, actor) VALUES (%s,'created',%s)",
                (ticket_id, customer_id),
            )
        return self.get_ticket(ticket_id) or {}

    def _find(self, where: str, value: str) -> dict[str, object] | None:
        with self._conn.cursor() as cur:
            cur.execute(
                f"SELECT {self._TICKET_COLS} FROM tickets WHERE {where} = %s LIMIT 1",
                (value,),
            )
            row = cur.fetchone()
        return self._ticket_dict(row) if row else None

    def find_ticket_by_idempotency(self, key: str) -> dict[str, object] | None:
        return self._find("idempotency_key", key)

    def get_ticket(self, ticket_id: str) -> dict[str, object] | None:
        return self._find("ticket_id", ticket_id)

    def escalate_ticket(
        self, ticket_id: str, reason: str, urgency: str, actor: str
    ) -> dict[str, object]:
        import json

        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE tickets SET status = 'escalated', escalated_at = now(),
                       updated_at = now(), escalation_reason = %s WHERE ticket_id = %s""",
                (reason, ticket_id),
            )
            cur.execute(
                "INSERT INTO ticket_events (ticket_id, event_type, payload, actor)"
                " VALUES (%s,'escalated',%s::jsonb,%s)",
                (ticket_id, json.dumps({"reason": reason, "urgency": urgency}), actor),
            )
        ticket = self.get_ticket(ticket_id) or {}
        ticket["urgency"] = urgency
        return ticket

    def list_tickets(self, customer_id: str) -> list[dict[str, object]]:
        with self._conn.cursor() as cur:
            cur.execute(
                f"SELECT {self._TICKET_COLS} FROM tickets WHERE customer_id = %s"
                " ORDER BY created_at DESC",
                (customer_id,),
            )
            return [self._ticket_dict(r) for r in cur.fetchall()]

    def close(self) -> None:
        self._conn.close()
