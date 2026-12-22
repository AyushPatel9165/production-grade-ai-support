"""Authentication, scopes and rate limiting (API-07, API-08, SEC-12, SEC-15)."""

from __future__ import annotations

import pytest
from app.api.security import Authenticator, RateLimiter, hash_key, parse_api_keys
from fastapi.testclient import TestClient


def test_parse_api_keys_requires_scopes_and_secret() -> None:
    chat_hash = hash_key("a")
    admin_hash = hash_key("b")
    table = parse_api_keys(f"chat,ticket:{chat_hash};admin:{admin_hash}")
    assert table[chat_hash] == frozenset({"chat", "ticket"})
    assert table[admin_hash] == frozenset({"admin"})
    assert parse_api_keys("") == {}
    assert "garbage" not in str(parse_api_keys("garbage"))


def test_unknown_scope_is_a_configuration_error() -> None:
    with pytest.raises(ValueError, match="unknown scopes"):
        parse_api_keys(f"superuser:{hash_key('x')}")


def test_auth_dev_open_mode_only_outside_prod() -> None:
    auth = Authenticator("", "dev")
    principal = auth.authenticate(None)
    assert principal.anonymous
    assert principal.has("chat")


def test_auth_refuses_to_start_in_prod_without_keys() -> None:
    with pytest.raises(ValueError, match="AUTH_API_KEYS"):
        Authenticator("", "prod")


def test_auth_rejects_wrong_key() -> None:
    from fastapi import HTTPException

    auth = Authenticator(f"chat:{hash_key('right')}", "prod")
    with pytest.raises(HTTPException) as exc:
        auth.authenticate("wrong")
    assert exc.value.status_code == 401


def test_rate_limiter_allows_then_blocks() -> None:
    limiter = RateLimiter()
    assert limiter.check("key", "chat", limit=2, window_s=60)[0]
    assert limiter.check("key", "chat", limit=2, window_s=60)[0]
    allowed, retry_after = limiter.check("key", "chat", limit=2, window_s=60)
    assert not allowed
    assert retry_after >= 1


def test_rate_limiter_is_per_key() -> None:
    limiter = RateLimiter()
    limiter.check("a", "chat", limit=1, window_s=60)
    assert limiter.check("b", "chat", limit=1, window_s=60)[0]


@pytest.fixture()
def secured_client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "auth.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS", f"chat:{hash_key('chat-key')};ticket:{hash_key('ticket-key')}"
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as client:
        yield client
    get_settings.cache_clear()


def test_missing_key_is_401_with_envelope(secured_client: TestClient) -> None:
    response = secured_client.post("/v1/chat", json={"message": "hello there"})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_wrong_scope_is_403(secured_client: TestClient) -> None:
    response = secured_client.get("/v1/tickets/TKT-0001", headers={"X-API-Key": "chat-key"})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_chat_scope_can_chat(secured_client: TestClient) -> None:
    response = secured_client.post(
        "/v1/chat",
        json={"message": "how do I rotate an api key"},
        headers={"X-API-Key": "chat-key"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"]
    assert body["abstained"] is True  # empty index -> structured abstention, not a guess
    assert body["abstain_reason"] == "NO_RESULTS"


def test_rate_limit_returns_429_with_retry_after(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "rl.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("RATE_LIMIT_CHAT_PER_MIN", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as client:
        first = client.post("/v1/chat", json={"message": "first question"})
        second = client.post("/v1/chat", json={"message": "second question"})
    get_settings.cache_clear()

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["code"] == "RATE_LIMITED"
    assert int(second.headers["Retry-After"]) >= 1
