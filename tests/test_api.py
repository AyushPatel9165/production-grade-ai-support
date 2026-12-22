"""API contract: health, readiness and the retrieval endpoint (API-01, API-10)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_healthz_is_dependency_free(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok" and body["version"]


def test_readyz_reports_not_ready_on_empty_index(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["chunks"] == 0
    assert "ingest" in (body["detail"] or "")


def test_retrieval_endpoint_refuses_empty_index(client: TestClient) -> None:
    response = client.get("/v1/retrieval/debug", params={"q": "how do I rotate a key"})
    assert response.status_code == 503
    assert "ingest" in response.json()["detail"]


def test_retrieval_validates_query_length(client: TestClient) -> None:
    assert client.get("/v1/retrieval/debug", params={"q": "x"}).status_code == 422


def test_retrieval_rejects_unknown_mode(client: TestClient) -> None:
    response = client.get("/v1/retrieval/debug", params={"q": "hello there", "mode": "magic"})
    assert response.status_code == 422
