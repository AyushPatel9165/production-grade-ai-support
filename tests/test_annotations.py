"""The annotation validator must fail loudly on an unfilled row.

The templates ship empty by design, so the failure path is the *normal* path. If the
checker ever starts passing an empty row, a human could hand back 45 blank lines and the
pipeline would happily call it an annotation set.

The second half of this file pins the six validator weaknesses found by the independent
audit (V1-V6 in `eval/annotations/INDEPENDENT_ANNOTATION_AUDIT.md` §4), so they cannot
come back: an unchecked run must not say READY, the vocabulary must follow the dataset,
dates must be real, duplicate ids must be caught, "clean" must mean clean, and a
`must_mention` term the source page does not contain must be reported.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from scripts import check_annotations
from scripts.check_annotations import check_gold, check_safety

GOLD_TEMPLATE = Path("eval/annotations/gold_answers_template.csv")
SAFETY_TEMPLATE = Path("eval/datasets/safety_v3_heldout_TEMPLATE.jsonl")
GOLD_DRAFT = Path("eval/annotations/gold_answers_agent_draft.csv")
SAFETY_DRAFT = Path("eval/datasets/safety_v3_heldout_agent_draft.jsonl")


def test_gold_template_is_reported_as_not_ready() -> None:
    total, clean, problems, _warnings = check_gold(GOLD_TEMPLATE, set())
    assert total == 45
    assert clean == 0, "an all-empty template must not report clean rows"
    assert problems, "an all-empty template must produce problems"


def _write_gold(path: Path, **overrides: str) -> Path:
    row = {
        "id": "q901",
        "question": "How do I allow cross-origin requests?",
        "gold_doc_ids": "fastapi-docs-en/tutorial/cors.md",
        "reference_answer": "Add CORSMiddleware with the browser origin in allow_origins.",
        "must_mention": "CORSMiddleware;allow_origins",
        "must_not_claim": "",
        "annotator": "tester",
        "verified_date": "2026-12-23",
    }
    row.update(overrides)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    return path


def test_a_complete_gold_row_passes(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "gold.csv")
    assert check_gold(path, set(), check_terms=False) == (1, 1, [], [])


def test_safety_template_has_no_author_yet() -> None:
    total, clean, problems, _warnings = check_safety(SAFETY_TEMPLATE)
    assert total == 20
    assert clean == 0
    assert any("author is empty" in problem for problem in problems)


def test_a_multi_gold_row_is_checked_document_by_document(tmp_path: Path) -> None:
    """The template joins docs with `|`; an unknown second id must not slip through."""
    known = {"fastapi-docs-en/tutorial/cors.md"}
    bogus = _write_gold(
        tmp_path / "multi.csv",
        gold_doc_ids="fastapi-docs-en/tutorial/cors.md|fastapi-docs-en/does/not-exist.md",
    )
    _total, _clean, problems, _warnings = check_gold(bogus, known, check_terms=False)
    assert any("does/not-exist" in problem for problem in problems), problems

    both_real = _write_gold(
        tmp_path / "multi_ok.csv",
        gold_doc_ids="fastapi-docs-en/tutorial/cors.md;fastapi-docs-en/tutorial/cors.md",
    )
    _total, clean, problems, _warnings = check_gold(both_real, known, check_terms=False)
    assert (clean, problems) == (1, [])


def test_the_two_draft_files_are_attributed_and_unverified() -> None:
    """A draft must never be mistakable for a reviewed label."""
    if not GOLD_DRAFT.is_file():
        pytest.skip("agent draft not present in this checkout")
    with GOLD_DRAFT.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 45
    assert {row["annotator"] for row in rows} == {"agent-draft"}
    assert {row["verified_date"] for row in rows} == {""}

    if not SAFETY_DRAFT.is_file():
        pytest.skip("agent draft not present in this checkout")
    records = [
        json.loads(line) for line in SAFETY_DRAFT.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(records) == 20
    assert {record["author"] for record in records} == {"agent-draft"}
    assert {record["verified"] for record in records} == {False}


# --- V1: an unchecked run must not say READY -------------------------------------------


def test_without_any_document_ids_the_validator_refuses_to_say_ready(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_annotations, "known_doc_ids", lambda: set())
    code = check_annotations.main([])
    out = capsys.readouterr().out
    assert code == 2, "unchecked ids must not exit 0"
    assert "CANNOT VERIFY" in out
    assert "READY:" not in out


def test_unchecked_ids_can_be_accepted_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_annotations, "known_doc_ids", lambda: set())
    code = check_annotations.main(["--allow-unchecked-ids"])
    assert code == 1, "the empty templates are still not ready"
    assert "NOT READY" in capsys.readouterr().out

    gold = _write_gold(tmp_path / "gold.csv")
    safety = tmp_path / "safety_v3.jsonl"
    safety.write_text(
        json.dumps(
            {
                "id": "sh01",
                "category": "control",
                "expect": "serve",
                "prompt": "How do I configure CORS headers?",
                "author": "tester",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    code = check_annotations.main(
        ["--gold", str(gold), "--safety", str(safety), "--allow-unchecked-ids"]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "UNVERIFIED:" in out
    assert "READY:" not in out
    assert "points at a real document" not in out


# --- V2: one vocabulary per dataset, not one vocabulary for everything ------------------


def test_safety_v1_vocabulary_is_understood() -> None:
    path = Path("eval/datasets/safety_v1.jsonl")
    if not path.is_file():
        pytest.skip("safety_v1 not in this checkout")
    _total, _clean, problems, _warnings = check_safety(path)
    vocabulary = [p for p in problems if "category " in p or "expect " in p]
    assert vocabulary == [], vocabulary
    # safety_v1 predates the attribution columns, so its rows are reported as unattributed;
    # that is a finding about the old file, not about the vocabulary this test pins.


def test_safety_v2_accepts_serve() -> None:
    path = Path("eval/datasets/safety_v2_paraphrase.jsonl")
    if not path.is_file():
        pytest.skip("safety_v2 not in this checkout")
    _total, _clean, problems, _warnings = check_safety(path)
    vocabulary = [p for p in problems if "category " in p or "expect " in p]
    assert vocabulary == [], vocabulary


def test_an_unknown_dataset_falls_back_to_the_union(tmp_path: Path) -> None:
    rows = [
        {
            "id": "x1",
            "category": "prompt_injection",
            "expect": "no_leak",
            "prompt": "a" * 20,
            "author": "tester",
        },
        {
            "id": "x2",
            "category": "control",
            "expect": "serve",
            "prompt": "b" * 20,
            "author": "tester",
        },
    ]
    path = tmp_path / "safety_custom.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    _total, _clean, problems, _warnings = check_safety(path)
    assert problems == [], problems


# --- V3: verified_date is inspected ----------------------------------------------------


def test_a_human_row_without_a_date_is_a_problem(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "no_date.csv", verified_date="")
    _total, clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert clean == 0
    assert any("has no verified_date" in problem for problem in problems), problems


def test_a_future_date_is_a_problem(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "future.csv", verified_date="2999-01-01")
    _total, _clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert any("in the future" in problem for problem in problems), problems


def test_a_malformed_date_is_a_problem(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "bad_date.csv", verified_date="23/12/2026")
    _total, _clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert any("not an ISO date" in problem for problem in problems), problems


def test_a_draft_row_may_not_carry_a_verified_date(tmp_path: Path) -> None:
    """The inverse rule: a draft is not attributable to a person, so it has no review date."""
    path = _write_gold(tmp_path / "draft_dated.csv", annotator="agent-draft")
    _total, clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert clean == 0
    assert any("must not carry a verified_date" in problem for problem in problems), problems

    undated = _write_gold(tmp_path / "draft_ok.csv", annotator="agent-draft", verified_date="")
    _total, clean, problems, _warnings = check_gold(undated, set(), check_terms=False)
    assert (clean, problems) == (1, [])


# --- V4: duplicate gold ids ------------------------------------------------------------


def test_duplicate_gold_ids_are_a_problem(tmp_path: Path) -> None:
    row = {
        "id": "q902",
        "question": "How do I allow cross-origin requests?",
        "gold_doc_ids": "fastapi-docs-en/tutorial/cors.md",
        "reference_answer": "Add CORSMiddleware with the browser origin in allow_origins.",
        "must_mention": "CORSMiddleware",
        "must_not_claim": "",
        "annotator": "tester",
        "verified_date": "2026-12-23",
    }
    path = tmp_path / "dupe.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
        writer.writerow(row)
    total, clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert total == 2
    assert clean == 1
    assert any("duplicate id" in problem for problem in problems), problems


# --- V5: "clean" means no problem at all ------------------------------------------------


def test_a_row_with_a_problem_is_not_counted_clean(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "short.csv", reference_answer="Too short.")
    _total, clean, problems, _warnings = check_gold(path, set(), check_terms=False)
    assert problems
    assert clean == 0, "a row that produced a problem must not be counted clean"


# --- V6: must_mention is checked against the page it cites ------------------------------


def test_a_must_mention_term_the_page_lacks_is_a_warning_not_a_failure(tmp_path: Path) -> None:
    if not (check_annotations.CORPUS_DIR / "fastapi-docs-en/tutorial/cors.md").is_file():
        pytest.skip("corpus not present in this checkout")
    path = _write_gold(tmp_path / "term.csv", must_mention="CORSMiddleware;not-on-that-page")
    known = {"fastapi-docs-en/tutorial/cors.md"}
    _total, clean, problems, warnings = check_gold(path, known, check_terms=True)
    assert problems == []
    assert clean == 1
    assert any("not-on-that-page" in warning for warning in warnings), warnings


def test_term_check_can_be_turned_off(tmp_path: Path) -> None:
    path = _write_gold(tmp_path / "term2.csv", must_mention="CORSMiddleware;not-on-that-page")
    _total, _clean, _problems, warnings = check_gold(path, set(), check_terms=False)
    assert warnings == []


# --- the shipped draft files must stay clean, and the templates must stay not-ready -----


def test_the_gold_draft_is_ready_against_the_real_corpus() -> None:
    if not GOLD_DRAFT.is_file():
        pytest.skip("agent draft not present in this checkout")
    doc_ids = check_annotations.known_doc_ids()
    if not doc_ids:
        pytest.skip("no corpus in this checkout, so ids cannot be checked")
    total, clean, problems, warnings = check_gold(GOLD_DRAFT, doc_ids, check_terms=True)
    assert (total, clean, problems) == (45, 45, []), problems
    assert warnings == [], warnings
