"""Soft-delete and reconciliation (KB-15).

The failure this prevents: an operator deletes a page, or rewrites one so it becomes
shorter, and the index keeps serving the old text - so the copilot cites a paragraph that no
longer exists in the approved corpus. Nothing crashes, no test was failing, and the answer
looks as confident as before.

Everything is soft (`is_current` + `retired_at`): a wrong delete is reversible, and the audit
trail of what the corpus used to say survives.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from app.config import Settings
from app.embed.base import HashEmbedder
from app.ingest import ingest_corpus
from app.retrieval import Retriever

LONG = "This paragraph explains how to rotate an API key without downtime. " * 20
OTHER = "Rate limits return a 429 response with a Retry-After header. " * 20
EXTRA = "Invoices are generated on the first day of each month. " * 20


def _settings(tmp_path: Path, docs: dict[str, str], reset_dir: bool = True) -> Settings:
    set_dir = tmp_path / "kb-set"
    set_dir.mkdir(parents=True, exist_ok=True)
    if reset_dir:
        for path in set_dir.glob("*.md"):
            path.unlink()
    for name, body in docs.items():
        (set_dir / name).write_text(body, encoding="utf-8")
    return Settings(
        app_env="test",
        store_backend="sqlite",
        sqlite_path=tmp_path / "index" / "kb.db",
        data_dir=tmp_path,
        corpus_set_id="kb-set",
        embedding_backend="hash",
        embedding_model="hash-384",
        embedding_dim=384,
    )


def _store(settings: Settings):
    from app.store.sqlite_store import SqliteStore

    return SqliteStore(settings.sqlite_path)


def _texts(retriever: Retriever, query: str) -> list[str]:
    return [hit.text for hit in retriever.retrieve(query, mode="hybrid", top_k=5).hits]


def test_deleted_file_is_retired_and_no_longer_retrievable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = _settings(
        tmp_path, {"auth.md": f"# Auth\n\n{LONG}", "errors.md": f"# Errors\n\n{OTHER}"}
    )
    store = _store(settings)
    embedder = HashEmbedder(settings.embedding_dim)
    ingest_corpus(settings, store, embedder, reset=True)

    retriever = Retriever(settings, store, embedder)
    assert any(
        "rotate an api key" in text.lower() for text in _texts(retriever, "rotate an API key")
    )

    # The operator deletes the page and re-runs ingestion.
    (tmp_path / "kb-set" / "auth.md").unlink()
    report = ingest_corpus(settings, store, embedder)

    assert report.docs_retired == 1, report.to_dict()
    assert report.chunks_retired >= 1
    texts = _texts(retriever, "rotate an API key")
    assert not any("rotate an API key" in text.lower() for text in texts), texts
    counts = store.counts()
    assert counts["documents"] == 1
    assert counts["documents_retired"] == 1
    assert counts["chunks_retired"] >= 1
    store.close()


def test_shortened_document_retires_its_leftover_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = _settings(tmp_path, {"guide.md": f"# Guide\n\n{LONG}\n\n{OTHER}\n\n{EXTRA}"})
    store = _store(settings)
    embedder = HashEmbedder(settings.embedding_dim)
    first = ingest_corpus(settings, store, embedder, reset=True)
    assert first.chunks_total >= 2, first.to_dict()

    # Rewrite the page without the invoice section.
    (tmp_path / "kb-set" / "guide.md").write_text(
        f"# Guide\n\n{LONG}\n\n{OTHER}\n", encoding="utf-8"
    )
    second = ingest_corpus(settings, store, embedder)

    assert second.chunks_retired >= 1, second.to_dict()
    texts = _texts(Retriever(settings, store, embedder), "invoices generated first day")
    assert not any("Invoices are generated" in text for text in texts), texts
    store.close()


def test_reconciliation_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = _settings(tmp_path, {"a.md": f"# A\n\n{LONG}", "b.md": f"# B\n\n{OTHER}"})
    store = _store(settings)
    embedder = HashEmbedder(settings.embedding_dim)
    ingest_corpus(settings, store, embedder, reset=True)

    (tmp_path / "kb-set" / "b.md").unlink()
    first = ingest_corpus(settings, store, embedder)
    second = ingest_corpus(settings, store, embedder)

    assert first.docs_retired == 1
    assert second.docs_retired == 0, "a second run retired the same document again"
    assert second.chunks_added == 0
    assert second.chunks_retired == 0
    store.close()


def test_re_added_document_comes_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Soft delete must be reversible: a retired page that returns is served again."""
    monkeypatch.chdir(tmp_path)
    settings = _settings(tmp_path, {"auth.md": f"# Auth\n\n{LONG}"})
    store = _store(settings)
    embedder = HashEmbedder(settings.embedding_dim)
    ingest_corpus(settings, store, embedder, reset=True)

    body = (tmp_path / "kb-set" / "auth.md").read_text(encoding="utf-8")
    (tmp_path / "kb-set" / "auth.md").unlink()
    assert ingest_corpus(settings, store, embedder).docs_retired == 1
    assert store.counts()["documents"] == 0

    (tmp_path / "kb-set" / "auth.md").write_text(body, encoding="utf-8")
    report = ingest_corpus(settings, store, embedder)

    assert report.chunks_added >= 1
    counts = store.counts()
    assert counts["documents"] == 1
    assert counts["chunks_retired"] == 0, "revived chunks stayed flagged as retired"
    assert _texts(Retriever(settings, store, embedder), "rotate an API key")
    store.close()


def test_reset_does_not_try_to_reconcile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = _settings(tmp_path, {"a.md": f"# A\n\n{LONG}"})
    store = _store(settings)
    embedder = HashEmbedder(settings.embedding_dim)
    ingest_corpus(settings, store, embedder, reset=True)
    second = ingest_corpus(settings, store, embedder, reset=True)
    assert second.docs_retired == 0
    assert second.chunks_added == second.chunks_total
    store.close()


def test_old_database_gains_the_flag_on_open(tmp_path: Path) -> None:
    """An index built before KB-15 must not keep serving stale rows silently."""
    import sqlite3

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE documents (doc_id TEXT PRIMARY KEY, set_id TEXT NOT NULL, title TEXT NOT NULL,
            source_path TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
            doc_version TEXT NOT NULL DEFAULT '', content_hash TEXT NOT NULL,
            ingested_at TEXT NOT NULL DEFAULT (datetime('now')));
        CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL, text TEXT NOT NULL,
            section_path TEXT NOT NULL DEFAULT '', heading TEXT NOT NULL DEFAULT '',
            char_start INTEGER NOT NULL DEFAULT 0, char_end INTEGER NOT NULL DEFAULT 0,
            token_count INTEGER NOT NULL DEFAULT 0, content_hash TEXT NOT NULL,
            embedding_model TEXT NOT NULL, chunker_version INTEGER NOT NULL DEFAULT 1,
            embedding BLOB NOT NULL, UNIQUE (doc_id, content_hash));
        """
    )
    conn.execute(
        "INSERT INTO documents VALUES ('old/a.md','old','A','a.md','','v1','h1',datetime('now'))"
    )
    conn.commit()
    conn.close()

    from app.store.sqlite_store import SqliteStore

    store = SqliteStore(db)
    columns = {row["name"] for row in store._conn.execute("PRAGMA table_info(chunks)")}
    assert {"is_current", "retired_at"} <= columns
    assert store.counts()["documents"] == 1
    assert store.retire_document("old/a.md") == 0
    assert store.counts()["documents_retired"] == 1
    store.close()
