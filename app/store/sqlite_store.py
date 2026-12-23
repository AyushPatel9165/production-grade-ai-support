"""SQLite backend: dev/test store with numpy dense search and rank-bm25.

Deliberately simple and explicit - the point is that retrieval logic can be
exercised and evaluated without Postgres. Published numbers are produced with
this backend *and* re-checked against Postgres once the integration job runs.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar

import numpy as np
from rank_bm25 import BM25Okapi

from app.store.base import ChunkRecord, DocRecord, SearchHit

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id       TEXT PRIMARY KEY,
    set_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    source_path  TEXT NOT NULL,
    url          TEXT NOT NULL DEFAULT '',
    doc_version  TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    ingested_at  TEXT NOT NULL DEFAULT (datetime('now')),
    is_current   INTEGER NOT NULL DEFAULT 1,
    retired_at   TEXT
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
    embedding       BLOB NOT NULL,
    is_current      INTEGER NOT NULL DEFAULT 1,
    retired_at      TEXT,
    UNIQUE (doc_id, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id       TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL,
    session_id      TEXT NOT NULL DEFAULT '',
    subject         TEXT NOT NULL,
    description     TEXT NOT NULL,
    category        TEXT NOT NULL,
    severity        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open',
    priority        TEXT NOT NULL DEFAULT 'P2',
    idempotency_key TEXT NOT NULL UNIQUE,
    escalation_reason TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    escalated_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets(customer_id);
CREATE TABLE IF NOT EXISTS ticket_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id  TEXT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload    TEXT NOT NULL DEFAULT '{}',
    actor      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS tool_audit (
    audit_id     TEXT PRIMARY KEY,
    principal    TEXT NOT NULL,
    session_id   TEXT NOT NULL DEFAULT '',
    tool         TEXT NOT NULL,
    args_hash    TEXT NOT NULL,
    phase        TEXT NOT NULL,
    outcome_code TEXT NOT NULL DEFAULT '',
    latency_ms   REAL NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_tool_audit_created ON tool_audit(created_at);
CREATE TABLE IF NOT EXISTS idempotency (
    principal   TEXT NOT NULL,
    idem_key    TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload     TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (principal, idem_key)
);
CREATE TABLE IF NOT EXISTS feedback (
    feedback_id TEXT PRIMARY KEY,
    request_id  TEXT NOT NULL,
    principal   TEXT NOT NULL,
    rating      INTEGER NOT NULL CHECK (rating IN (-1, 0, 1)),
    reason_code TEXT,
    free_text   TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (request_id, principal)
);
CREATE INDEX IF NOT EXISTS idx_feedback_request ON feedback(request_id);
CREATE TABLE IF NOT EXISTS index_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_TOKEN = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class SqliteStore:
    backend = "sqlite"

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._ensure_flags()
        self._conn.commit()
        self._dense_cache: tuple[int, np.ndarray, list[str]] | None = None
        self._bm25_cache: tuple[int, BM25Okapi, list[str]] | None = None

    # ------------------------------------------------------------------ write
    def reset(self) -> None:
        self._conn.executescript(
            "DELETE FROM chunks; DELETE FROM documents; DELETE FROM index_meta;"
        )
        self._conn.commit()
        self._dense_cache = None
        self._bm25_cache = None

    def upsert_document(self, doc: DocRecord) -> None:
        self._conn.execute(
            """INSERT INTO documents
                   (doc_id, set_id, title, source_path, url, doc_version, content_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(doc_id) DO UPDATE SET
                 title=excluded.title, source_path=excluded.source_path,
                 url=excluded.url, doc_version=excluded.doc_version,
                 content_hash=excluded.content_hash,
                 is_current=1, retired_at=NULL""",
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
        self._conn.commit()

    def ingest_lock(self):
        """No-op: a SQLite file is single-writer, so there is nothing to serialise.

        Deliberately still present - `ingest_corpus` calls it unconditionally, and a store
        without the method fails at the call site instead of skipping the guard.
        """
        return contextlib.nullcontext()

    def upsert_chunks(self, chunks: Sequence[ChunkRecord], vectors: np.ndarray) -> int:
        if not chunks:
            return 0
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors length mismatch")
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
                np.asarray(v, dtype=np.float32).tobytes(),
            )
            for c, v in zip(chunks, vectors, strict=True)
        ]
        # Same defence as the Postgres path: release any *other* row holding a
        # (doc_id, content_hash) we are about to write, including retired rows that
        # `existing_hashes` cannot see. Keeping both backends behaviourally identical is
        # what makes the SQLite test suite evidence about the production path.
        doc_ids = sorted({c.doc_id for c in chunks})
        hashes = sorted({c.content_hash for c in chunks})
        chunk_ids = sorted({c.chunk_id for c in chunks})
        self._conn.execute(
            "DELETE FROM chunks WHERE doc_id IN ({}) AND content_hash IN ({}) "
            "AND chunk_id NOT IN ({})".format(
                ",".join("?" * len(doc_ids)),
                ",".join("?" * len(hashes)),
                ",".join("?" * len(chunk_ids)),
            ),
            (*doc_ids, *hashes, *chunk_ids),
        )
        self._conn.executemany(
            """INSERT INTO chunks (chunk_id, doc_id, ordinal, text, section_path, heading,
                   char_start, char_end, token_count, content_hash, embedding_model,
                   chunker_version, embedding)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(chunk_id) DO UPDATE SET
                 text=excluded.text, section_path=excluded.section_path,
                 heading=excluded.heading, token_count=excluded.token_count,
                 content_hash=excluded.content_hash, embedding=excluded.embedding,
                 is_current=1, retired_at=NULL""",
            rows,
        )
        self._conn.commit()
        self._dense_cache = None
        self._bm25_cache = None
        return len(rows)

    def _ensure_flags(self) -> None:
        """Add the KB-15 columns to a database created before soft delete existed.

        `CREATE TABLE IF NOT EXISTS` skips an existing table, so an old index would keep
        working while silently ignoring `is_current` - and a stale chunk would stay
        retrievable forever. Adding the columns here is the cheapest migration that keeps
        both schema versions readable without dragging Alembic into a single-node demo.
        """
        for table in ("documents", "chunks"):
            existing = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if "is_current" not in existing:
                self._conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN is_current INTEGER NOT NULL DEFAULT 1"
                )
            if "retired_at" not in existing:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN retired_at TEXT")

    def retire_stale_chunks(self, doc_id: str, keep_hashes: set[str]) -> int:
        """Flag chunks of a re-ingested document that the new version no longer produces."""
        cur = self._conn.execute(
            "SELECT chunk_id, content_hash FROM chunks WHERE doc_id = ? AND is_current = 1",
            (doc_id,),
        )
        stale = [row["chunk_id"] for row in cur if row["content_hash"] not in keep_hashes]
        if stale:
            self._conn.executemany(
                "UPDATE chunks SET is_current = 0, retired_at = datetime('now') "
                "WHERE chunk_id = ? AND is_current = 1",
                [(chunk_id,) for chunk_id in stale],
            )
            self._conn.commit()
            self._dense_cache = None
            self._bm25_cache = None
        return len(stale)

    def retire_document(self, doc_id: str) -> int:
        """Soft-delete one document and its chunks; returns the number of chunks retired."""
        cur = self._conn.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE doc_id = ? AND is_current = 1", (doc_id,)
        )
        retired = int(cur.fetchone()["n"])
        self._conn.execute(
            "UPDATE documents SET is_current = 0, retired_at = datetime('now') WHERE doc_id = ?",
            (doc_id,),
        )
        self._conn.execute(
            "UPDATE chunks SET is_current = 0, retired_at = datetime('now') "
            "WHERE doc_id = ? AND is_current = 1",
            (doc_id,),
        )
        self._conn.commit()
        self._dense_cache = None
        self._bm25_cache = None
        return retired

    def reconcile_documents(self, set_id: str, live_doc_ids: set[str]) -> dict[str, int]:
        """Retire documents in `set_id` whose source disappeared from the corpus.

        Returns `{doc_id: chunks_retired}` so the ingest report can say *how much* vanished,
        not just that something did.
        """
        cur = self._conn.execute(
            "SELECT doc_id FROM documents WHERE set_id = ? AND is_current = 1", (set_id,)
        )
        orphaned = sorted(row["doc_id"] for row in cur if row["doc_id"] not in live_doc_ids)
        return {doc_id: self.retire_document(doc_id) for doc_id in orphaned}

    def existing_hashes(self, doc_id: str) -> set[str]:
        cur = self._conn.execute(
            "SELECT content_hash FROM chunks WHERE doc_id = ? AND is_current = 1", (doc_id,)
        )
        return {row["content_hash"] for row in cur}

    def counts(self) -> dict[str, int]:
        """Current rows are what retrieval sees; retired rows are reported separately."""
        docs = self._conn.execute(
            "SELECT COUNT(*) AS n FROM documents WHERE is_current = 1"
        ).fetchone()["n"]
        chunks = self._conn.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE is_current = 1"
        ).fetchone()["n"]
        docs_retired = self._conn.execute(
            "SELECT COUNT(*) AS n FROM documents WHERE is_current = 0"
        ).fetchone()["n"]
        chunks_retired = self._conn.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE is_current = 0"
        ).fetchone()["n"]
        return {
            "documents": docs,
            "chunks": chunks,
            "documents_retired": docs_retired,
            "chunks_retired": chunks_retired,
        }

    def reset_customer_data(self) -> dict[str, int]:
        """Wipe tickets, messages, audit and idempotency rows; leave the corpus alone.

        OD-04: the public demo may create tickets, so it has to forget them nightly - a demo
        that accumulates strangers' half-typed problems is a data-retention problem.
        """
        counts: dict[str, int] = {}
        for table in ("ticket_messages", "tickets", "tool_audit", "idempotency", "feedback"):
            try:
                row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            except sqlite3.OperationalError:
                continue
            counts[table] = int(row["n"])
            self._conn.execute(f"DELETE FROM {table}")
        self._conn.commit()
        self._conn.execute("VACUUM")
        return counts

    def list_documents(
        self, include_retired: bool = False, limit: int = 200
    ) -> list[dict[str, object]]:
        """Every indexed document with its chunk counts, current or retired (KB-08)."""
        where = "" if include_retired else "WHERE d.is_current = 1"
        rows = self._conn.execute(
            "SELECT d.doc_id, d.title, d.source_path, d.url, d.is_current, d.retired_at, "
            "  (SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.doc_id AND c.is_current = 1) "
            "    AS chunks, "
            "  (SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.doc_id AND c.is_current = 0) "
            "    AS chunks_retired "
            f"FROM documents d {where} ORDER BY d.source_path LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def restore_document(self, doc_id: str) -> int:
        """Un-retire a document and its chunks; returns the number of chunks restored."""
        cur = self._conn.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE doc_id = ? AND is_current = 0", (doc_id,)
        )
        restored = int(cur.fetchone()["n"])
        self._conn.execute(
            "UPDATE documents SET is_current = 1, retired_at = NULL WHERE doc_id = ?", (doc_id,)
        )
        self._conn.execute(
            "UPDATE chunks SET is_current = 1, retired_at = NULL WHERE doc_id = ?", (doc_id,)
        )
        self._conn.commit()
        self._dense_cache = None
        self._bm25_cache = None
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
        """Append-only record of a tool invocation (ACT-14).

        Arguments are stored as a **hash**, never as text: a ticket description is free
        text a customer typed, and an audit log is exactly the place where that leaks
        forever. The hash is enough to correlate two rows for the same call.
        """
        audit_id = f"aud_{uuid.uuid4().hex[:12]}"
        self._conn.execute(
            """INSERT INTO tool_audit (audit_id, principal, session_id, tool, args_hash,
                   phase, outcome_code, latency_ms)
               VALUES (?,?,?,?,?,?,?,?)""",
            (audit_id, principal, session_id, tool, args_hash, phase, outcome_code, latency_ms),
        )
        self._conn.commit()
        return {
            "audit_id": audit_id,
            "tool": tool,
            "phase": phase,
            "outcome_code": outcome_code,
        }

    def list_tool_audit(self, limit: int = 50) -> list[dict[str, object]]:
        rows = self._conn.execute(
            "SELECT audit_id, principal, session_id, tool, args_hash, phase, outcome_code, "
            "latency_ms, created_at FROM tool_audit ORDER BY created_at DESC, audit_id LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def remember_idempotent(self, principal: str, key: str, fingerprint: str, payload: str) -> None:
        """Store a response for replay (API-13). Same (principal, key) reuses the row."""
        self._conn.execute(
            """INSERT INTO idempotency (principal, idem_key, fingerprint, payload)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(principal, idem_key) DO UPDATE SET
                 fingerprint=excluded.fingerprint, payload=excluded.payload,
                 created_at=datetime('now')""",
            (principal, key, fingerprint, payload),
        )
        self._conn.commit()

    def find_idempotent(self, principal: str, key: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT fingerprint, payload, created_at FROM idempotency "
            "WHERE principal = ? AND idem_key = ?",
            (principal, key),
        ).fetchone()
        if row is None:
            return None
        return {
            "fingerprint": row["fingerprint"],
            "payload": row["payload"],
            "created_at": row["created_at"],
        }

    def record_feedback(
        self,
        principal: str,
        request_id: str,
        rating: int,
        reason_code: str | None,
        free_text: str | None,
    ) -> dict[str, object]:
        """One row per (request, principal): changing your mind updates, it does not duplicate."""
        feedback_id = f"fb_{uuid.uuid4().hex[:12]}"
        self._conn.execute(
            """INSERT INTO feedback (feedback_id, request_id, principal, rating,
                   reason_code, free_text)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(request_id, principal) DO UPDATE SET
                 rating=excluded.rating, reason_code=excluded.reason_code,
                 free_text=excluded.free_text, updated_at=datetime('now')""",
            (feedback_id, request_id, principal, rating, reason_code, free_text),
        )
        self._conn.commit()
        cur = self._conn.execute(
            "SELECT feedback_id, request_id, rating, reason_code, created_at "
            "FROM feedback WHERE request_id = ? AND principal = ?",
            (request_id, principal),
        )
        row = cur.fetchone()
        return {
            "feedback_id": row["feedback_id"],
            "request_id": row["request_id"],
            "rating": int(row["rating"]),
            "reason_code": row["reason_code"],
            "created_at": row["created_at"],
        }

    def feedback_summary(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT rating, COUNT(*) AS n FROM feedback GROUP BY rating"
        ).fetchall()
        summary = {"total": 0, "up": 0, "down": 0, "neutral": 0}
        for row in rows:
            summary["total"] += int(row["n"])
            key = "up" if row["rating"] == 1 else "down" if row["rating"] == -1 else "neutral"
            summary[key] += int(row["n"])
        return summary

    def set_index_meta(self, meta: dict[str, object]) -> None:
        self._conn.executemany(
            "INSERT INTO index_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [(k, json.dumps(v)) for k, v in meta.items()],
        )
        self._conn.commit()

    def get_index_meta(self) -> dict[str, object]:
        return {
            row["key"]: json.loads(row["value"])
            for row in self._conn.execute("SELECT key, value FROM index_meta")
        }

    # ------------------------------------------------------------------- read
    def _load_dense(self) -> tuple[np.ndarray, list[str]]:
        n = self.counts()["chunks"]
        if self._dense_cache is None or self._dense_cache[0] != n:
            cur = self._conn.execute(
                "SELECT chunk_id, embedding FROM chunks WHERE is_current = 1 ORDER BY chunk_id"
            )
            ids: list[str] = []
            vecs: list[np.ndarray] = []
            for row in cur:
                ids.append(row["chunk_id"])
                vecs.append(np.frombuffer(row["embedding"], dtype=np.float32))
            mat = np.vstack(vecs) if vecs else np.zeros((0, 1), dtype=np.float32)
            self._dense_cache = (n, mat, ids)
        return self._dense_cache[1], self._dense_cache[2]

    def _load_bm25(self) -> tuple[BM25Okapi, list[str]]:
        n = self.counts()["chunks"]
        if self._bm25_cache is None or self._bm25_cache[0] != n:
            cur = self._conn.execute(
                "SELECT chunk_id, text, section_path FROM chunks WHERE is_current = 1 "
                "ORDER BY chunk_id"
            )
            ids: list[str] = []
            corpus: list[list[str]] = []
            for row in cur:
                ids.append(row["chunk_id"])
                corpus.append(tokenize(f"{row['section_path']} {row['text']}"))
            self._bm25_cache = (n, BM25Okapi(corpus) if corpus else None, ids)  # type: ignore[arg-type]
        return self._bm25_cache[1], self._bm25_cache[2]  # type: ignore[return-value]

    def _hydrate(self, rows: dict[str, float], retriever: str, top_k: int) -> list[SearchHit]:
        """Attach document metadata to ranked chunk ids, preserving rank order."""
        if not rows:
            return []
        ids = list(rows)[:top_k]
        placeholders = ",".join("?" * len(ids))
        sql = (
            "SELECT c.chunk_id, c.doc_id, c.text, c.section_path, d.title, d.source_path, d.url "
            "FROM chunks c JOIN documents d ON d.doc_id = c.doc_id "
            f"WHERE c.chunk_id IN ({placeholders}) AND c.is_current = 1"
        )
        info = {row["chunk_id"]: row for row in self._conn.execute(sql, ids)}
        hits: list[SearchHit] = []
        for rank, cid in enumerate(ids, start=1):
            row = info.get(cid)
            if row is None:
                continue
            hits.append(
                SearchHit(
                    chunk_id=cid,
                    doc_id=row["doc_id"],
                    score=float(rows[cid]),
                    rank=rank,
                    retriever=retriever,
                    text=row["text"],
                    title=row["title"],
                    section_path=row["section_path"],
                    source_path=row["source_path"],
                    url=row["url"],
                )
            )
        return hits

    def dense_search(self, vector: np.ndarray, top_k: int, model: str) -> list[SearchHit]:
        mat, ids = self._load_dense()
        if mat.size == 0:
            return []
        query = np.asarray(vector, dtype=np.float32)
        if query.shape[0] != mat.shape[1]:
            raise ValueError(
                f"embedding dimension mismatch: query={query.shape[0]} index={mat.shape[1]}. "
                "The index was built with a different EMBEDDING_MODEL - re-ingest."
            )
        scores = mat @ query
        order = np.argsort(-scores)[:top_k]
        return self._hydrate(
            {ids[i]: float(scores[i]) for i in order if scores[i] > -1.0}, "dense", top_k
        )

    def keyword_search(self, query: str, top_k: int) -> list[SearchHit]:
        bm25, ids = self._load_bm25()
        if bm25 is None:
            return []
        scores = bm25.get_scores(tokenize(query))
        order = np.argsort(-np.asarray(scores))[:top_k]
        ranked = {ids[i]: float(scores[i]) for i in order if scores[i] > 0.0}
        return self._hydrate(ranked, "bm25", top_k)

    # ---------------------------------------------------------------- tickets
    _PRIORITY: ClassVar[dict[str, str]] = {
        "urgent": "P0",
        "high": "P1",
        "medium": "P2",
        "low": "P3",
    }

    def _next_ticket_id(self) -> str:
        row = self._conn.execute(
            "SELECT ticket_id FROM tickets ORDER BY ticket_id DESC LIMIT 1"
        ).fetchone()
        nxt = 1 if row is None else int(str(row["ticket_id"]).split("-")[1]) + 1
        return f"TKT-{nxt:04d}"

    @staticmethod
    def _ticket_row(row: sqlite3.Row) -> dict[str, object]:
        keys = set(row.keys())
        out: dict[str, object] = {
            "ticket_id": row["ticket_id"],
            "customer_id": row["customer_id"],
            "session_id": row["session_id"],
            "subject": row["subject"],
            "description": row["description"],
            "category": row["category"],
            "severity": row["severity"],
            "status": row["status"],
            "priority": row["priority"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "escalated_at": row["escalated_at"] if "escalated_at" in keys else None,
        }
        return out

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
        with self._conn:
            self._conn.execute(
                """INSERT INTO tickets (ticket_id, customer_id, session_id, subject, description,
                       category, severity, status, priority, idempotency_key)
                   VALUES (?,?,?,?,?,?,?,'open',?,?)""",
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
            self._conn.execute(
                "INSERT INTO ticket_events (ticket_id, event_type, payload, actor)"
                " VALUES (?,?,?,?)",
                (ticket_id, "created", "{}", customer_id),
            )
        return self.get_ticket(ticket_id) or {}

    def find_ticket_by_idempotency(self, key: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM tickets WHERE idempotency_key = ?", (key,)
        ).fetchone()
        return self._ticket_row(row) if row else None

    def get_ticket(self, ticket_id: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        return self._ticket_row(row) if row else None

    def escalate_ticket(
        self, ticket_id: str, reason: str, urgency: str, actor: str
    ) -> dict[str, object]:
        with self._conn:
            self._conn.execute(
                """UPDATE tickets SET status = 'escalated', escalated_at = datetime('now'),
                       updated_at = datetime('now'), escalation_reason = ?
                   WHERE ticket_id = ?""",
                (reason, ticket_id),
            )
            self._conn.execute(
                "INSERT INTO ticket_events (ticket_id, event_type, payload, actor)"
                " VALUES (?,?,?,?)",
                (
                    ticket_id,
                    "escalated",
                    json.dumps({"reason": reason, "urgency": urgency}),
                    actor,
                ),
            )
        ticket = self.get_ticket(ticket_id) or {}
        ticket["urgency"] = urgency
        return ticket

    def list_tickets(self, customer_id: str) -> list[dict[str, object]]:
        rows = self._conn.execute(
            "SELECT * FROM tickets WHERE customer_id = ? ORDER BY created_at DESC", (customer_id,)
        )
        return [self._ticket_row(r) for r in rows]

    def close(self) -> None:
        self._conn.close()
