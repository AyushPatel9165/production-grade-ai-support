"""Every eval artifact says exactly what produced it (EVAL-13, MVP-AC-24).

A metric without provenance is a rumour. Two runs of "faithfulness 0.875" mean different
things if the prompt, the chunker, the model or the gate thresholds differ, and the README
promises that every published number traces to an artifact with a run id, a config hash and
a git SHA. This module produces that block.

Three rules it follows:

* **Secrets never enter the hash.** Keys, tokens and canary values are dropped before
  hashing, so a config hash can be pasted into a report without leaking anything.
* **The hash covers behaviour, not paths.** Absolute paths and timestamps are excluded:
  two checkouts of the same commit on two machines must hash identically, or the hash
  cannot be compared.
* **Missing git is reported, not faked.** A source tarball has no `.git`; the block says
  `"git_sha": null` and `"git_dirty": null` rather than inventing a value.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

# Anything whose value must not be reproduced in a committed artifact.
_SECRET_FIELDS = ("api_key", "secret", "token", "password", "canary", "auth_api_keys")

# Values that differ between two identical runs on two machines.
_VOLATILE_FIELDS = ("data_dir", "sqlite_path", "log_level")


def _is_secret(name: str) -> bool:
    lowered = name.lower()
    return any(fragment in lowered for fragment in _SECRET_FIELDS)


def config_snapshot(settings: Any) -> dict[str, object]:
    """The behaviour-affecting settings, secrets dropped, values stringified for hashing."""
    snapshot: dict[str, object] = {}
    items = (
        settings.model_dump().items() if hasattr(settings, "model_dump") else vars(settings).items()
    )
    for key, value in items:
        if _is_secret(key) or key in _VOLATILE_FIELDS:
            continue
        if isinstance(value, Path):
            continue
        snapshot[key] = value if isinstance(value, (int, float, bool)) else str(value)
    return snapshot


def config_hash(snapshot: dict[str, object]) -> str:
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _git(*args: str) -> str | None:
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", *args],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def provenance(settings: Any, *, dataset: str | None = None) -> dict[str, object]:
    """The block every report embeds: what ran, on which commit, with which config."""
    snapshot = config_snapshot(settings)
    sha = _git("rev-parse", "HEAD")
    dirty = _git("status", "--porcelain")
    return {
        "config_hash": config_hash(snapshot),
        "git_sha": sha,
        # None means "not a git checkout"; True means "uncommitted changes present", which
        # is the difference between a reproducible artifact and a preview of one.
        "git_dirty": None if sha is None or dirty is None else bool(dirty),
        "dataset": dataset,
        "model": str(getattr(settings, "llm_model", "unknown")),
        "provider": str(getattr(settings, "llm_provider", "unknown")),
        "prompt_version": str(getattr(settings, "prompt_version", "unknown")),
        "chunker_version": str(getattr(settings, "chunker_version", "unknown")),
        "embedding": (
            f"{getattr(settings, 'embedding_backend', '?')}:"
            f"{getattr(settings, 'embedding_model', '?')}"
        ),
        "seed": int(getattr(settings, "seed", 0) or 0),
    }
