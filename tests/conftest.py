"""Shared fixtures: a tiny fixture corpus ingested into a throwaway SQLite index."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Point the settings loader at a file that does not exist. Creating a real `.env`
# (which every developer does) used to be able to switch feature flags under the
# test suite - streaming went 200 -> 404 purely because `.env.example` still said
# FEATURE_STREAMING=false.
os.environ["APP_ENV_FILE"] = str(Path(__file__).resolve().parent / ".env-not-loaded")

from app.config import Settings
from app.ingest import ingest_corpus

FIXTURE_DOCS = {
    "auth.md": """# Authentication

## Rotating an API key

Create a new key before revoking the old one so traffic never fails.
Keep both keys active for the overlap window, then revoke the old key.

```bash
curl -X POST https://api.example.com/keys/rotate
```

## Scopes

Keys are scoped to chat, ticket or admin operations.
""",
    "errors.md": """# Errors

## Rate limit exceeded

The API returns 429 with a Retry-After header when you exceed the limit.

## Validation error

A 400 response means the request body failed schema validation.
""",
    "billing.md": """# Billing

## Invoices

Invoices are generated on the first day of each month and emailed to the
billing contact on file.
""",
}


@pytest.fixture(scope="session")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    root = tmp_path_factory.mktemp("corpus")
    set_dir = root / "fixture-set"
    set_dir.mkdir(parents=True)
    for name, body in FIXTURE_DOCS.items():
        (set_dir / name).write_text(body, encoding="utf-8")
    db = root / "index" / "test.db"
    return Settings(
        app_env="test",
        store_backend="sqlite",
        sqlite_path=db,
        data_dir=root,
        corpus_set_id="fixture-set",
        embedding_backend="hash",
        embedding_model="hash-384",
        embedding_dim=384,
        feature_rerank=False,
    )


@pytest.fixture(scope="session")
def store(settings: Settings):
    from app.embed.base import HashEmbedder
    from app.store.sqlite_store import SqliteStore

    store = SqliteStore(settings.sqlite_path)
    ingest_corpus(settings, store, HashEmbedder(settings.embedding_dim), reset=True)
    yield store
    store.close()


@pytest.fixture()
def retriever(settings: Settings, store):
    from app.embed.base import HashEmbedder
    from app.retrieval import Retriever

    return Retriever(settings, store, HashEmbedder(settings.embedding_dim))


@pytest.fixture()
def chat(settings: Settings, store):
    """ChatService wired to the fixture index with the deterministic mock LLM."""
    from app.core.gate import GroundingGate
    from app.embed.base import HashEmbedder
    from app.llm.mock import MockLLM
    from app.retrieval import Retriever
    from app.services.chat import ChatService

    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    gate = GroundingGate(
        relevance_min=-1.0,
        top1_min=-1.0,
        margin_min=0.0,
        coverage_min=0.0,
        scorer=None,
    )
    return ChatService(settings, store, retriever, MockLLM(), gate, canary="CANARY-TEST-CANARY")
