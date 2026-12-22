"""Idempotent chat retries (API-13).

A client that times out cannot tell "the server never got it" from "the server answered and I
lost the reply". Retrying is therefore mandatory on the client side and must be safe on the
server side, or every flaky network creates a duplicate ticket.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "idem.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat:{hash_key('chat-key')}")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


HEADERS = {"X-API-Key": "chat-key"}


def _post(client: TestClient, message: str, key: str | None):
    headers = dict(HEADERS)
    if key:
        headers["Idempotency-Key"] = key
    return client.post("/v1/chat", json={"message": message}, headers=headers)


def test_same_key_and_message_replays_the_answer(client: TestClient) -> None:
    first = _post(client, "how do I rotate an api key", "key-1")
    second = _post(client, "how do I rotate an api key", "key-1")
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["request_id"] == second.json()["request_id"]
    assert second.json()["idempotent_replay"] is True
    assert first.json()["idempotent_replay"] is False


def test_same_key_with_a_different_message_is_a_conflict(client: TestClient) -> None:
    _post(client, "how do I rotate an api key", "key-2")
    conflict = _post(client, "how do I rotate a key AND delete my account", "key-2")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"


def test_different_keys_are_independent(client: TestClient) -> None:
    first = _post(client, "how do I rotate an api key", "key-3")
    other = _post(client, "how do I rotate an api key", "key-4")
    assert first.json()["request_id"] != other.json()["request_id"]
    assert other.json()["idempotent_replay"] is False


def test_without_a_key_every_call_is_new(client: TestClient) -> None:
    first = _post(client, "how do I rotate an api key", None)
    second = _post(client, "how do I rotate an api key", None)
    assert first.json()["request_id"] != second.json()["request_id"]


def test_replay_is_counted_in_metrics(client: TestClient) -> None:
    from app.core.observability import METRICS

    METRICS.reset()
    _post(client, "how do I rotate an api key", "key-5")
    _post(client, "how do I rotate an api key", "key-5")
    assert "idempotent_replays_total" in METRICS.render()
