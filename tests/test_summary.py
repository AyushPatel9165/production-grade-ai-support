"""Structured ticket summaries (ANS-08).

The summary is what a human agent receives. It is assembled deterministically, which buys
three properties worth testing: it never invents a symptom, it still works when the model is
unavailable, and it carries the evidence the answer already used.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from app.core.summary import build_summary
from fastapi.testclient import TestClient


class _Citation:
    def __init__(self, doc_id: str, title: str, section: str, url: str) -> None:
        self.doc_id = doc_id
        self.title = title
        self.section_path = section
        self.url = url


def test_summary_quotes_the_complaint_and_suggests_a_priority() -> None:
    summary = build_summary(
        history=[{"role": "user", "content": "The API returns 429 after a few requests."}],
        question="The API returns 429 after a few requests. It is urgent for our launch.",
        citations=[_Citation("kb/errors.md", "Errors", "Rate limit exceeded", "https://x/errors")],
        confidence="medium",
    )
    assert summary.suggested_priority == "P1"  # "urgent" is a P1 hint
    assert any("429" in line for line in summary.symptoms)
    assert summary.evidence[0]["doc_id"] == "kb/errors.md"
    assert summary.customer_turns == 1


def test_priority_escalates_for_outages() -> None:
    summary = build_summary(history=[], question="Production is down for all users.")
    assert summary.suggested_priority == "P0"


def test_action_requests_do_not_invent_symptoms() -> None:
    summary = build_summary(history=[], question="Please create a ticket for me.")
    assert summary.symptoms == []
    assert summary.suggested_priority == "P2"


def test_summary_without_citations_is_still_valid() -> None:
    summary = build_summary(history=[], question="Something is broken.")
    assert summary.evidence == []
    assert summary.title


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "summary.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS",
        f"chat,ticket,admin:{hash_key('chat-key')};chat:{hash_key('other-key')}",
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


HEADERS = {"X-API-Key": "chat-key"}


def test_endpoint_summarises_the_session(client: TestClient) -> None:
    turn = client.post(
        "/v1/chat", json={"message": "the api returns 429 on every request"}, headers=HEADERS
    ).json()
    body = client.post(
        "/v1/summary",
        json={"session_id": turn["session_id"], "message": "the api returns 429 on every request"},
        headers=HEADERS,
    ).json()
    assert body["question"]
    assert body["suggested_priority"] == "P2"
    assert isinstance(body["steps_already_tried"], list)


def test_endpoint_refuses_another_principal_session(client: TestClient) -> None:
    """A session belongs to whoever created it; a summary is as sensitive as the chat."""
    turn = client.post(
        "/v1/chat", json={"message": "the api returns 429 on every request"}, headers=HEADERS
    ).json()
    other = client.post(
        "/v1/summary",
        json={"session_id": turn["session_id"], "message": "hi"},
        headers={"X-API-Key": "other-key"},
    )
    assert other.status_code == 403
    assert other.json()["code"] == "FORBIDDEN"


def test_unknown_session_is_adopted_not_rejected(client: TestClient) -> None:
    """A fresh browser tab sends no session id; that is a new session, not an error."""
    body = client.post(
        "/v1/summary",
        json={"session_id": "sess_fresh_tab", "message": "nothing works"},
        headers=HEADERS,
    ).json()
    assert body["question"] == "nothing works"
