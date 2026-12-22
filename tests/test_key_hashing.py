"""API-key hashing (SEC-12).

A SHA-256 digest of a short API key is not a password hash: it is a checksum with a lock
icon. If the key table leaks, an offline attacker tries millions of guesses per second. The
tests here pin the properties that make the replacement worth having - memory-hard, salted,
constant-time, and able to verify the old format during a rotation.
"""

from __future__ import annotations

import pytest
from app.api.security import Authenticator, hash_key, legacy_hash_key, needs_rehash, verify_key
from fastapi.testclient import TestClient


def test_digest_is_memory_hard_and_labelled() -> None:
    digest = hash_key("test-key")
    assert digest.startswith("scrypt$")
    parts = digest.split("$")
    assert len(parts) == 6
    assert int(parts[1]) >= 2**14  # n; anything smaller is a speed-run at guessing


def test_same_key_hashes_differently_each_time() -> None:
    """Per-key salt: two identical secrets must not produce identical rows."""
    assert hash_key("same-key") != hash_key("same-key")
    assert verify_key("same-key", hash_key("same-key"))


def test_wrong_key_does_not_verify() -> None:
    stored = hash_key("right-key")
    assert verify_key("right-key", stored) is True
    assert verify_key("wrong-key", stored) is False


def test_legacy_sha256_still_verifies() -> None:
    """Rotation without downtime: an old entry keeps working until it is replaced."""
    stored = legacy_hash_key("old-key")
    assert verify_key("old-key", stored) is True
    assert verify_key("other", stored) is False
    assert needs_rehash(stored) is True
    assert needs_rehash(hash_key("new-key")) is False


def test_malformed_digest_is_rejected_not_crashing() -> None:
    assert verify_key("anything", "scrypt$not$a$real$digest") is False
    assert verify_key("anything", "scrypt$16384$8$1$zz$zz") is False


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "keys.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat:{hash_key('good-key')}")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_end_to_end_auth_with_scrypt_digests(client: TestClient) -> None:
    ok = client.post("/v1/chat", json={"message": "hello"}, headers={"X-API-Key": "good-key"})
    assert ok.status_code == 200
    bad = client.post("/v1/chat", json={"message": "hello"}, headers={"X-API-Key": "bad-key"})
    assert bad.status_code == 401


def test_legacy_table_still_authenticates(tmp_path, monkeypatch) -> None:
    """A deployment that never re-hashed its table must not lock itself out on upgrade."""
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "legacy.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat:{legacy_hash_key('legacy-key')}")
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as legacy_client:
        response = legacy_client.post(
            "/v1/chat", json={"message": "hello"}, headers={"X-API-Key": "legacy-key"}
        )
        assert response.status_code == 200
    get_settings.cache_clear()


def test_authenticator_exposes_only_a_short_principal_id() -> None:
    auth = Authenticator(f"chat:{hash_key('some-key')}", "dev")
    principal = auth.authenticate("some-key")
    assert len(principal.key_id) == 8
    assert "scrypt" not in principal.key_id
