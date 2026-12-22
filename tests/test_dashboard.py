"""Operator dashboard (OBS-06).

The dashboard is a view over `/v1/ops/summary`. Two things are worth testing and neither is
"the page renders": the summary must agree with `/metrics` (one source of numbers), and it
must be admin-only - index size, abstention reasons and feedback counts are operational data.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "ops.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS",
        f"chat:{hash_key('chat-key')};ticket:{hash_key('ticket-key')};"
        # an operator holds several scopes at once; the admin key gets all three
        f"chat,ticket,admin:{hash_key('admin-key')}",
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


ADMIN = {"X-API-Key": "admin-key"}


def test_summary_requires_admin_scope(client: TestClient) -> None:
    response = client.get("/v1/ops/summary", headers={"X-API-Key": "chat-key"})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_summary_requires_a_key_at_all(client: TestClient) -> None:
    assert client.get("/v1/ops/summary").status_code == 401


def test_summary_reports_the_runtime_shape(client: TestClient) -> None:
    body = client.get("/v1/ops/summary", headers=ADMIN).json()
    assert body["version"]
    assert body["store_backend"] == "sqlite"
    assert body["index"]["chunks"] == 0
    assert body["readiness"]["status"] == "not_ready"
    assert body["feedback"] == {"total": 0, "up": 0, "down": 0, "neutral": 0}
    assert body["sampling"]["rate"] == 1.0
    assert body["pricing"]["status"] == "unpriced"


def test_summary_agrees_with_the_metrics_endpoint(client: TestClient) -> None:
    """Two screens showing different numbers for the same request is the bug to prevent."""
    client.post("/v1/chat", json={"message": "how do I rotate an api key"}, headers=ADMIN)
    # /metrics first: fetching the summary adds its own counters to /metrics, which would
    # make the two documents disagree for a reason that has nothing to do with the code.
    text = client.get("/metrics").text
    summary = client.get("/v1/ops/summary", headers=ADMIN).json()

    compared = 0
    for line in text.strip().splitlines():
        if line.startswith("#"):
            continue
        name, _, value = line.rpartition(" ")
        if "/v1/ops/summary" in name or "/metrics" in name:
            continue  # the dashboard's own traffic
        if name.endswith(("_count", "_ms_sum", "_ms_avg")) and name.startswith("http_request_ms"):
            # process-wide latency accumulators advance between the two reads by design
            continue
        assert name in summary["metrics"], name
        assert float(value) == summary["metrics"][name], (name, value)
        compared += 1
    assert compared >= 1


def test_summary_counts_feedback(client: TestClient) -> None:
    client.post(
        "/v1/feedback",
        json={"request_id": "req_x", "rating": -1, "reason_code": "wrong_source"},
        headers=ADMIN,
    )
    body = client.get("/v1/ops/summary", headers=ADMIN).json()
    assert body["feedback"]["down"] == 1
    assert body["feedback"]["total"] == 1


def test_dashboard_page_is_served(client: TestClient) -> None:
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "/v1/ops/summary" in response.text
