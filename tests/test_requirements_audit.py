"""The requirements audit must not drift away from the PRD (EVAL-16, MVP-AC-24).

`docs/REQUIREMENTS-AUDIT.md` is generated from `docs/PRD.md`, and the two are checked
against each other here. Without this, adding a requirement to the PRD would silently
lower the completion percentage - the exact failure mode the audit exists to prevent.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_requirements import (
    BLOCKED,
    DONE,
    MISSING,
    OOS,
    PARTIAL,
    STATUS,
    check,
    prd_requirements,
    summarise,
)


def test_audit_matches_the_prd_exactly() -> None:
    assert check() == [], "\n".join(check())


def test_every_prd_requirement_has_a_status() -> None:
    prd = prd_requirements()
    assert len(prd) >= 150, f"only parsed {len(prd)} requirements out of the PRD"
    assert set(prd) == set(STATUS)


def test_no_requirement_claims_a_status_without_evidence() -> None:
    for req_id, (status, evidence, _note) in STATUS.items():
        if status in {DONE, PARTIAL, BLOCKED}:
            assert evidence and evidence != "-", f"{req_id} claims {status} with no artifact"


def test_completion_is_reported_and_not_inflated() -> None:
    summary = summarise(prd_requirements())
    # Sanity bounds: if a refactor silently reclassified everything as DONE, this fails.
    assert 0.0 < float(summary["weighted_pct"]) < 100.0
    assert int(summary["p0_done"]) <= int(summary["p0_total"])
    statuses = {STATUS[i][0] for i in prd_requirements()}
    assert MISSING in statuses, "an audit with no MISSING items is probably lying"
    assert OOS in statuses


def test_generated_document_is_committed_and_current() -> None:
    """Regenerate in memory and compare: a stale markdown file is a bug."""
    from scripts.audit_requirements import OUT, render

    assert OUT.is_file(), "docs/REQUIREMENTS-AUDIT.md is missing"
    requirements = prd_requirements()
    expected = render(requirements, summarise(requirements))
    assert OUT.read_text(encoding="utf-8") == expected, (
        "docs/REQUIREMENTS-AUDIT.md is stale - run `python scripts/audit_requirements.py`"
    )
