"""Phase 0 smoke tests: the package imports and the project invariants hold.

These are deliberately dependency-free so CI is green from the first commit.
Real behavioural tests arrive with the modules they cover (PRD section 21.1).
"""

from __future__ import annotations

import re
from pathlib import Path

import app

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_version_is_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", app.__version__), app.__version__


def test_prd_is_present_and_substantive() -> None:
    prd = REPO_ROOT / "docs" / "PRD.md"
    assert prd.is_file(), "docs/PRD.md must exist (it defines every requirement ID)"
    text = prd.read_text(encoding="utf-8")
    assert len(text.splitlines()) > 800, "PRD looks truncated"
    # Requirement IDs are the contract the code and eval reports reference.
    for req in ("KB-01", "RET-03", "ANS-02", "ACT-09", "EVAL-04", "SEC-10"):
        assert req in text, f"PRD missing requirement {req}"


def test_env_example_documents_required_settings() -> None:
    env = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "LLM_PROVIDER",
        "DATABASE_URL",
        "EMBEDDING_MODEL",
        "GATE_RELEVANCE_MIN",
        "GATE_USE_CROSS_ENCODER",
        "CONFIRMATION_TTL_S",
        "PROMPT_VERSION",
        "FEATURE_TOOLS",
    ):
        assert key in env, f"missing {key} in .env.example"


def test_no_secrets_committed() -> None:
    """Guardrail: the example env must never contain a real-looking key."""
    env = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert not re.search(r"sk-[A-Za-z0-9]{20,}", env)
    assert not re.search(r"ghp_[A-Za-z0-9]{20,}", env)
