"""Deploy assets are code: they get tested too (DEL-01..05).

This machine has no Docker daemon, so the image and the compose stack cannot be
executed here. What *can* be enforced is the shape that makes them safe: non-root,
a healthcheck, no secrets baked in, a healthcheck-gated dependency order, and an
ingester that reuses the same image. CI additionally builds and boots the image.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_dockerfile_runs_as_non_root(dockerfile: str) -> None:
    assert re.search(r"^USER appuser$", dockerfile, re.MULTILINE), "container must not run as root"
    assert "useradd" in dockerfile


def test_dockerfile_is_multi_stage_and_installs_non_editable(dockerfile: str) -> None:
    assert dockerfile.count("FROM ") >= 2, "expected a builder and a runtime stage"
    assert '-e ".' not in dockerfile, "an editable install belongs in dev, not in an image"
    assert "COPY --from=builder" in dockerfile


def test_dockerfile_has_a_healthcheck(dockerfile: str) -> None:
    assert "HEALTHCHECK" in dockerfile
    assert "/healthz" in dockerfile, "liveness must not depend on the index being built"


def test_image_can_be_built_without_the_model_extras(dockerfile: str) -> None:
    """CI builds WITH_EXTRAS=0: the smoke build must not download 90 MB of models."""
    assert "ARG WITH_EXTRAS" in dockerfile
    assert '"$WITH_EXTRAS" = "1"' in dockerfile


def test_dockerignore_excludes_secrets_and_state() -> None:
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (".env", "data/index", "data/raw", "__pycache__", ".git/"):
        assert pattern in ignore, f"{pattern} must not enter the build context"


def test_compose_defines_the_expected_services(compose: dict) -> None:
    services = compose["services"]
    assert {"app", "db", "ingest"} <= set(services)
    assert "pgvector" in services["db"]["image"]


def test_app_waits_for_healthy_dependencies(compose: dict) -> None:
    depends = compose["services"]["app"]["depends_on"]
    assert depends["db"]["condition"] == "service_healthy"
    assert depends["redis"]["condition"] == "service_healthy"


def test_app_healthcheck_uses_readiness(compose: dict) -> None:
    test_cmd = " ".join(compose["services"]["app"]["healthcheck"]["test"])
    assert "/readyz" in test_cmd, "a container with an empty index is not ready to serve"
    # /readyz returns HTTP 200 with status="not_ready" when the index is empty, so a
    # bare `curl -f` would report an un-ingested container as healthy.
    assert 'status":"ready' in test_cmd, "healthcheck must grep the readiness body"


def test_ingester_reuses_the_api_image(compose: dict) -> None:
    services = compose["services"]
    assert services["ingest"]["image"] == services["app"]["image"]
    assert services["ingest"]["profiles"] == ["init"], "ingest must not start on every `up`"
    assert services["ingest"]["restart"] == "no", "a one-shot job must not restart-loop"


def test_single_worker_by_default(compose: dict) -> None:
    """Sessions, confirmations and rate limits are in-process: workers would break them."""
    concurrency = compose["services"]["app"]["environment"]["WEB_CONCURRENCY"]
    assert ":-1}" in concurrency, f"default WEB_CONCURRENCY must be 1, got {concurrency}"


def test_compose_has_no_baked_credentials(compose: dict) -> None:
    raw = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert re.search(r"sk-[A-Za-z0-9]{16,}", raw) is None
    assert re.search(r"ghp_[A-Za-z0-9]{20,}", raw) is None
    # Passwords must be overridable from the environment, never hard-coded.
    assert "${POSTGRES_PASSWORD" in raw


def test_entrypoint_dispatches_the_expected_commands() -> None:
    script = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    for command in ("serve)", "ingest)", "fetch)", "shell)"):
        assert command in script
    assert "--proxy-headers" in script, "the API runs behind a reverse proxy in production"
    assert "exec " in script, "PID 1 must be the server, not the shell"


def test_deploy_runbook_exists_and_names_the_limits() -> None:
    runbook = (ROOT / "docs" / "DEPLOY.md").read_text(encoding="utf-8")
    for topic in ("AUTH_API_KEYS", "WEB_CONCURRENCY", "/readyz", "proxy_buffering off"):
        assert topic in runbook, f"runbook must cover {topic}"
    assert "not used yet" in runbook, "redis is provisioned but unused; say so"


def test_pg_dsn_accepts_sqlalchemy_style_urls() -> None:
    """`DATABASE_URL` is conventionally SQLAlchemy-shaped; psycopg wants libpq."""
    from app.store.pg_store import _normalise_dsn

    assert _normalise_dsn("postgresql+psycopg://u:p@db:5432/x") == "postgresql://u:p@db:5432/x"
    assert _normalise_dsn("postgresql://u:p@db/x") == "postgresql://u:p@db/x"
    assert _normalise_dsn("postgresql+asyncpg://u:p@db/x") == "postgresql://u:p@db/x"


def test_dockerfile_extra_exists_in_pyproject(dockerfile: str) -> None:
    """A `pip install .[x]` for an extra that is not declared silently installs nothing.

    That bug shipped once: the image installed `.[fastembed]` while pyproject declared no
    `fastembed` extra, so `WITH_EXTRAS=1` produced an image that could not embed anything
    and only failed at the first query. Keep the two files honest.
    """
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["optional-dependencies"])
    used = set(re.findall(r"\.\[([a-z0-9_,-]+)\]", dockerfile))
    assert used, "the Dockerfile no longer installs any extra - did the install step change?"
    for group in used:
        # `.[fastembed,docs]` is a single regex match for several extras: check each name.
        for extra in group.split(","):
            assert extra in declared, (
                f"Dockerfile installs .[{extra}] but pyproject does not declare it"
            )


def test_compose_embedding_backend_is_a_valid_setting(compose: dict) -> None:
    """`EMBEDDING_BACKEND=local` looked plausible and is rejected by the settings Literal."""
    from app.config import Settings

    raw = compose["services"]["app"]["environment"]["EMBEDDING_BACKEND"]
    default = re.search(r":-([a-z_]+)\}", raw).group(1)
    allowed = Settings.model_fields["embedding_backend"].annotation.__args__
    assert default in allowed, f"compose default {default!r} is not one of {allowed}"


def test_ops_endpoints_are_consistent_with_the_runbook() -> None:
    """/readyz reports not_ready with HTTP 200; the runbook must not promise a 503."""
    main = (ROOT / "app" / "api" / "main.py").read_text(encoding="utf-8")
    runbook = (ROOT / "docs" / "DEPLOY.md").read_text(encoding="utf-8")
    assert 'status="ready" if ready else "not_ready"' in main
    assert "200 not_ready" in runbook
