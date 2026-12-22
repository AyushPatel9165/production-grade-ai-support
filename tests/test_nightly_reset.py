"""The demo forgets its customers nightly (OD-04).

A public demo that creates tickets also collects strangers' half-written problem
descriptions. The reset must delete those and must *not* touch the index - an empty index
turns the demo into a 500, and a cron job that breaks the demo is worse than no cron job.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from app.store.sqlite_store import SqliteStore


@pytest.fixture()
def store(tmp_path):
    handle = SqliteStore(str(tmp_path / "reset.db"))
    yield handle
    handle.close()


def test_reset_deletes_customer_rows_and_keeps_the_index(store) -> None:
    # an index row: the reset must survive it
    from app.store.base import ChunkRecord, DocRecord

    store.upsert_document(
        DocRecord(
            doc_id="d1",
            set_id="s",
            title="Rate limits",
            source_path="errors.md",
            url="",
            doc_version="v1",
            content_hash="h",
        )
    )
    store.upsert_chunks(
        [
            ChunkRecord(
                chunk_id="c1",
                doc_id="d1",
                ordinal=0,
                text="429 means too many requests",
                section_path="Limit",
                heading="Limit",
                char_start=0,
                char_end=24,
                token_count=6,
                content_hash="ch1",
                embedding_model="hash",
                chunker_version="v1",
            )
        ],
        [[1.0, 0.0]],
    )
    store.record_tool_audit(
        principal="alice",
        session_id="s1",
        tool="create_support_ticket",
        phase="executed",
        args_hash="abc",
        outcome_code="TICKET_CREATED",
        latency_ms=1.0,
    )
    store.remember_idempotent("idem", "alice", "fp", json.dumps({"answer": "x"}))

    deleted = store.reset_customer_data()
    assert deleted["tool_audit"] == 1
    assert deleted["idempotency"] == 1
    assert store.counts()["chunks"] == 1
    assert store.list_tool_audit(limit=10) == []


def test_script_refuses_keep_days_rather_than_guessing(tmp_path) -> None:
    """Half-implemented retention is worse than none: say so and exit non-zero."""
    result = subprocess.run(
        [sys.executable, "scripts/nightly_reset.py", "--keep-days", "7"],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": "/usr/bin:/bin",
            "SQLITE_PATH": str(tmp_path / "x.db"),
            "STORE_BACKEND": "sqlite",
            "PYTHONPATH": ".",
        },
    )
    assert result.returncode == 2
    assert "refusing to guess" in result.stderr
