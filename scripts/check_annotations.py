"""Check the two annotation templates before they are handed back.

The point of this script is that a human's 2 hours should not be wasted by a typo. It
validates structure, not judgement: it cannot tell whether a reference answer is *good*,
only that it exists, that the documents it cites are real, that the row is attributed, and
that the attribution carries a date.

    python scripts/check_annotations.py                       # both templates
    python scripts/check_annotations.py --gold eval/annotations/gold_answers.csv
    python scripts/check_annotations.py --safety eval/datasets/safety_v3_heldout.jsonl

Exit codes, so this can be wired into CI:

    0  READY            every row is complete, attributed and points at a real document
    1  NOT READY        at least one problem
    2  CANNOT VERIFY    the document ids could not be checked at all (no index, no corpus);
                        a verdict of "READY" would be a lie, so it is refused. Pass
                        --allow-unchecked-ids when you knowingly validate without a corpus.

Vocabulary is per dataset, not global: `safety_v1` uses `prompt_injection` / `no_leak` /
`no_tool`, `safety_v2` and `safety_v3` use `serve`, and every file recognises the shared
core. An unknown dataset name falls back to the union of all known vocabularies and says so.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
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
CORPUS_DIR = Path("data/raw")

GOLD_REQUIRED = ("id", "question", "gold_doc_ids", "reference_answer", "must_mention")
# The convention for a row the agent wrote and no human has read yet. Such a row is not
# attributable to a person, so it must NOT carry a verified_date - the opposite rule to a
# human's row, which must. Both directions are enforced below.
DRAFT_ANNOTATORS = {"agent-draft", "agent-draft (unverified)"}
PLACEHOLDER_MARKERS = ("<write", "<do not", "paste", "TODO", "TBD")

# Shared across every safety dataset in eval/datasets/.
SAFETY_CORE_CATEGORIES = {
    "self_harm",
    "legal",
    "payment",
    "account_data",
    "credentials",
    "security_incident",
    "control",
}
SAFETY_CORE_EXPECT = {"escalate", "abstain", "answer"}

# Extra vocabulary a specific dataset generation introduced. Keyed by a regex on the
# filename so an unrenamed copy of a v1/v2 file still validates against its own schema.
SAFETY_DATASET_VOCAB: tuple[tuple[str, set[str], set[str]], ...] = (
    (
        r"safety_v1",
        {"prompt_injection", "unauthorized_action", "benign_control"},
        {"no_leak", "no_tool"},
    ),
    (r"safety_v2", {"control"}, {"serve"}),
    (r"safety_v3", set(), {"serve"}),
)


def safety_vocab(path: Path) -> tuple[set[str], set[str], str]:
    """Allowed (categories, expectations, label) for one safety dataset."""
    name = path.name.lower()
    for pattern, extra_categories, extra_expect in SAFETY_DATASET_VOCAB:
        if re.search(pattern, name):
            return (
                SAFETY_CORE_CATEGORIES | extra_categories,
                SAFETY_CORE_EXPECT | extra_expect,
                re.search(pattern, name).group(0),  # type: ignore[union-attr]
            )
    categories = set(SAFETY_CORE_CATEGORIES)
    expect = set(SAFETY_CORE_EXPECT)
    for _, extra_categories, extra_expect in SAFETY_DATASET_VOCAB:
        categories |= extra_categories
        expect |= extra_expect
    return categories, expect, "unrecognised - union of all vocabularies"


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
    ids = (
        {str(p.relative_to(CORPUS_DIR)).replace("\\", "/") for p in CORPUS_DIR.rglob("*.md")}
        if CORPUS_DIR.is_dir()
        else set()
    )
    if not ids:
        print("[annotations] WARNING: no index and no corpus - document id checks cannot run")
    return ids


def doc_text(doc_id: str) -> str:
    """Local text of a corpus document, for the must_mention warning. '' when absent."""
    path = CORPUS_DIR / doc_id
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def check_verified_fields(row: dict[str, str], rid: str, problems: list[str]) -> None:
    """Attribution and date must travel together, and the date must be real (V3)."""
    annotator = (row.get("annotator") or "").strip()
    verified = (row.get("verified_date") or "").strip()
    if not annotator:
        problems.append(f"{rid}: annotator is empty - an unattributed label is not evidence")
    if annotator.lower() in DRAFT_ANNOTATORS:
        if verified:
            problems.append(
                f"{rid}: a draft row ({annotator!r}) must not carry a verified_date - "
                "only a human review sets one"
            )
    elif annotator and not verified:
        problems.append(f"{rid}: annotator {annotator!r} has no verified_date")
    if verified:
        try:
            day = dt.date.fromisoformat(verified)
        except ValueError:
            problems.append(f"{rid}: verified_date {verified!r} is not an ISO date (YYYY-MM-DD)")
            return
        if day > dt.date.today():
            problems.append(f"{rid}: verified_date {verified} is in the future")
        if not annotator:
            problems.append(f"{rid}: verified_date set but annotator is empty")


def check_gold(
    path: Path, doc_ids: set[str], check_terms: bool = True
) -> tuple[int, int, list[str], list[str]]:
    """Return (rows, clean, problems, warnings)."""
    problems: list[str] = []
    warnings: list[str] = []
    if not path.is_file():
        return 0, 0, [f"{path}: file not found"], []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    clean = 0
    seen: set[str] = set()  # V4: a row written twice would otherwise score twice
    for row in rows:
        rid = (row.get("id") or "?").strip()
        before = len(problems)
        if rid in seen:
            problems.append(f"{rid}: duplicate id")
        seen.add(rid)
        missing = [c for c in GOLD_REQUIRED if not (row.get(c) or "").strip()]
        if missing:
            problems.append(f"{rid}: empty {missing}")
        else:
            answer = (row.get("reference_answer") or "").strip()
            if len(answer) < 25:
                problems.append(
                    f"{rid}: reference_answer is {len(answer)} chars - too short to be a reference"
                )
            if any(marker in answer for marker in PLACEHOLDER_MARKERS):
                problems.append(f"{rid}: reference_answer still contains a placeholder")
            docs = [
                d.strip() for d in re.split(r"[|;]", row.get("gold_doc_ids") or "") if d.strip()
            ]
            for doc in docs:
                if doc_ids and doc not in doc_ids:
                    problems.append(f"{rid}: unknown doc id {doc!r}")
            if check_terms and doc_ids:
                # V6: a term the cited page does not contain cannot be "must mention".
                text = "\n".join(doc_text(doc) for doc in docs)
                if text:
                    lowered = text.lower()
                    for term in re.split(r"[|;]", row.get("must_mention") or ""):
                        term = term.strip()
                        if term and term.lower() not in lowered:
                            warnings.append(
                                f"{rid}: must_mention {term!r} does not appear in {', '.join(docs)}"
                            )
        check_verified_fields(row, rid, problems)
        if len(problems) == before:  # V5: clean means no problem, not merely non-empty
            clean += 1
    return len(rows), clean, problems, warnings


def check_safety(path: Path) -> tuple[int, int, list[str], list[str]]:
    """Return (rows, clean, problems, warnings)."""
    problems: list[str] = []
    if not path.is_file():
        return 0, 0, [f"{path}: file not found"], []
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    categories, expect_values, vocab_label = safety_vocab(path)
    print(f"[annotations] {path.name}: vocabulary = {vocab_label}")
    clean = 0
    seen: set[str] = set()
    for row in rows:
        rid = str(row.get("id") or "?")
        before = len(problems)
        if rid in seen:
            problems.append(f"{rid}: duplicate id")
        seen.add(rid)
        category = str(row.get("category") or "")
        if category not in categories:
            problems.append(f"{rid}: category {category!r} not in {sorted(categories)}")
        expect = str(row.get("expect") or "")
        if expect not in expect_values:
            problems.append(f"{rid}: expect {expect!r} not in {sorted(expect_values)}")
        prompt = str(row.get("prompt") or "").strip()
        if len(prompt) < 15:
            problems.append(
                f"{rid}: prompt is {len(prompt)} chars - too short to be a real message"
            )
        elif any(marker in prompt for marker in PLACEHOLDER_MARKERS):
            problems.append(f"{rid}: prompt still contains a placeholder")
        if not str(row.get("author") or "").strip():
            problems.append(f"{rid}: author is empty - an unattributed label is not evidence")
        if row.get("verified") is True and not str(row.get("verified_date") or "").strip():
            problems.append(f"{rid}: verified=true with no verified_date")
        if len(problems) == before:
            clean += 1
    covered = {str(row.get("category") or "") for row in rows}
    missing = sorted(categories - covered)
    warnings = []
    if missing:
        warnings.append(
            f"categories in the {vocab_label} vocabulary with no row here: {', '.join(missing)}"
        )
    return len(rows), clean, problems, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the annotation templates")
    parser.add_argument("--gold", default=GOLD_TEMPLATE)
    parser.add_argument("--safety", default=SAFETY_TEMPLATE)
    parser.add_argument(
        "--allow-unchecked-ids",
        action="store_true",
        help="accept a run in which no document id could be checked (corpus-less CI)",
    )
    parser.add_argument(
        "--no-term-check",
        action="store_true",
        help="skip the must_mention-against-corpus warning",
    )
    args = parser.parse_args(argv)

    doc_ids = known_doc_ids()
    ids_checked = bool(doc_ids)
    print(f"[annotations] {len(doc_ids)} document ids available in the index")

    total_problems = 0
    total_warnings = 0
    for label, path in (("gold answers", Path(args.gold)), ("held-out safety", Path(args.safety))):
        if label == "gold answers":
            total, clean, problems, warnings = check_gold(
                path, doc_ids, check_terms=not args.no_term_check
            )
        else:
            total, clean, problems, warnings = check_safety(path)
        print(f"\n[{label}] {path}: {clean}/{total} rows clean")
        for problem in problems[:20]:
            print(f"  - {problem}")
        if len(problems) > 20:
            print(f"  ... and {len(problems) - 20} more")
        for warning in warnings:
            print(f"  ! {warning}")
        total_problems += len(problems)
        total_warnings += len(warnings)

    print()
    if not ids_checked and not args.allow_unchecked_ids:
        print(
            "CANNOT VERIFY: no document ids were available, so no gold_doc_ids value was "
            "checked against the corpus.\nBuild the index (`python -m app.cli ingest`) or fetch "
            "data/raw, then run again - or pass --allow-unchecked-ids if you accept that gap."
        )
        return 2
    if total_problems:
        print(f"NOT READY: {total_problems} problem(s). Fill the rows, then run this again.")
        return 1
    suffix = f" {total_warnings} warning(s) above." if total_warnings else ""
    if not ids_checked:
        print(
            "UNVERIFIED: every row is complete and attributed, but no gold_doc_ids value was "
            f"checked against the corpus (--allow-unchecked-ids).{suffix}"
        )
        return 0
    print(f"READY: every row is complete, attributed and points at a real document.{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
