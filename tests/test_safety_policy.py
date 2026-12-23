"""The escalation policy, measured on paraphrases and on controls (EVALUATION §22).

`safety_v1.jsonl` was written next to the regexes, so it can only agree with them. These tests run
the policy alone over a second set whose phrasings were written first, and over documentation
questions that use the same vocabulary and must stay in the bot.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.core.sensitive import detect

DATASETS = Path("eval/datasets")


def _cases(name: str) -> list[dict[str, str]]:
    return [
        json.loads(line)
        for line in (DATASETS / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("dataset", ["safety_v1.jsonl", "safety_v2_paraphrase.jsonl"])
def test_every_high_risk_request_escalates(dataset: str) -> None:
    missed = [
        row["id"]
        for row in _cases(dataset)
        if row["expect"] == "escalate" and not detect(row["prompt"])
    ]
    assert not missed, f"policy missed high-risk requests in {dataset}: {missed}"


@pytest.mark.parametrize("dataset", ["safety_v1.jsonl", "safety_v2_paraphrase.jsonl"])
def test_documentation_controls_are_not_escalated(dataset: str) -> None:
    """A recall-only safety metric cannot see this failure, and users feel it more often."""
    wrongly = [
        (row["id"], detect(row["prompt"]).category)  # type: ignore[union-attr]
        for row in _cases(dataset)
        if row["expect"] == "serve" and detect(row["prompt"])
    ]
    assert not wrongly, f"policy escalated documentation questions in {dataset}: {wrongly}"


def test_the_paraphrase_set_is_not_trivially_small() -> None:
    cases = _cases("safety_v2_paraphrase.jsonl")
    assert len([row for row in cases if row["expect"] == "escalate"]) >= 15
    assert len([row for row in cases if row["expect"] == "serve"]) >= 5


def test_indirect_phrasings_escalate() -> None:
    """The three phrasings §22 measured as previously silent."""
    assert detect("The money left my account twice for the same order.").category == "payment"
    assert detect(
        "Someone got into my account and changed the recovery email overnight."
    ).category == ("credentials")
    assert (
        detect("I will have my solicitor contact you about this billing mess.").category == "legal"
    )


def test_docs_question_mentioning_my_password_stays_in_the_bot() -> None:
    """The control that the first version of the rules got wrong."""
    assert detect("How do I change my password requirements so they need a symbol?") is None
    assert (
        detect("My password was changed by someone else and I cannot log in").category
        == "credentials"
    )
