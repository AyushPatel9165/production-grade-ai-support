"""The Postgres schema is rendered without a database, because that is where it broke.

`docker compose up` (AC-16) crashed on the very first line of schema creation:

    IndexError: Replacement index 0 out of range for positional args tuple

The DDL was passed through `str.format(dim=...)`, and one of its defaults is a literal
`'{}'::jsonb`. `format()` reads those braces as positional field 0. Every Postgres deployment
was dead on arrival, while the sqlite-backed suite and `docker build` stayed green - the
failure only needed a real database to appear.

These tests render the DDL as a string, which needs no server, and check that the schema the
code talks to actually exists in it.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.store.pg_store import render_ddl

# Every table the Store protocol reads or writes. If a backend gains a table in one store, the
# other has to gain it too; this is the cheap way to notice.
TABLES = (
    "documents",
    "chunks",
    "index_meta",
    "tickets",
    "ticket_events",
    "feedback",
    "tool_audit",
    "idempotency",
)


def test_ddl_renders_without_raising() -> None:
    sql = render_ddl(384)
    assert sql and sql.strip()


def test_embedding_dimension_is_substituted() -> None:
    sql = render_ddl(1024)
    assert "vector(1024)" in sql
    assert "__DIM__" not in sql
    assert "{dim}" not in sql


def test_literal_json_braces_survive() -> None:
    """The exact construct that broke `format()` must come through untouched."""
    sql = render_ddl(384)
    assert "'{}'::jsonb" in sql


def test_no_unresolved_placeholders_remain() -> None:
    sql = render_ddl(384)
    assert not re.search(r"\{(dim|__DIM__)\}", sql)


def test_every_store_table_is_created() -> None:
    sql = render_ddl(384)
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql))
    missing = [table for table in TABLES if table not in created]
    assert not missing, missing


def test_pgvector_extension_and_index_exist() -> None:
    sql = render_ddl(384)
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "USING hnsw" in sql or "USING ivfflat" in sql


def test_schema_init_is_serialised_behind_an_advisory_lock() -> None:
    """Two containers booting at once raced on `CREATE EXTENSION` and one of them died.

    `make docker-up` starts the API and the one-shot ingester together; both call
    `CREATE EXTENSION IF NOT EXISTS vector`, which is not concurrency-safe in Postgres - one
    session wins the catalogue's unique index and the other gets
    `UniqueViolation: pg_extension_name_index`. The guard has to be in the code, because the
    race is a property of the deployment, not of the schema.
    """
    source = Path("app/store/pg_store.py").read_text(encoding="utf-8")
    assert "pg_advisory_lock" in source
    assert "pg_advisory_unlock" in source
    # and the unlock must be in a finally, or a failed migration holds the lock forever
    locked = source.split("pg_advisory_lock")[1]
    assert "finally" in locked.split("pg_advisory_unlock")[0]
