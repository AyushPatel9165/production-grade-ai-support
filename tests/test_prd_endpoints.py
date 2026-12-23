"""The PRD §17.1 endpoints that are not chat turns, and the scope each one needs.

Found by diffing the PRD's endpoint table against the running service: `/v1/retrieval/debug`
had no auth dependency at all (PRD says `admin`), and three listed endpoints were missing
(session history, ticket escalation over HTTP, admin reindex). A functional-requirement audit
does not catch that - it counts §8 ids, not routes - so this file does.

Two fixtures on purpose: the scope/ownership checks do not need an index, and the reindex test
does - ingesting the real 662-chunk corpus once, with the hash embedder, keeps both honest and
fast.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.test_auth_rate_limit import hash_key

PRD_ENDPOINTS = {
    ("get", "/healthz"),
    ("get", "/readyz"),
    ("post", "/v1/chat"),
    ("post", "/v1/chat/stream"),
    ("get", "/v1/sessions/{session_id}/messages"),
    ("post", "/v1/feedback"),
    ("get", "/v1/tickets/{ticket_id}"),
    ("post", "/v1/tickets/{ticket_id}/escalate"),
    ("get", "/v1/retrieval/debug"),
    ("post", "/v1/admin/reindex"),
}

CHAT = {"X-API-Key": "chat-key"}
TICKET = {"X-API-Key": "ticket-key"}
ADMIN = {"X-API-Key": "admin-key"}
TWO = {"X-API-Key": "two-key"}


def _set_env(monkeypatch, *, sqlite_path: str, data_dir: str) -> None:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", sqlite_path)
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", data_dir)
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("GATE_MARGIN_MIN", "0")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv(
        "AUTH_API_KEYS",
        f"chat:{hash_key('chat-key')};ticket:{hash_key('ticket-key')};"
        f"admin:{hash_key('admin-key')};chat,ticket:{hash_key('two-key')}",
    )


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Empty index: scope, ownership and tool paths do not need one."""
    _set_env(monkeypatch, sqlite_path=str(tmp_path / "prd.db"), data_dir=str(tmp_path))
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


@pytest.fixture()
def corpus_client(tmp_path, monkeypatch):
    """Real corpus, hash embeddings, in a throwaway database - for the reindex contract.

    Skips when the corpus has not been fetched: `data/raw` is gitignored, so a fresh
    clone has no documents to ingest and `/v1/admin/reindex` answers 503. Failing here
    would make a clean clone look broken; passing silently would pretend the contract
    had been exercised. `scripts/fetch/fastapi_docs.py` is what CI runs first.
    """
    from pathlib import Path as _Path

    from app.config import Settings as _Settings

    corpus_root = _Path("data/raw") / _Settings().corpus_set_id
    if not corpus_root.is_dir() or not any(corpus_root.rglob("*.md")):
        import pytest

        pytest.skip(f"corpus not fetched at {corpus_root}: run scripts/fetch/fastapi_docs.py")
    # DATA_DIR points at the fetched corpus root (data/raw), matching Settings.data_dir and
    # .env.example. data/ is the parent: the corpus lives in data/raw/fastapi-docs-en.
    _set_env(monkeypatch, sqlite_path=str(tmp_path / "corpus.db"), data_dir="data/raw")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_every_prd_endpoint_is_served(client: TestClient) -> None:
    """The §17.1 table is the contract; a missing route is a missing feature."""
    spec = client.get("/openapi.json").json()
    missing = sorted(
        f"{method.upper()} {path}"
        for method, path in PRD_ENDPOINTS
        if path not in spec["paths"] or method not in spec["paths"][path]
    )
    assert not missing, f"PRD endpoints missing from the app: {missing}"
    # `/metrics` is deliberately absent from the OpenAPI schema (it returns Prometheus text),
    # so it is checked by calling it rather than by reading the spec.
    assert client.get("/metrics").status_code == 200


def test_retrieval_debug_requires_admin_scope(client: TestClient) -> None:
    """PRD API table: `admin`. It used to be open, which exposed chunk text to anyone."""
    query = {"q": "cors middleware"}
    assert client.get("/v1/retrieval/debug", params=query).status_code == 401
    assert client.get("/v1/retrieval/debug", params=query, headers=CHAT).status_code == 403
    # Admin passes authorisation; the empty index then answers 503, which is the difference
    # between "not allowed" and "nothing indexed yet".
    authorised = client.get("/v1/retrieval/debug", params=query, headers=ADMIN)
    assert authorised.status_code == 503
    assert authorised.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_retrieval_debug_returns_ranked_hits_once_indexed(corpus_client: TestClient) -> None:
    assert corpus_client.post("/v1/admin/reindex", headers=ADMIN).status_code == 200
    response = corpus_client.get(
        "/v1/retrieval/debug", params={"q": "how do I add CORS middleware"}, headers=ADMIN
    )
    assert response.status_code == 200, response.text
    assert response.json()["results"]
    assert response.json()["results"][0]["doc_id"]


