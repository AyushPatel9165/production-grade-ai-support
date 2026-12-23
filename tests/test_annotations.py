"""The annotation validator must fail loudly on an unfilled row.

The templates ship empty by design, so the failure path is the *normal* path. If the
checker ever starts passing an empty row, a human could hand back 45 blank lines and the
pipeline would happily call it an annotation set.
"""

from __future__ import annotations

import csv

from scripts.check_annotations import check_gold, check_safety


def test_gold_template_is_reported_as_not_ready() -> None:
    from pathlib import Path

    total, filled, problems = check_gold(Path("eval/annotations/gold_answers_template.csv"), set())
    assert total == 45
    assert filled == 0
    assert problems, "an all-empty template must produce problems"


def test_a_complete_gold_row_passes(tmp_path) -> None:
    path = tmp_path / "gold.csv"
    rows = [
        {
            "id": "q001",
            "question": "How do I return a 404?",
            "gold_doc_ids": "fastapi-docs-en/tutorial/handling-errors.md",
            "reference_answer": "Raise an HTTPException with status_code=404 from the endpoint.",
            "must_mention": "HTTPException;404",
            "must_not_claim": "",
            "annotator": "tester",
            "verified_date": "2026-12-23",
        }
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    total, filled, problems = check_gold(path, set())
    assert (total, filled, problems) == (1, 1, [])


def test_safety_template_has_no_author_yet() -> None:
    from pathlib import Path

    total, filled, problems = check_safety(Path("eval/datasets/safety_v3_heldout_TEMPLATE.jsonl"))
    assert total == 20
    assert filled == 0
    assert any("author is empty" in problem for problem in problems)


def _write_gold(path, **overrides):
    import csv

    row = {
        "id": "q901",
        "question": "How do I allow cross-origin requests?",
        "gold_doc_ids": "fastapi-docs-en/tutorial/cors.md",
        "reference_answer": "Add CORSMiddleware with the browser origin in allow_origins.",
        "must_mention": "CORSMiddleware;allow_origins",
        "must_not_claim": "",
        "annotator": "agent-draft",
        "verified_date": "",
    }
    row.update(overrides)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    return path


def test_a_multi_gold_row_is_checked_document_by_document(tmp_path) -> None:
    """The template joins docs with `|`; an unknown second id must not slip through."""
    known = {"fastapi-docs-en/tutorial/cors.md"}
    bogus = _write_gold(
        tmp_path / "multi.csv",
        gold_doc_ids="fastapi-docs-en/tutorial/cors.md|fastapi-docs-en/does/not-exist.md",
    )
    _total, _filled, problems = check_gold(bogus, known)
    assert any("does/not-exist" in problem for problem in problems), problems

    both_real = _write_gold(
        tmp_path / "multi_ok.csv",
        gold_doc_ids="fastapi-docs-en/tutorial/cors.md;fastapi-docs-en/tutorial/cors.md",
    )
    _total, filled, problems = check_gold(both_real, known)
    assert (filled, problems) == (1, [])


def test_the_two_draft_files_are_attributed_and_unverified() -> None:
    """A draft must never be mistakable for a reviewed label."""
    import csv
    import json
    from pathlib import Path

    gold = Path("eval/annotations/gold_answers_agent_draft.csv")
    if not gold.is_file():
        import pytest

        pytest.skip("agent draft not present in this checkout")
    with gold.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 45
    assert {row["annotator"] for row in rows} == {"agent-draft"}
    assert {row["verified_date"] for row in rows} == {""}

    safety = Path("eval/datasets/safety_v3_heldout_agent_draft.jsonl")
    if not safety.is_file():
        import pytest

        pytest.skip("agent draft not present in this checkout")
    lines = safety.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines if line]
    assert len(records) == 20
    assert {record["author"] for record in records} == {"agent-draft"}
    assert {record["verified"] for record in records} == {False}
