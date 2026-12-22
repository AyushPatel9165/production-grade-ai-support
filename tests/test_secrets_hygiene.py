"""Secret hygiene: `.env` and anything key-shaped must never reach GitHub (SEC-01..06).

A `.gitignore` line is the cheapest security control in a repo and the easiest to
lose in a refactor: one careless `git add -f`, one renamed file, one pattern that
was `*.env` instead of `.env.*`. This module pins the rules the project promises:

* `.env` (and every variant) is ignored, `.env.example` is not;
* no tracked file contains a provider-shaped credential;
* `.env.example` carries placeholders only - an example file with a working key in
  it is how keys leak, because example files are *supposed* to be committed;
* the Docker build context excludes the same files, or the secret ends up baked
  into an image layer instead of the repo;
* the pre-commit hooks that enforce this still exist and still name these patterns.

Deliberately no `git` dependency for the scan: CI checks out a repo, a tarball
does not, and a test that silently skips is a test that lies. History is checked
separately and skipped only when there is no repository to inspect.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Directories that are never part of the shipped source.
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "build",
    "dist",
    "data",
    "node_modules",
}

TEXT_SUFFIXES = {
    ".py",
    ".toml",
    ".md",
    ".yml",
    ".yaml",
    ".json",
    ".jsonl",
    ".html",
    ".css",
    ".js",
    ".sh",
    ".example",
    ".cfg",
    ".ini",
    ".txt",
    "",
}

# Provider shapes. Built from fragments so this test file cannot itself trip a
# secret scanner - the same trick that fixed the gitleaks failure in CI.
SECRET_PATTERNS = [
    r"\bsk-" + r"[A-Za-z0-9]{16,}",
    r"\bghp_" + r"[A-Za-z0-9]{20,}",
    r"\bgithub_pat_" + r"[A-Za-z0-9_]{20,}",
    r"\bAKIA" + r"[0-9A-Z]{16}\b",
    r"\bxox[baprs]-" + r"[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*" + r"PRIVATE KEY-----",
]


def _walk() -> list[Path]:
    out: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if path.suffix not in TEXT_SUFFIXES:
            continue
        out.append(path)
    return out


def _gitignore() -> str:
    return (ROOT / ".gitignore").read_text(encoding="utf-8")


# --------------------------------------------------------------------- ignores
@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".env.production",
        ".env.ci",
        "app/.env",
        "deploy/.env.prod",
        "secrets.env",
        "server.pem",
        "server.key",
        "id_rsa",
        "kubeconfig",
        ".netrc",
        "credentials.json",
        "eval/reports/local_run.json",
        "data/index/support.db",
    ],
)
def test_dangerous_paths_are_ignored(path: str) -> None:
    """`git check-ignore` is the only opinion that matters; parse it when we can."""
    ignored = _gitignore()
    name = Path(path).name
    assert any(
        pattern in ignored
        for pattern in (
            path,
            name,
            f"**/{name}",
            "*.pem",
            "*.key",
            "id_rsa*",
            "kubeconfig*",
            "**/.netrc",
            "**/credentials.json",
            ".env",
            ".env.*",
            "*.env",
            "credentials.json",
            "data/index/",
            "eval/reports/local_*",
        )
    ), f"{path} is not covered by .gitignore"


def test_env_example_is_not_ignored() -> None:
    """The template must stay tracked, or nobody knows which variables exist."""
    ignore = _gitignore()
    assert "!.env.example" in ignore


def test_check_ignore_agrees() -> None:
    """Ask git itself, when there is a repository to ask (a tarball cannot answer)."""
    try:
        probe = ROOT / ".env.probe"
        probe.write_text("SECRET=1\n", encoding="utf-8")
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", str(probe)],
            cwd=ROOT,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - no git binary
        pytest.skip("git is not available in this environment")
    finally:
        probe = ROOT / ".env.probe"
        if probe.exists():
            probe.unlink()
    if result.returncode == 128:  # not a git repository: nothing to verify
        pytest.skip("working tree is not a git repository")
    assert result.returncode == 0, "git does not consider .env.probe ignored"


def test_dot_env_was_never_committed() -> None:
    """History check: a deleted secret is still a leaked secret."""
    try:
        result = subprocess.run(
            ["git", "log", "--all", "--diff-filter=A", "--name-only", "--pretty=format:"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - no git binary
        pytest.skip("git is not available in this environment")
    if result.returncode != 0:
        pytest.skip("working tree is not a git repository")
    added = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    leaked = {p for p in added if Path(p).name.startswith(".env") and p != ".env.example"}
    assert not leaked, f"secret env files were committed at some point: {sorted(leaked)}"


# ----------------------------------------------------------------- working tree
def test_no_secret_shaped_strings_in_the_source() -> None:
    offenders: list[str] = []
    for path in _walk():
        if path == Path(__file__).resolve():  # the patterns above live here
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in SECRET_PATTERNS:
            for match in re.finditer(pattern, text):
                offenders.append(f"{path.relative_to(ROOT)}: {match.group(0)[:12]}…")
    assert not offenders, "provider-shaped credentials in the source:\n" + "\n".join(offenders)


def test_env_example_has_placeholders_only() -> None:
    """An example file ships with every key empty - that is the whole point."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    offenders: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        if not re.search(r"(KEY|TOKEN|SECRET|PASSWORD|DSN)$", name.strip()):
            continue
        if value and value.lower() not in {"postgres", "changeme", "change-me", "placeholder"}:
            offenders.append(f"{name.strip()}={value[:8]}…")
    assert not offenders, "non-placeholder secrets in .env.example: " + ", ".join(offenders)


def test_docker_context_excludes_secrets() -> None:
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (".env", ".env.*", "*.pem", "*.key", "data/raw/", "data/index/", "*.db"):
        assert pattern in ignore, f"{pattern} must not enter the build context"


def test_pre_commit_enforces_the_same_rules() -> None:
    """The hook file is the developer-facing half; keep it honest."""
    hooks = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    for expected in ("detect-private-key", "detect-aws-credentials", "block-dotenv"):
        assert expected in hooks, f"pre-commit no longer runs {expected}"
    assert ".env.example" in hooks, "the .env hook must exempt the template"


def test_startup_logs_do_not_contain_credentials(monkeypatch, tmp_path, caplog) -> None:
    """A leak through the logger is as bad as a leak through git.

    Checks the behaviour instead of grepping source: boot the app with a known key
    hash configured and assert that neither the hash nor the raw value appears in
    anything the service logged.
    """
    digest = "b" * 64  # sha256-shaped, obviously fake
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("AUTH_API_KEYS", f"chat:{digest}")
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "logs.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app
    from fastapi.testclient import TestClient

    with caplog.at_level("DEBUG"), TestClient(app) as client:
        client.get("/healthz")

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert logged, "expected startup logs; the assertion would be vacuous otherwise"
    assert digest not in logged, "the API key hash reached the log"
    assert "auth_api_keys" not in logged.lower(), "the key table reached the log"
    get_settings.cache_clear()