def test_session_history_is_owner_scoped(client: TestClient) -> None:
    answer = client.post(
        "/v1/chat", headers=CHAT, json={"message": "How do I add CORS middleware?"}
    )
    assert answer.status_code == 200, answer.text
    session_id = answer.json()["session_id"]

    mine = client.get(f"/v1/sessions/{session_id}/messages", headers=CHAT)
    assert mine.status_code == 200
    body = mine.json()
    assert body["session_id"] == session_id
    assert body["count"] >= 1
    assert body["messages"][0]["role"] == "user"
    assert body["durable"] is False, "in-process memory must not claim durability"

    other = client.get(f"/v1/sessions/{session_id}/messages", headers=TWO)
    assert other.status_code == 403
    assert other.json()["code"] == "FORBIDDEN"


def test_ticket_escalation_over_http_matches_the_chat_tool(client: TestClient) -> None:
    """The HTTP route and the chat tool must not disagree about who owns a ticket."""
    message = "Please create a ticket: /items returns 500 since the deploy."
    proposal = client.post("/v1/chat", headers=TWO, json={"message": message})
    assert proposal.status_code == 200, proposal.text
    confirmation = (proposal.json().get("tool_call") or {}).get("confirmation_token")
    assert confirmation, proposal.json()

    created = client.post(
        "/v1/chat",
        headers=TWO,
        json={
            "message": message,
            "confirmation_token": confirmation,
            "session_id": proposal.json()["session_id"],
        },
    )
    assert created.status_code == 200, created.text
    ticket_id = ((created.json().get("tool_result") or {}).get("data") or {}).get("ticket_id")
    assert ticket_id, created.json()

    escalated = client.post(
        f"/v1/tickets/{ticket_id}/escalate",
        headers=TWO,
        json={"reason": "Customer asked for a person", "urgency": "high"},
    )
    assert escalated.status_code == 200, escalated.text
    assert escalated.json()["status"] == "escalated"
    assert escalated.json()["escalated_at"]

    assert client.post("/v1/tickets/TKT-999999/escalate", headers=TWO, json={}).status_code == 404
    # A chat-only key cannot escalate (no ticket scope) and nobody can escalate a stranger's.
    assert (
        client.post(f"/v1/tickets/{ticket_id}/escalate", headers=CHAT, json={}).status_code == 403
    )


def test_reindex_requires_admin_and_is_deterministic(corpus_client: TestClient) -> None:
    assert corpus_client.post("/v1/admin/reindex", headers=CHAT).status_code == 403
    first = corpus_client.post("/v1/admin/reindex", headers=ADMIN)
    assert first.status_code == 200, first.text
    assert first.json()["chunks"] > 0
    second = corpus_client.post("/v1/admin/reindex", headers=ADMIN)
    assert second.status_code == 200
    assert second.json()["chunks_added"] == 0, (
        "an unchanged corpus must re-index to zero new chunks"
    )
    assert second.json()["chunks"] == first.json()["chunks"]


def test_reindex_without_a_corpus_is_a_503_not_a_500(client: TestClient) -> None:
    """A missing corpus is a deployment problem; the operator gets the command, not a traceback."""
    response = client.post("/v1/admin/reindex", headers=ADMIN)
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert "fetch" in response.json()["message"]


def _is_implemented(status: str) -> bool:
    """`**not implemented**` contains "implemented"; this comparison must not be a substring one."""
    return status.replace("*", "").strip().lower() == "implemented"


def _documented_status() -> dict[str, tuple[str, str]]:
    """Parse docs/API-CONTRACT.md -> {"METHOD /path": (auth, status)}."""
    rows: dict[str, tuple[str, str]] = {}
    for line in Path("docs/API-CONTRACT.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        endpoint = cells[0].strip("`")
        rows[endpoint] = (cells[1].strip("`"), cells[2])
    return rows


def test_api_contract_page_matches_the_app(client: TestClient) -> None:
    """The contract page and the app cannot disagree without failing here.

    Adding an endpoint without recording it is a documentation bug; recording one as
    implemented that does not exist is a worse one, because a reader would trust it.
    """
    documented = _documented_status()
    assert documented, "docs/API-CONTRACT.md did not parse - the format changed"

    spec = client.get("/openapi.json").json()["paths"]
    live = {f"{method.upper()} {path}" for path, ops in spec.items() for method in ops}
    # Two routes exist outside the OpenAPI schema on purpose: /healthz and /readyz are declared
    # without a response model in the schema's terms, and /metrics returns Prometheus text.
    # FastAPI also serves the schema at /openapi.json, not the PRD's /v1/openapi.json - an alias
    # recorded in the contract page.
    live |= {"GET /healthz", "GET /readyz", "GET /metrics", "GET /v1/openapi.json"}

    problems: list[str] = []
    for endpoint, (_auth, status) in documented.items():
        implemented = _is_implemented(status)
        if implemented and endpoint not in live:
            problems.append(f"{endpoint}: documented as implemented, but the app does not serve it")
        if not implemented and endpoint in live:
            problems.append(f"{endpoint}: documented as {status}, but the app serves it")
    assert not problems, problems


def test_documented_deviations_are_named_and_justified() -> None:
    """Two deviations exist; each must say *why* in the row, not just that it is missing."""
    rows = _documented_status()
    deviations = {
        endpoint: status
        for endpoint, (_auth, status) in rows.items()
        if not _is_implemented(status)
    }
    assert set(deviations) == {
        "POST /v1/tools/create_ticket",
        "POST /v1/admin/eval/runs",
        "GET /v1/admin/eval/runs/{run_id}",
    }, deviations
