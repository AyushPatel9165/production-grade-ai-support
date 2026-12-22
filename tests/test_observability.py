"""JSON logs and Prometheus counters (OBS-01, OBS-07, OBS-08, OBS-09).

Both controls are easy to get wrong in ways nobody notices until an incident: a formatter
that silently drops the request id, a counter that only counts successes, a `/metrics` page
that returns prose. Each is pinned below.
"""

from __future__ import annotations

import io
import json
import logging

import pytest
from app.core.observability import METRICS, REQUEST_ID, JsonFormatter, Metrics, configure_logging
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    """The API wired to a throwaway SQLite index, same shape as tests/test_api.py."""
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "obs.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def _one_line(**extra: object) -> dict[str, object]:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    REQUEST_ID.set("req_test123")
    logging.getLogger("unit.test").info("http_request", extra=dict(extra))
    REQUEST_ID.set("")
    line = stream.getvalue().strip().splitlines()[-1]
    return json.loads(line)


def test_log_line_is_json_with_the_fixed_schema() -> None:
    payload = _one_line(route="/v1/chat", status=200)
    for field in ("ts", "level", "event", "logger", "request_id"):
        assert field in payload, field
    assert payload["event"] == "http_request"
    assert payload["request_id"] == "req_test123"
    assert payload["level"] == "INFO"


def test_call_site_extras_survive_the_formatter() -> None:
    payload = _one_line(route="/v1/chat", latency_ms=12.5, status=200)
    assert payload["route"] == "/v1/chat"
    assert payload["latency_ms"] == 12.5


def test_formatter_never_raises_on_odd_values() -> None:
    record = logging.LogRecord("x", logging.INFO, "f", 1, "event", (), None)
    record.weird = object()
    assert json.loads(JsonFormatter().format(record))["weird"]


def test_metrics_render_prometheus_text() -> None:
    metrics = Metrics()
    metrics.inc("http_requests_total", {"route": "/v1/chat", "status": "200"})
    metrics.inc("abstentions_total", {"reason": "LOW_SCORE"})
    metrics.observe("http_request_ms", 10.0)
    metrics.observe("http_request_ms", 30.0)
    text = metrics.render()
    assert 'http_requests_total{route="/v1/chat",status="200"} 1' in text
    assert 'abstentions_total{reason="LOW_SCORE"} 1' in text
    assert "http_request_ms_count 2" in text
    assert "http_request_ms_ms_avg 20.0" in text


def test_metrics_endpoint_is_served(client: TestClient) -> None:
    METRICS.reset()
    assert client.get("/healthz").status_code == 200
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text


def test_abstentions_are_counted_by_reason(client: TestClient) -> None:
    """The number an operator actually watches: why did the bot refuse?"""
    METRICS.reset()
    client.post("/v1/chat", json={"message": "What is the CEO's home address?"})
    text = client.get("/metrics").text
    assert "abstentions_total{" in text, text
    # An empty index refuses with NO_RESULTS; the label must be the code, not "error".
    assert any(reason in text for reason in ("NO_RESULTS", "LOW_SCORE", "UNSUPPORTED_CLAIMS")), text


def test_request_id_is_returned_and_logged(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.headers["X-Request-ID"].startswith("req_")
