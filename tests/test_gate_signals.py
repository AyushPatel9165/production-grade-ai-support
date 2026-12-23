"""The gate-ceiling experiment must measure the *shipped* rule, not a lookalike (ANS-11).

`eval/gate_v2.py` exists to answer one question: is the 41%-escalation ceiling a threshold
problem or a signal problem? An experiment like that is only worth its artifact if its "shipped"
baseline is provably the rule the service actually runs - the RET-12 lesson, applied to the gate.

So these tests pin three things: the baseline equals `GroundingGate`'s decision across a grid,
the committed artifacts are internally consistent (and hold no false answers under the shipped
rule), and the dev/test rows the numbers were computed from are disjoint.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.core.gate import GroundingGate
from app.store.base import SearchHit
from eval.dataset import load_dataset
from eval.gate_v2 import SHIPPED

REPORTS = Path("eval/reports")


class _StubScorer:
    """Returns the cross-encoder scores a row already carries, so the grid is exhaustive."""

    def __init__(self, scores: list[float]) -> None:
        self.scores = scores

    def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        return list(self.scores)


def _hit(index: int, text: str = "text") -> SearchHit:
    return SearchHit(
        chunk_id=f"c{index}",
        doc_id=f"d{index}",
        score=1.0 - index / 10,
        rank=index,
        retriever="hybrid",
        text=text,
    )


@pytest.mark.parametrize("top1", [-3.0, -1.0, -0.5, 0.0, 0.5, 2.0, 4.0])
@pytest.mark.parametrize("margin", [0.0, 0.1, 0.25, 0.4, 1.0])
def test_shipped_rule_in_the_experiment_is_the_gate(top1: float, margin: float) -> None:
    """`eval/gate_v2.py::SHIPPED` and `GroundingGate` must agree on every point of the grid.

    If these drift, the experiment's "shipped" row stops describing the product and every
    delta in the artifact becomes meaningless.
    """
    gate = GroundingGate(
        relevance_min=0.0, top1_min=0.0, margin_min=0.25, coverage_min=0.0,
        scorer=_StubScorer([top1, top1 - margin]),
    )  # fmt: skip
    decision = gate.decide("how do I add cors", [_hit(0, "cors middleware"), _hit(1, "other")])
    row = {"top1_5": top1, "margin_5": margin}
    assert decision.should_answer is SHIPPED(row)


@pytest.mark.parametrize("split", ["dev", "test"])
def test_committed_artifacts_agree_with_their_rows(split: str) -> None:
    paths = sorted(REPORTS.glob(f"gate_v2_{split}_*.json"))
    assert paths, f"no committed gate_v2 artifact for the {split} split"
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload["rows"]
        assert payload["split"] == split
        assert rows, f"{path.name} has no rows"

        # the same question set as the eval dataset, so the sample cannot silently shrink
        # older artifacts predate the recorded dataset name; every one of those is v0.3
        expected = len(load_dataset(payload.get("dataset", "retrieval_v0.3.jsonl")).split(split))
        assert len(rows) == expected, f"{path.name}: {len(rows)} rows vs {expected} questions"

        shipped = next(rule for rule in payload["rules"] if rule["rule"] == "shipped")
        recomputed = sum(1 for row in rows if row["answerable"] and SHIPPED(row))
        n_answerable = sum(1 for row in rows if row["answerable"])
        assert shipped["answer_recall"] == round(recomputed / n_answerable, 4)
        # the whole point of the shipped gate: it does not answer questions it cannot support
        assert shipped["false_answers"] == 0

        markdown = path.with_suffix(".md")
        assert markdown.exists(), f"{path.name} has no markdown companion"
        assert "| rule |" in markdown.read_text(encoding="utf-8")


def test_dev_and_test_rows_are_disjoint() -> None:
    """A held-out number computed on dev questions is not held out."""

    def ids(split: str) -> set[str]:
        rows: set[str] = set()
        for path in REPORTS.glob(f"gate_v2_{split}_*.json"):
            rows |= {row["id"] for row in json.loads(path.read_text(encoding="utf-8"))["rows"]}
        return rows

    assert ids("dev") and ids("test")
    assert not ids("dev") & ids("test")


def test_no_candidate_rule_is_enabled_by_default() -> None:
    """The corroboration rule gains are inside noise, so the default gate must stay unchanged.

    dev 0.689 -> 0.733 and held-out 0.590 -> 0.615 is +2 and +1 questions out of 45 and 39:
    with eight rules tried, a gain that size is what chance looks like. The tripwire is the
    configuration itself - switching a default requires changing this test and the doc section
    that explains why it was not switched (docs/EVALUATION.md §17).
    """
    from app.config import Settings

    defaults = Settings.model_fields
    assert defaults["gate_relevance_min"].default == 0.0
    assert defaults["gate_margin_min"].default == 0.25
    assert defaults["gate_coverage_min"].default == 0.0


def test_evaluation_report_sections_are_numbered_uniquely() -> None:
    """Two sections numbered §12 is how a reader ends up quoting the wrong number.

    Found while appending §17: the report had grown two §12s and two §13s, because each new
    section was numbered from the end of the file rather than from the highest heading. Section
    numbers are load-bearing here (the PRD and the audit cite them), so they are now a test.
    """
    import re

    headings = re.findall(
        r"^## (\d+)\. (.+)$",
        Path("docs/EVALUATION.md").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    numbers = [int(number) for number, _ in headings]
    duplicates = {n for n in numbers if numbers.count(n) > 1}
    assert not duplicates, f"duplicate section numbers: {sorted(duplicates)}"
    assert numbers == sorted(numbers), f"sections out of order: {numbers}"


def test_autogen_dataset_is_usable_but_not_a_quality_target() -> None:
    """The machine-written set may rank rules; it may not be mistaken for a human one.

    Every property here is load-bearing for §20: answerable by construction (gold document is the
    chunk's own document), split by document so no document is on both sides, and provenance that
    says `autogen` / `verified: false` so nobody publishes a quality target off it.
    """
    import json

    rows = [
        json.loads(line)
        for line in Path("eval/datasets/retrieval_v0.4_autogen.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert len(rows) >= 250, f"only {len(rows)} questions - the point was n >= 300-ish"
    assert {row["split"] for row in rows} == {"dev", "test"}
    for row in rows:
        assert row["gold_doc_ids"], "a question without a gold document cannot score anything"
        assert row["expected_behavior"] == "answer"
        assert "autogen" in row["author"]
        assert row["verified"] is False

    dev_docs = {row["gold_doc_ids"][0] for row in rows if row["split"] == "dev"}
    test_docs = {row["gold_doc_ids"][0] for row in rows if row["split"] == "test"}
    assert not dev_docs & test_docs, "a document on both sides is not a held-out split"
    assert len(dev_docs) >= 20 and len(test_docs) >= 5

    # it has no unanswerable questions, which is exactly why v0.3 stays the safety dataset
    assert all(not row["question"].endswith("::unanswerable") for row in rows)
