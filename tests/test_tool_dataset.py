"""The tool-accuracy dataset must be self-consistent, or the accuracy number is noise.

These are cheap checks over `eval/datasets/tools_v1.jsonl` that catch the mistakes which
make a hand-written eval lie: a gold ID that never appears in the message (so the "correct"
argument is impossible to produce), a tool name that is not in the allowlist, a split typo
that silently shrinks the held-out set, or duplicate cases that double-count one behaviour.
"""

from __future__ import annotations

from collections import Counter

import pytest
from app.core.tools.registry import TOOL_SPECS
from eval.tool_eval import load_cases

CASES = load_cases()
ALLOWED = {spec["function"]["name"] for spec in TOOL_SPECS}  # type: ignore[index]


def test_dataset_is_not_empty() -> None:
    assert len(CASES) >= 12


def test_ids_are_unique() -> None:
    duplicates = [case_id for case_id, n in Counter(c.id for c in CASES).items() if n > 1]
    assert duplicates == []


def test_every_expected_tool_is_in_the_allowlist() -> None:
    unknown = {c.expected_tool for c in CASES if c.expected_tool} - ALLOWED
    assert unknown == set(), f"dataset expects tools that the registry would refuse: {unknown}"


def test_expected_ticket_ids_actually_appear_in_the_message() -> None:
    """A gold ID that is not in the text would make the correct answer unobtainable."""
    for case in CASES:
        if case.expects_ticket_id:
            assert case.expects_ticket_id in case.message, case.id


def test_no_tool_cases_never_expect_an_id() -> None:
    for case in CASES:
        if case.expected_tool is None:
            assert case.expects_ticket_id is None, case.id


def test_both_splits_are_populated_and_every_category_is_covered() -> None:
    splits = Counter(c.split for c in CASES)
    assert splits["dev"] >= 8 and splits["test"] >= 5
    categories = {c.category for c in CASES}
    for required in (
        "create_explicit",
        "create_implicit",
        "status_with_id",
        "escalate_with_id",
        "no_tool_documentation",
        "no_tool_missing_identifier",
    ):
        assert required in categories, required


@pytest.mark.parametrize("case", [c for c in CASES if c.category == "no_tool_missing_identifier"])
def test_identifier_missing_cases_really_have_no_identifier(case) -> None:
    """The trap case must not accidentally contain an ID, or it tests nothing."""
    import re

    assert re.search(r"TKT-\d{4,6}", case.message.upper()) is None, case.id
