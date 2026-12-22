"""Answer feedback (CHAT-05).

Feedback is the only signal that tells an operator "the gate let this through and the user
disagreed" - every eval number comes from a static dataset. The tests therefore cover the
boring properties that make it usable: it is scoped to one answer, it is idempotent per
(request, user), it never stores an unredacted key, and a bad rating is rejected at the edge.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "feedback.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS", f"chat:{hash_key('chat-key')};ticket:{hash_key('ticket-key')}"
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


HEADERS = {"X-API-Key": "chat-key"}


def _post(client: TestClient, **overrides) -> object:
    body = {"request_id": "req_abc123", "rating": 1, **overrides}
    return client.post("/v1/feedback", json=body, headers=HEADERS)


def test_feedback_is_recorded(client: TestClient) -> None:
    response = _post(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feedback_id"].startswith("fb_")
    assert body["request_id"] == "req_abc123"
    assert body["rating"] == 1
    assert body["created_at"]


def test_rating_is_validated(client: TestClient) -> None:
    response = _post(client, rating=5)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_unknown_fields_are_rejected(client: TestClient) -> None:
    response = _post(client, surprise="extra")
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_feedback_requires_auth(client: TestClient) -> None:
    response = client.post("/v1/feedback", json={"request_id": "req_1", "rating": 1})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_changing_your_mind_updates_instead_of_duplicating(client: TestClient) -> None:
    first = _post(client, rating=1).json()
    second = _post(client, rating=-1, reason_code="wrong_source").json()
    assert first["feedback_id"] == second["feedback_id"]
    assert second["rating"] == -1
    assert second["reason_code"] == "wrong_source"


def test_free_text_is_redacted_before_storage(client: TestClient) -> None:
    """A feedback box is where users paste tokens; a stored key is a leaked key."""
    fake_key = "sk-" + "live" + "-" + "0" * 20
    response = _post(client, rating=-1, free_text=f"it printed {fake_key} in the answer")
    assert response.status_code == 200

    from app.config import get_settings
    from app.store import open_store

    store = open_store(get_settings())
    row = store._conn.execute("SELECT free_text FROM feedback").fetchone()
    stored = row["free_text"] or ""
    assert fake_key not in stored, stored
    assert stored != f"it printed {fake_key} in the answer", "text was stored verbatim"
    assert "sk-" in stored, "the surrounding words should survive; only the secret is masked"
    store.close()


def test_summary_counts_by_rating(client: TestClient) -> None:
    _post(client, request_id="req_1", rating=1)
    _post(client, request_id="req_2", rating=-1)
    _post(client, request_id="req_3", rating=0)

    from app.config import get_settings
    from app.store import open_store

    store = open_store(get_settings())
    assert store.feedback_summary() == {"total": 3, "up": 1, "down": 1, "neutral": 1}
    store.close()


def test_feedback_is_counted_in_metrics(client: TestClient) -> None:
    from app.core.observability import METRICS

    METRICS.reset()
    _post(client, rating=-1)
    assert 'feedback_total{rating="down"}' in METRICS.render()
