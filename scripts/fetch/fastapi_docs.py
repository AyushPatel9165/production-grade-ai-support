"""Fetch the approved corpus described in data/corpus.yaml.

Deterministic by construction: the repo is cloned shallow at a pinned ref, the
resolved commit SHA is recorded, and only the listed documents are copied. The
fetched text lands in data/raw/ (git-ignored); only this script, the manifest
and the licence file are committed.

Usage:
    python scripts/fetch/fastapi_docs.py --manifest data/corpus.yaml --out data/raw
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import yaml


def _run(cmd: list[str], cwd: Path | None = None) -> str:

    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{result.stderr[-2000:]}")
    return result.stdout.strip()


_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def resolve_commit(origin_url: str, ref: str) -> str:
    """Pin the exact commit for this ref (SHA, branch, or tag) so the corpus is reproducible."""
    if _SHA_RE.match(ref):
        return ref.lower()
    for pattern in (f"refs/heads/{ref}", f"refs/tags/{ref}"):
        out = _run(["git", "ls-remote", origin_url, pattern])
        if out:
            return out.split()[0]
    raise RuntimeError(f"could not resolve ref {ref!r} on {origin_url}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/corpus.yaml"))
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    parser.add_argument("--ref", default=None, help="override the ref in the manifest")
    args = parser.parse_args()

    manifest = yaml.safe_load(args.manifest.read_text(encoding="utf-8"))
    set_id = manifest["set_id"]
    origin_url = manifest["origin_url"]
    ref = args.ref or manifest.get("ref", "master")
    wanted: list[str] = [d["path"] for d in manifest["docs"]]

    commit = resolve_commit(origin_url, ref)
    print(f"[fetch] {set_id}: {len(wanted)} docs at {ref} ({commit[:12]})")

    with tempfile.TemporaryDirectory() as tmp:
        clone = Path(tmp) / "repo"
        if _SHA_RE.match(ref):
            clone.mkdir(parents=True, exist_ok=True)
            _run(["git", "init"], cwd=clone)
            _run(["git", "remote", "add", "origin", origin_url], cwd=clone)
            _run(["git", "sparse-checkout", "init", "--cone"], cwd=clone)
            _run(["git", "sparse-checkout", "set", "docs/en/docs"], cwd=clone)
            _run(
                ["git", "fetch", "--depth", "1", "--filter=blob:none", "origin", commit], cwd=clone
            )
            _run(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=clone)
        else:
            _run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--filter=blob:none",
                    "--sparse",
                    "--branch",
                    ref,
                    origin_url,
                    str(clone),
                ]
            )
            _run(["git", "sparse-checkout", "set", "docs/en/docs"], cwd=clone)
        actual_commit = _run(["git", "rev-parse", "HEAD"], cwd=clone)

        src_root = clone / "docs" / "en" / "docs"
        dest_root = args.out / set_id
        if dest_root.exists():
            shutil.rmtree(dest_root)
        dest_root.mkdir(parents=True, exist_ok=True)

        missing: list[str] = []
        copied = 0
        total_bytes = 0
        for rel in wanted:
            src = src_root / rel
            if not src.is_file():
                missing.append(rel)
                continue
            dest = dest_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            copied += 1
            total_bytes += dest.stat().st_size

        licence_src = clone / "LICENSE"
        if licence_src.is_file():
            shutil.copyfile(licence_src, dest_root / "LICENSE")

        record = {
            "set_id": set_id,
            "title": manifest["title"],
            "origin_url": origin_url,
            "ref": ref,
            "commit": actual_commit,
            "licence": manifest["licence"],
            "licence_url": manifest["licence_url"],
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "docs_requested": len(wanted),
            "docs_fetched": copied,
            "docs_missing": missing,
            "bytes": total_bytes,
        }
        (dest_root / "manifest.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    print(
        f"[fetch] copied {copied}/{len(wanted)} docs, {total_bytes / 1024:.0f} KiB -> {dest_root}"
    )
    if missing:
        print(f"[fetch] WARNING missing {len(missing)} docs: {missing[:5]}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
