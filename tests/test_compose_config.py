"""The compose file must be able to boot on a clean machine (AC-16, in the part CI can check).

`docker compose up` on a fresh clone used to build an image that could not start: the app
validates `AUTH_API_KEYS` at startup when `APP_ENV=prod`, and the compose file never passed it
into the container. That is a crash loop behind a green `docker build`, and no unit test could
see it because every test constructs the app directly.

So the config is checked as data here, and the real boot is checked by the `compose-smoke` CI
job. Both are needed: this one runs on every pull request, that one needs a Docker daemon.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

COMPOSE = Path("docker-compose.yml")


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_app_env_passes_the_api_key_into_containers() -> None:
    env = _compose()["x-app-env"]
    assert "AUTH_API_KEYS" in env, "containers would start with no key and die in prod mode"
    # required, not optional: compose must refuse to start rather than boot a broken app
    assert ":?" in env["AUTH_API_KEYS"]


def test_every_service_that_starts_the_app_gets_the_key() -> None:
    compose = _compose()
    for name in ("app", "ingest"):
        env = compose["services"][name].get("environment", {})
        merged = {**compose["x-app-env"], **env}
        assert "AUTH_API_KEYS" in merged, f"service {name} does not receive AUTH_API_KEYS"


def test_prod_without_a_key_refuses_to_start() -> None:
    """The validator the container used to hit, tested where it can be seen."""
    from app.api.security import Authenticator

    with pytest.raises(ValueError, match="AUTH_API_KEYS"):
        Authenticator("", "prod")


def test_compose_documents_the_documented_smoke_path() -> None:
    """AC-16 is about documented steps: the compose file and Makefile must agree on them."""
    makefile = Path("Makefile").read_text(encoding="utf-8")
    assert "docker-up:" in makefile
    # Dependencies first, then exactly one ingest, then the API. The old order brought up
    # the `init` profile (which *starts* the ingest service) and then ran a second
    # ingester: two writers, one database, and a `chunks_doc_id_content_hash_key`
    # violation in the AC-16 smoke.
    assert re.search(r"docker compose up -d --build db redis", makefile)
    recipe = makefile.split("docker-up:")[1].split("docker-ingest:")[0]
    commands = [line for line in recipe.splitlines() if line.startswith("\t")]
    ingest_calls = [line for line in commands if "run --rm ingest" in line]
    assert len(ingest_calls) == 1, "the corpus is ingested exactly once"
    assert not any("--profile init up" in line for line in commands), (
        "bringing up the init profile starts a second ingester"
    )
    assert re.search(r"docker compose up -d app", makefile)
    env_example = Path(".env.example").read_text(encoding="utf-8")
    assert "AUTH_API_KEYS=" in env_example


def test_the_corpus_is_bind_mounted_not_hidden_in_an_empty_volume() -> None:
    """A named volume starts empty: the ingester saw no documents and the stack never got ready."""
    compose = _compose()
    for service in ("app", "ingest"):
        mounts = compose["services"][service]["volumes"]
        assert any("./data/raw" in mount for mount in mounts), f"{service} does not see data/raw"
    assert "rawsrc" not in (compose.get("volumes") or {})

    mounts = compose["services"]["app"]["volumes"]
    raw = next(mount for mount in mounts if "./data/raw" in mount)
    assert raw.endswith(":ro"), "the API has no reason to write the corpus"


def test_make_docker_up_fetches_the_corpus_first() -> None:
    """AC-16 is about documented steps - make has to enforce their order, not a reader."""
    makefile = Path("Makefile").read_text(encoding="utf-8")
    block = makefile.split("docker-up:")[1].split("\n\n")[0]
    assert "data/raw/fastapi-docs-en" in block
    assert "fetch" in block
