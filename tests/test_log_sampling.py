"""Log sampling policy (OBS-10).

The rule is asymmetric on purpose: successful traffic can be thinned, failures cannot. A
sampling policy that also drops errors is how a rare 500 stays invisible for a week while the
dashboard shows healthy averages.

These tests pin three properties: the sampler itself, the middleware honouring it, and the
abstention log never being sampled.
"""

from __future__ import annotations

import logging

import pytest
from app.api.security import hash_key
from app.core.observability import Sampler


def test_default_sampler_keeps_everything() -> None:
    sampler = Sampler()
    assert all(sampler.should_log(200) for _ in range(50))


def test_zero_rate_drops_successes_only() -> None:
    sampler = Sampler(rate=0.0)
    assert sampler.should_log(200) is False
    for status in (400, 401, 404, 422, 429, 500, 503):
        assert sampler.should_log(status) is True, status


def test_partial_rate_is_roughly_the_configured_fraction() -> None:
    sampler = Sampler(rate=0.25, seed=7)
    kept = sum(1 for _ in range(4000) if sampler.should_log(200))
    assert 800 <= kept <= 1200, kept  # 25% +/- 5pp on 4000 draws


def test_rate_is_clamped() -> None:
    assert Sampler(rate=5.0).rate == 1.0
    assert Sampler(rate=-1.0).rate == 0.0
    assert Sampler(rate=5.0).should_log(200) is True
    assert Sampler(rate=-1.0).should_log(200) is False


def test_describe_reports_the_policy() -> None:
    described = Sampler(rate=0.5).describe()
    assert described["rate"] == 0.5
    assert 500 in described["always"]


@pytest.fixture()
def client_factory(tmp_path, monkeypatch):
    """Build a client with a given sampling rate; settings are cached per process."""

    def build(rate: str):
        monkeypatch.setenv("STORE_BACKEND", "sqlite")
        monkeypatch.setenv("SQLITE_PATH", str(tmp_path / f"sample-{rate}.db"))
        monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
        monkeypatch.setenv("LOG_SAMPLE_RATE", rate)
        monkeypatch.setenv(
            "AUTH_API_KEYS", f"chat:{hash_key('chat-key')};admin:{hash_key('admin-key')}"
        )
        from app.config import get_settings

        get_settings.cache_clear()
        from app.api.main import app
        from fastapi.testclient import TestClient

        return TestClient(app), get_settings

    return build


def test_middleware_drops_success_logs_when_rate_is_zero(
    client_factory, caplog: pytest.LogCaptureFixture
) -> None:
    client, get_settings = client_factory("0.0")
    caplog.set_level(logging.INFO)
    with client:
        caplog.clear()
        assert client.get("/healthz").status_code == 200
        assert "http_request" not in caplog.text
    get_settings.cache_clear()


def test_middleware_still_logs_errors_when_rate_is_zero(
    client_factory, caplog: pytest.LogCaptureFixture
) -> None:
    client, get_settings = client_factory("0.0")
    caplog.set_level(logging.INFO)
    with client:
        caplog.clear()
        # retrieval debug is admin-scoped (PRD API table), so this needs the admin key;
        # q="x" is below min_length and produces the 400 the logging path must still record.
        response = client.get(
            "/v1/retrieval/debug", params={"q": "x"}, headers={"X-API-Key": "admin-key"}
        )
        assert response.status_code == 400
        assert "http_request" in caplog.text
    get_settings.cache_clear()


def test_middleware_keeps_success_logs_at_rate_one(
    client_factory, caplog: pytest.LogCaptureFixture
) -> None:
    client, get_settings = client_factory("1.0")
    caplog.set_level(logging.INFO)
    with client:
        caplog.clear()
        client.get("/healthz")
        assert "http_request" in caplog.text
    get_settings.cache_clear()


def test_abstention_is_always_logged(client_factory, caplog: pytest.LogCaptureFixture) -> None:
    """The product's most important signal survives any sampling rate."""
    client, get_settings = client_factory("0.0")
    caplog.set_level(logging.INFO)
    with client:
        caplog.clear()
        response = client.post(
            "/v1/chat",
            json={"message": "how do I rotate an api key"},
            headers={"X-API-Key": "chat-key"},
        )
        # No AUTH_API_KEYS in this env, so the request is allowed and the empty index abstains.
        assert response.status_code == 200, response.text
        assert "abstention" in caplog.text
    get_settings.cache_clear()
