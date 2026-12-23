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
