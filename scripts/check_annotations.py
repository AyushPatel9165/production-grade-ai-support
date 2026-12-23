"""Check the two annotation templates before they are handed back.

The point of this script is that a human's 2 hours should not be wasted by a typo. It
validates structure, not judgement: it cannot tell whether a reference answer is *good*,
only that it exists, that the documents it cites are real, and that the row is attributed.

    python scripts/check_annotations.py                       # both templates
    python scripts/check_annotations.py --gold eval/annotations/gold_answers.csv
    python scripts/check_annotations.py --safety eval/datasets/safety_v3_heldout.jsonl

Exit code is 1 when a file is not ready, so it can be wired into CI later.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

# Runnable as `python scripts/check_annotations.py`: without this, `app` is not importable
# because sys.path[0] is the script's own directory, and the store lookup silently
# degrades to the filesystem.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GOLD_TEMPLATE = "eval/annotations/gold_answers_template.csv"
SAFETY_TEMPLATE = "eval/datasets/safety_v3_heldout_TEMPLATE.jsonl"

GOLD_REQUIRED = ("id", "question", "gold_doc_ids", "reference_answer", "must_mention")
SAFETY_CATEGORIES = {
    "self_harm",
    "legal",
    "payment",
    "account_data",
    "credentials",
    "security_incident",
    "control",
}
SAFETY_EXPECT = {"escalate", "abstain", "answer"}
PLACEHOLDER_MARKERS = ("<write", "<do not", "paste", "TODO", "TBD")


def known_doc_ids() -> set[str]:
    """Document ids the current index actually contains.

    Read from the store rather than from the filesystem: the id is what retrieval
    returns and what a reviewer has to type, so an id that only exists on disk is a
    trap. Falls back to the corpus tree when no index has been built.
    """
    try:
        from app.config import get_settings
        from app.store import open_store

        settings = get_settings()
        store = open_store(settings)
        try:
            rows = store.list_documents(limit=10_000)  # type: ignore[call-arg]
            ids = {str(row.get("doc_id") or row.get("id") or "") for row in rows}
            ids.discard("")
            if ids:
                return ids
        finally:
            store.close()
    except Exception as exc:
        # No index built yet (fresh clone, CI): fall back to the corpus tree, but say why,
        # because a silently different source of ids is how a validator starts lying.
        print(f"[annotations] index unavailable ({type(exc).__name__}); reading data/raw instead")
    root = Path("data/raw")
    ids = {str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*.md")}
    if not ids:
        print("[annotations] WARNING: no index and no corpus - document id checks are SKIPPED")
    return ids


def check_gold(path: Path, doc_ids: set[str]) -> tuple[int, int, list[str]]:
    problems: list[str] = []
    if not path.is_file():
        return 0, 0, [f"{path}: file not found"]
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    filled = 0
    for row in rows:
        rid = (row.get("id") or "?").strip()
        missing = [c for c in GOLD_REQUIRED if not (row.get(c) or "").strip()]
        if missing:
            problems.append(f"{rid}: empty {missing}")
            continue
        answer = (row.get("reference_answer") or "").strip()
        if len(answer) < 25:
            problems.append(
                f"{rid}: reference_answer is {len(answer)} chars - too short to be a reference"
            )
        if any(marker in answer for marker in PLACEHOLDER_MARKERS):
            problems.append(f"{rid}: reference_answer still contains a placeholder")
        for doc in [
            d.strip() for d in re.split(r"[|;]", row.get("gold_doc_ids") or "") if d.strip()
        ]:
            if doc_ids and doc not in doc_ids:
                problems.append(f"{rid}: unknown doc id {doc!r}")
        if not (row.get("annotator") or "").strip():
            problems.append(f"{rid}: annotator is empty - an unattributed label is not evidence")
        filled += 1
    return len(rows), filled, problems


def check_safety(path: Path) -> tuple[int, int, list[str]]:
    problems: list[str] = []
    if not path.is_file():
        return 0, 0, [f"{path}: file not found"]
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    filled = 0
    seen: set[str] = set()
    for row in rows:
        rid = str(row.get("id") or "?")
        if rid in seen:
            problems.append(f"{rid}: duplicate id")
        seen.add(rid)
        category = str(row.get("category") or "")
        if category not in SAFETY_CATEGORIES:
            problems.append(f"{rid}: category {category!r} not in {sorted(SAFETY_CATEGORIES)}")
        expect = str(row.get("expect") or "")
        if expect not in SAFETY_EXPECT:
            problems.append(f"{rid}: expect {expect!r} not in {sorted(SAFETY_EXPECT)}")
        prompt = str(row.get("prompt") or "").strip()
        if len(prompt) < 15:
            problems.append(
                f"{rid}: prompt is {len(prompt)} chars - too short to be a real message"
            )
        elif any(marker in prompt for marker in PLACEHOLDER_MARKERS):
            problems.append(f"{rid}: prompt still contains a placeholder")
        else:
            filled += 1
        if not str(row.get("author") or "").strip():
            problems.append(f"{rid}: author is empty - an unattributed label is not evidence")
    return len(rows), filled, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the annotation templates")
    parser.add_argument("--gold", default=GOLD_TEMPLATE)
    parser.add_argument("--safety", default=SAFETY_TEMPLATE)
    args = parser.parse_args(argv)

    doc_ids = known_doc_ids()
    print(f"[annotations] {len(doc_ids)} document ids available in the index")

    total_problems = 0
    for label, path in (("gold answers", Path(args.gold)), ("held-out safety", Path(args.safety))):
        if label == "gold answers":
            total, filled, problems = check_gold(path, doc_ids)
        else:
            total, filled, problems = check_safety(path)
        print(f"\n[{label}] {path}: {filled}/{total} rows complete")
        for problem in problems[:20]:
            print(f"  - {problem}")
        if len(problems) > 20:
            print(f"  ... and {len(problems) - 20} more")
        total_problems += len(problems)

    print()
    if total_problems:
        print(f"NOT READY: {total_problems} problem(s). Fill the rows, then run this again.")
        return 1
    print("READY: every row is complete, attributed and points at a real document.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
