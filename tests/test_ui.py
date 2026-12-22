"""The UI is part of the product surface, so it is tested like one (UI-01..07).

Three claims are worth pinning:

1. the pages are **self-contained** - no CDN, no external font, no image host. A
   preview sandbox with no network must still render them, and a self-hosted
   support tool must not leak requests to third parties.
2. the pages only call endpoints that **exist**. The console fetches
   `/v1/chat/stream`; if that route is ever renamed the page would silently show
   "request failed" forever, which no other test would catch.
3. the brand is the project name. It was renamed once (DocPilot -> Production-Grade
   AI Support) and a half-rename is exactly the kind of thing reviewers notice.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "api" / "static"
PAGES = {"index.html": "/", "chat.html": "/chat", "explorer.html": "/explorer"}
ASSETS = ["base.css", "app.js"]


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    """Same hermetic setup as the API tests: hash embedder, no model download.

    Building the app with the default `fastembed` embedder is what made CI red:
    the runtime extra is not installed in the test job, so startup raised
    ModuleNotFoundError for anyone who ran the real app instead of a stub.
    """
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "ui.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


# --------------------------------------------------------------------- serving
@pytest.mark.parametrize(("filename", "route"), sorted(PAGES.items()))
def test_pages_are_served_as_html(client: TestClient, filename: str, route: str) -> None:
    res = client.get(route)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert (STATIC / filename).read_text(encoding="utf-8")[:200] in res.text


@pytest.mark.parametrize("asset", ASSETS)
def test_assets_are_served(client: TestClient, asset: str) -> None:
    res = client.get(f"/assets/{asset}")
    assert res.status_code == 200
    assert len(res.text) > 500


def test_api_index_moved_off_the_root(client: TestClient) -> None:
    """`/` is the human page now; the machine-readable map lives at /v1."""
    body = client.get("/v1").json()
    assert body["service"].startswith("Production-Grade AI Support")
    assert body["endpoints"]["ui_chat"] == "/chat"


# ------------------------------------------------------------- self-contained
def test_no_external_resources_in_the_ui() -> None:
    for path in (
        list(STATIC.glob("*.html")) + list(STATIC.glob("*.css")) + list(STATIC.glob("*.js"))
    ):
        text = path.read_text(encoding="utf-8")
        offenders = [
            url
            for url in re.findall(r"https?://[^\s\"'<>)]+", text)
            if "localhost" not in url and "127.0.0.1" not in url and "github.com" not in url
        ]
        assert not offenders, f"{path.name} loads remote resources: {offenders[:3]}"


def test_pages_use_relative_asset_paths() -> None:
    for filename in PAGES:
        html = (STATIC / filename).read_text(encoding="utf-8")
        assert 'href="/assets/base.css"' in html
        assert 'src="/assets/app.js"' in html


# ------------------------------------------------------------------- no drift
def test_ui_endpoints_exist_in_the_app(client: TestClient) -> None:
    """Every API path the frontend calls must be a real route."""
    known = {getattr(r, "path", None) for r in client.app.routes}
    known |= {getattr(getattr(r, "app", None), "path", None) for r in client.app.routes}

    called: set[str] = set()
    for js in list(STATIC.glob("*.js")) + list(STATIC.glob("*.html")):
        text = js.read_text(encoding="utf-8")
        for match in re.findall(r'["\'](/v1[^"\'?]*|/healthz|/readyz)["\'?]', text):
            called.add(match.rstrip("/"))
        for match in re.findall(r'"(/v1/[a-z/{}]+)"', text):
            called.add(match.rstrip("/"))

    assert called, "no API paths detected in the frontend - did the pages change shape?"
    missing = sorted(p for p in called if p not in known and p.split("/")[1] not in {"assets"})
    assert not missing, f"the UI calls routes that do not exist: {missing}"


def test_streaming_contract_is_what_the_console_expects() -> None:
    """The console parses `event:` frames; the server must keep emitting them."""
    main = (ROOT / "app" / "api" / "main.py").read_text(encoding="utf-8")
    assert 'f"event: {name}\\ndata: ' in main
    chat_js = (STATIC / "chat.html").read_text(encoding="utf-8")
    for event in ("meta", "citations", "delta", "done", "abstain", "error"):
        assert f'ev.event === "{event}"' in chat_js, f"console ignores the {event} event"


def test_console_renders_the_confirmation_card() -> None:
    chat_js = (STATIC / "chat.html").read_text(encoding="utf-8")
    assert "confirmation_token" in chat_js
    assert "Confirm & run" in chat_js
    # The console must never auto-execute a pending tool call.
    assert "autoRun" not in chat_js


# ---------------------------------------------------------------------- brand
def test_brand_is_the_project_name() -> None:
    for path in [STATIC / "index.html", STATIC / "chat.html", STATIC / "explorer.html"]:
        assert "Production-Grade AI Support" in path.read_text(encoding="utf-8")


def test_no_stale_codename_in_the_ui() -> None:
    for path in STATIC.glob("*.*"):
        assert "DocPilot" not in path.read_text(encoding="utf-8"), (
            f"{path.name} still says DocPilot"
        )


def test_static_files_ship_as_package_data() -> None:
    """A `pip install` (no Docker) must serve the UI, so the pages are package data."""
    import tomllib

    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = cfg["tool"]["setuptools"]["package-data"]
    assert "app.api" in data, "static/ would be missing from the wheel"
    assert any("static/*.html" in pattern for pattern in data["app.api"])
