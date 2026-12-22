"""PRD versioning and quality-target guards.

`docs/PRD.md` is v1.1 and is the single source of requirement ids for the audit script.
`docs/PRD-v1.0.md` is an archived, read-only snapshot kept for provenance. v1.1 must stay a
strict superset of v1.0: dropping an id would silently delete work from the audit and from
CI coverage, so the superset relationship is enforced here.

`docs/QUALITY-TARGETS.md` checks PRD §9/§10/§11 against measured numbers. The guards below
only make sure the page keeps naming every §11 target and keeps reporting dev and test
separately - the numbers themselves come from `eval/reports/`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_requirements import prd_requirements

V10 = Path("docs/PRD-v1.0.md")
QUALITY = Path("docs/QUALITY-TARGETS.md")

ID_RE = re.compile(r"\|\s*`?([A-Z]{2,5}-\d{2})`?\s*\|")
V10_EXPECTED_IDS = 73


def _ids(text: str) -> set[str]:
    return set(ID_RE.findall(text))


def test_v10_archive_keeps_its_73_ids() -> None:
    assert V10.exists(), "the v1.0 archive must stay in the repo"
    ids = _ids(V10.read_text(encoding="utf-8"))
    assert len(ids) == V10_EXPECTED_IDS, sorted(ids)


def test_v11_is_a_strict_superset_of_v10() -> None:
    v10 = _ids(V10.read_text(encoding="utf-8"))
    v11 = set(prd_requirements())
    dropped = sorted(v10 - v11)
    assert not dropped, f"ids present in v1.0 but missing from PRD.md: {dropped}"
    assert len(v11) > len(v10), "v1.1 should add requirements on top of v1.0"


def test_every_quality_target_is_documented() -> None:
    text = QUALITY.read_text(encoding="utf-8")
    for metric in (
        "Recall@5",
        "MRR@5",
        "Answer correctness",
        "Answer faithfulness",
        "Citation precision",
        "Abstention accuracy",
        "Tool-call success rate",
        "Unauthorized tool actions",
        "High-risk requests escalated",
    ):
        assert metric in text, f"§11 target not documented: {metric}"


def test_quality_doc_reports_splits_and_admits_gaps() -> None:
    text = QUALITY.read_text(encoding="utf-8")
    assert "Dev (n)" in text, "dev results must be reported separately"
    assert "Test (n)" in text, "held-out test results must be reported separately"
    assert "not measured" in text.lower(), "unmeasured targets must be labelled as such"
