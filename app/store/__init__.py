"""Storage backends. Postgres+pgvector is the production path; SQLite exists so
tests and local evaluation run with zero services (PRD section 10.6)."""

from app.store.base import ChunkRecord, DocRecord, SearchHit, Store

__all__ = ["ChunkRecord", "DocRecord", "SearchHit", "Store", "open_store"]


def open_store(settings: object):
    backend = settings.store_backend  # type: ignore[attr-defined]
    if backend == "postgres":
        from app.store.pg_store import PgStore

        return PgStore(str(settings.database_url), int(settings.embedding_dim))  # type: ignore[attr-defined]
    from app.store.sqlite_store import SqliteStore

    return SqliteStore(settings.sqlite_path)  # type: ignore[attr-defined]
