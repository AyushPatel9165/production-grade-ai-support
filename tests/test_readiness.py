"""Readiness has to fail when a dependency fails (AC-20).

`/healthz` answers "is the process alive". `/readyz` must answer "can this replica serve a
citation right now", which means it has to actually talk to the store. The test that matters
is the failure one: make the store raise, and the endpoint must 503 rather than claim ready.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "ready.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat,admin:{hash_key('k')}")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_healthz_is_liveness_only(client: TestClient) -> None:
    assert client.get("/healthz").json()["status"] == "ok"


def test_readyz_reports_not_ready_when_the_index_is_empty(client: TestClient) -> None:
    body = client.get("/readyz").json()
    assert body["status"] == "not_ready"
    assert "ingest" in (body["detail"] or "")


def test_readyz_fails_when_the_store_is_unreachable(client: TestClient) -> None:
    """The Postgres-stopped scenario, simulated at the seam the endpoint uses."""
    store = client.app.state.stack["store"] if hasattr(client.app.state, "stack") else None
    if store is None:  # pragma: no cover - state layout differs between versions
        from app.api.main import _stack

        store = _stack(client.app)["store"]

    def boom() -> dict[str, int]:
        raise RuntimeError("connection refused")

    original = store.counts
    store.counts = boom
    try:
        response = client.get("/readyz")
    finally:
        store.counts = original
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_metrics_show_the_readiness_failure(client: TestClient) -> None:
    from app.api.main import _stack
    from app.core.observability import METRICS

    METRICS.reset()
    store = _stack(client.app)["store"]
    original = store.counts
    store.counts = lambda: (_ for _ in ()).throw(RuntimeError("down"))
    try:
        client.get("/readyz")
    finally:
        store.counts = original
    assert "readiness_failures_total 1" in METRICS.render()


def test_startup_warns_about_a_margin_without_a_reranker(tmp_path, monkeypatch, caplog) -> None:
    """GATE_MARGIN_MIN is a cross-encoder-scale threshold; on retriever scores it silences the bot.

    Measured on the real pipeline: with the reranker off, a good CORS question produced a margin
    of 0.001 against a 0.25 threshold and the service abstained - on everything, while /healthz
    and /readyz both looked perfect. The warning turns that into a line an operator can find.
    """
    import logging

    from app.api.security import hash_key

    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "warn.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("GATE_MARGIN_MIN", "0.25")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat,admin:{hash_key('k')}")

    from app.config import get_settings
    from app.core.observability import METRICS

    get_settings.cache_clear()
    METRICS.reset()
    from app.api.main import app as fresh_app

    with caplog.at_level(logging.WARNING, logger="app.api.main"):
        with TestClient(fresh_app):
            pass
    get_settings.cache_clear()

    assert "GATE_MARGIN_MIN" in caplog.text
    assert "GATE_USE_CROSS_ENCODER=false" in caplog.text
    assert "config_warnings_total 1" in METRICS.render()


def test_no_warning_when_the_reranker_is_on(tmp_path, monkeypatch, caplog) -> None:
    import logging

    from app.api.security import hash_key

    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "quiet.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "true")
    monkeypatch.setenv("GATE_MARGIN_MIN", "0.25")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat,admin:{hash_key('k')}")

    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app as fresh_app

    with caplog.at_level(logging.WARNING, logger="app.api.main"):
        with TestClient(fresh_app):
            pass
    get_settings.cache_clear()
    assert "GATE_MARGIN_MIN" not in caplog.text
