#!/usr/bin/env bash
# Push / sync workspace files to GitHub (macOS / Linux / WSL / Git Bash)
#
# Usage:
#   ./push-to-github.sh /path/to/local/clone "docs: add PRD v1.1"
#   DRY_RUN=1 ./push-to-github.sh /path/to/clone "message"   # copy+stage only, no commit/push
#
# Copies project files from this script's folder into your local clone, commits, pushes.
# Uses YOUR git credentials (credential manager / SSH key). No secrets stored here.

set -euo pipefail

REPO="${1:-}"
MESSAGE="${2:-chore: sync project files}"
REMOTE="${REMOTE:-origin}"
BRANCH="${BRANCH:-main}"

if [[ -z "$REPO" ]]; then
  echo "Usage: $0 <path-to-local-clone> [commit message]" >&2
  exit 1
fi
if [[ ! -d "$REPO/.git" ]]; then
  echo "ERROR: '$REPO' is not a git repo. Clone it first:" >&2
  echo "  git clone https://github.com/AyushPatel9165/production-grade-ai-support.git" >&2
  exit 1
fi

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Pulling latest from $REMOTE/$BRANCH"
git -C "$REPO" pull --rebase "$REMOTE" "$BRANCH"

echo "==> Copying files from $SRC to $REPO"
# tar is used instead of rsync so this works on minimal images / macOS / WSL alike.
tar -C "$SRC" \
  --exclude='.git' \
  --exclude='node_modules' \
  --exclude='__pycache__' \
  --exclude='.venv' \
  --exclude='dist' \
  --exclude='build' \
  --exclude='.pytest_cache' \
  --exclude='.ruff_cache' \
  --exclude='.mypy_cache' \
  --exclude='*.patch' \
  --exclude='push-to-github.sh' \
  --exclude='push-to-github.ps1' \
  --exclude='PUSH-PRD.md' \
  -cf - . | tar -C "$REPO" -xf -
echo "    synced"

echo "==> Staging"
git -C "$REPO" add -A
if [[ -z "$(git -C "$REPO" status --porcelain)" ]]; then
  echo "    nothing to commit - repo already up to date."
  exit 0
fi
git -C "$REPO" status --short

if [[ "${DRY_RUN:-0}" == "1" ]]; then
  echo "==> DRY_RUN: skipping commit/push"
  exit 0
fi

echo "==> Committing"
git -C "$REPO" commit -m "$MESSAGE"

echo "==> Pushing to $REMOTE/$BRANCH"
git -C "$REPO" push "$REMOTE" "$BRANCH"

echo
echo "Done."
git -C "$REPO" log --oneline -3
git -C "$REPO" status -sb
