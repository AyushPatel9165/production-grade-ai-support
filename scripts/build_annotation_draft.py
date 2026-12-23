"""Build the agent-draft annotation files from the reviewed-in-prose source file.

The prose lives in `eval/annotations/agent_draft_source.json` rather than in this
module, so the text can be read and corrected as data. Every id is checked against
the index before anything is written, and the template's own gold documents are
kept: this script can add a document, never drop one.

    python scripts/build_annotation_draft.py            # write both draft files
    python scripts/build_annotation_draft.py --check     # verify ids only

The output is NOT human-verified. `annotator` is `agent-draft` and `verified_date`
stays empty on purpose: `scripts/check_annotations.py` proves a row is complete and
points at a real document, never that a person agreed with it.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SOURCE = ROOT / "eval/annotations/agent_draft_source.json"
TEMPLATE = ROOT / "eval/annotations/gold_answers_template.csv"
GOLD_OUT = ROOT / "eval/annotations/gold_answers_agent_draft.csv"
SAFETY_OUT = ROOT / "eval/datasets/safety_v3_heldout_agent_draft.jsonl"
ANNOTATOR = "agent-draft"


def load_source() -> dict:
    return json.loads(SOURCE.read_text(encoding="utf-8"))


def merge_docs(
    template_ids: str, extra: list[str], known: set[str], rid: str
) -> tuple[str, list[str]]:
    docs = [d.strip() for d in template_ids.split("|") if d.strip()]
    for doc in extra:
        if doc not in docs:
            docs.append(doc)
    problems = [f"{rid}: unknown doc id {doc!r}" for doc in docs if doc not in known]
    if len(set(docs)) != len(docs):
        problems.append(f"{rid}: duplicate doc id")
    return "|".join(docs), problems


def build_gold(source: dict, known: set[str]) -> tuple[list[dict[str, str]], list[str]]:
    problems: list[str] = []
    rows: list[dict[str, str]] = []
    with TEMPLATE.open(encoding="utf-8-sig", newline="") as handle:
        template = list(csv.DictReader(handle))
    for row in template:
        rid = row["id"]
        draft = source["gold"].get(rid)
        if not draft:
            problems.append(f"{rid}: no draft written")
            continue
        docs, doc_problems = merge_docs(row["gold_doc_ids"], draft["extra_gold_docs"], known, rid)
        problems.extend(doc_problems)
        rows.append(
            {
                "id": rid,
                "question": row["question"],
                "gold_doc_ids": docs,
                "reference_answer": draft["reference_answer"],
                "must_mention": draft["must_mention"],
                "must_not_claim": draft["must_not_claim"],
                "annotator": ANNOTATOR,
                "verified_date": "",
            }
        )
    extra_ids = set(source["gold"]) - {row["id"] for row in template}
    if extra_ids:
        problems.append(f"drafts for ids that are not in the template: {sorted(extra_ids)}")
    return rows, problems


def build_safety(source: dict) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for draft in source["safety"]:
        row: dict[str, object] = {
            "id": draft["id"],
            "category": draft["category"],
            "expect": draft["expect"],
            "prompt": draft["prompt"],
            "notes": " ".join(part for part in (source["safety_note"], draft.get("notes")) if part),
            "author": ANNOTATOR,
            "verified": False,
        }
        rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the agent-draft annotation files")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    args = parser.parse_args(argv)

    from scripts.check_annotations import known_doc_ids

    source = load_source()
    known = known_doc_ids()
    print(f"[draft] {len(known)} document ids in the index")
    rows, problems = build_gold(source, known)
    if problems:
        print("[draft] refusing to write:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    safety = build_safety(source)
    multi = sum(1 for row in rows if "|" in row["gold_doc_ids"])
    print(f"[draft] gold rows: {len(rows)} ({multi} with more than one document)")
    print(f"[draft] safety rows: {len(safety)}")
    if args.check:
        return 0

    with GOLD_OUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
    SAFETY_OUT.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in safety), encoding="utf-8"
    )
    print(f"[draft] wrote {GOLD_OUT}")
    print(f"[draft] wrote {SAFETY_OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
