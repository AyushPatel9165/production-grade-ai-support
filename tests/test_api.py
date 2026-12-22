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
    body = response.json()
    assert body["code"] == "DEPENDENCY_UNAVAILABLE"
    assert "ingest" in body["message"]
    assert body["request_id"].startswith("req_")


def test_request_id_header_is_returned(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.headers["X-Request-ID"].startswith("req_")


def test_validation_errors_use_the_error_envelope(client: TestClient) -> None:
    response = client.get("/v1/retrieval/debug", params={"q": "x"})
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_retrieval_rejects_unknown_mode(client: TestClient) -> None:
    response = client.get("/v1/retrieval/debug", params={"q": "hello there", "mode": "magic"})
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_chat_requires_a_message(client: TestClient) -> None:
    response = client.post("/v1/chat", json={})
    assert response.status_code == 503 or response.status_code == 400
    assert set(response.json()) >= {"code", "message", "request_id"}
