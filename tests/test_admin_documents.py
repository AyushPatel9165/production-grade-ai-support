"""Administering the knowledge base (KB-08).

The index is the thing answers are made of, so an operator needs to see it, add to it and
retire from it without shelling into a container. Two properties matter more than the
endpoints existing: nothing here is reachable with a customer key, and a path that escapes
the corpus directory is refused.
"""

from __future__ import annotations

import pytest
from app.api.security import hash_key
from fastapi.testclient import TestClient

PAGE = "# Rotating keys\n\nCreate the new key before revoking the old one. " * 6


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "admin.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv(
        "AUTH_API_KEYS", f"chat:{hash_key('chat-key')};admin:{hash_key('admin-key')}"
    )
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


ADMIN = {"X-API-Key": "admin-key"}


def test_upload_indexes_the_page(client: TestClient) -> None:
    response = client.post(
        "/v1/admin/documents",
        json={"path": "ops/key-rotation.md", "content": PAGE},
        headers=ADMIN,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] == "ops/key-rotation.md"
    assert body["added"] >= 1
    assert body["doc_id"] == "pdf-set/ops/key-rotation.md" or body["doc_id"].endswith(
        "ops/key-rotation.md"
    )

    listing = client.get("/v1/admin/documents", headers=ADMIN).json()
    paths = [doc["source_path"] for doc in listing["documents"]]
    assert "ops/key-rotation.md" in paths


def test_upload_rejects_traversal(client: TestClient) -> None:
    response = client.post(
        "/v1/admin/documents",
        json={"path": "../escape.md", "content": PAGE},
        headers=ADMIN,
    )
    # the pydantic pattern forbids '..' before we ever touch the filesystem
    assert response.status_code == 400


def test_upload_requires_admin_scope(client: TestClient) -> None:
    response = client.post(
        "/v1/admin/documents",
        json={"path": "ops/x.md", "content": PAGE},
        headers={"X-API-Key": "chat-key"},
    )
    assert response.status_code == 403


def test_retire_and_restore_round_trip(client: TestClient) -> None:
    created = client.post(
        "/v1/admin/documents", json={"path": "ops/a.md", "content": PAGE}, headers=ADMIN
    ).json()
    doc_id = created["doc_id"]

    retired = client.post(f"/v1/admin/documents/{doc_id}/retire", headers=ADMIN).json()
    assert retired["chunks_retired"] >= 1
    current = client.get("/v1/admin/documents", headers=ADMIN).json()["documents"]
    assert doc_id not in [doc["doc_id"] for doc in current]
    with_retired = client.get(
        "/v1/admin/documents", params={"include_retired": True}, headers=ADMIN
    ).json()["documents"]
    assert doc_id in [doc["doc_id"] for doc in with_retired]

    restored = client.post(f"/v1/admin/documents/{doc_id}/restore", headers=ADMIN).json()
    assert restored["chunks_restored"] >= 1
    current = client.get("/v1/admin/documents", headers=ADMIN).json()["documents"]
    assert doc_id in [doc["doc_id"] for doc in current]
