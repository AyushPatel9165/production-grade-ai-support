"""Tool audit trail (ACT-14).

"What did the system actually do to a customer's account, on whose instruction, and was it
confirmed?" is the question an incident review asks first. Records are append-only, they
carry the arguments as a hash (a ticket description is free text a customer typed), and the
trail distinguishes a proposed action from an executed one.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS",
        f"chat,ticket,admin:{hash_key('admin-key')}",
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


HEADERS = {"X-API-Key": "admin-key"}


def test_pending_confirmation_is_audited(client: TestClient) -> None:
    body = client.post(
        "/v1/chat",
        json={"message": "please create a ticket about the rate limit error"},
        headers=HEADERS,
    ).json()
    audit = client.get("/v1/ops/audit", params={"limit": 10}, headers=HEADERS).json()
    phases = [(e["tool"], e["phase"]) for e in audit["entries"]]
    assert body["tool_call"]["state"] == "pending_confirmation"
    assert ("create_support_ticket", "pending_confirmation") in phases, phases
    assert audit["args_stored"] == "sha256 hash only"


def test_confirmed_action_records_execution(client: TestClient) -> None:
    first = client.post(
        "/v1/chat",
        json={"message": "please create a ticket about the rate limit error"},
        headers=HEADERS,
    ).json()
    token = first["tool_call"]["confirmation_token"]
    client.post(
        "/v1/chat",
        json={"session_id": first["session_id"], "confirmation_token": token},
        headers=HEADERS,
    )
    audit = client.get("/v1/ops/audit", params={"limit": 10}, headers=HEADERS).json()
    phases = [(e["tool"], e["phase"]) for e in audit["entries"]]
    assert ("create_support_ticket", "executed_confirmed") in phases, phases


def test_audit_never_stores_the_raw_description(client: TestClient) -> None:
    client.post(
        "/v1/chat",
        json={"message": "please create a ticket saying my email is customer@example.com"},
        headers=HEADERS,
    )
    audit = client.get("/v1/ops/audit", params={"limit": 10}, headers=HEADERS).json()
    blob = str(audit)
    assert "customer@example.com" not in blob
    assert all(len(entry["args_hash"]) == 32 for entry in audit["entries"])


def test_audit_requires_admin_scope(client: TestClient) -> None:
    from fastapi.testclient import TestClient as _TC  # noqa: F401  (type anchor)

    response = client.get("/v1/ops/audit", headers={"X-API-Key": "nope"})
    assert response.status_code == 401


def test_audit_endpoint_validates_limit(client: TestClient) -> None:
    assert client.get("/v1/ops/audit", params={"limit": 0}, headers=HEADERS).status_code == 400
