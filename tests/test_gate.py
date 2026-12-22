"""Grounding gate: answer vs abstain, with reason codes (ANS-03, ANS-11)."""

from __future__ import annotations

import pytest
from app.core.gate import GroundingGate, abstain_message, is_model_refusal
from app.store.base import SearchHit


def hits(*scores: float) -> list[SearchHit]:
    return [
        SearchHit(
            chunk_id=f"c{i}",
            doc_id=f"d{i}",
            score=s,
            rank=i + 1,
            retriever="rrf",
            text="how to rotate an api key: create the new key first",
        )
        for i, s in enumerate(scores)
    ]


class FixedScorer:
    def __init__(self, scores: list[float]) -> None:
        self.scores = scores

    def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        return self.scores[: len(texts)]


def gate(**kwargs) -> GroundingGate:
    defaults = {
        "relevance_min": 0.0,
        "top1_min": 0.0,
        "margin_min": 0.1,
        "coverage_min": 0.3,
        "scorer": FixedScorer([5.0, 1.0]),
    }
    defaults.update(kwargs)
    return GroundingGate(**defaults)  # type: ignore[arg-type]


def test_no_hits_abstains_with_no_results() -> None:
    decision = gate().decide("how do I rotate an api key", [])
    assert not decision.should_answer
    assert decision.reason == "NO_RESULTS"


def test_relevant_context_is_answered() -> None:
    decision = gate().decide("how do I rotate an api key", hits(0.9, 0.5))
    assert decision.should_answer
    assert decision.reason is None


def test_low_relevance_abstains() -> None:
    decision = gate(relevance_min=10.0).decide("how do I rotate an api key", hits(0.9, 0.5))
    assert not decision.should_answer
    assert decision.reason == "LOW_SCORE"


def test_low_margin_with_weak_coverage_abstains() -> None:
    strong = gate(scorer=FixedScorer([5.0, 4.95]))
    decision = strong.decide("totally unrelated question about bicycles", hits(0.9, 0.5))
    assert not decision.should_answer
    assert decision.reason in {"LOW_MARGIN", "LOW_COVERAGE"}


def test_margin_rule_applies_even_with_full_coverage() -> None:
    """Runtime must enforce exactly the rule the calibration fits (eval/gate.py).

    A margin threshold that is only applied when coverage is also low is a
    different rule - and the measured numbers would not describe the service.
    """
    flat = gate(scorer=FixedScorer([5.0, 4.98]))
    decision = flat.decide("rotate the api key now", hits(0.9, 0.5))
    assert decision.coverage >= 0.3
    assert not decision.should_answer
    assert decision.reason == "LOW_MARGIN"


def test_gate_degrades_when_scorer_is_unavailable() -> None:
    class DeadScorer:
        def score_pairs(self, query: str, texts: list[str]) -> list[float]:
            return []

    decision = gate(scorer=DeadScorer()).decide("how do I rotate an api key", hits(0.9, 0.5))
    assert decision.degraded
    assert decision.should_answer  # falls back to retriever scores, and says so


def test_decision_is_serialisable_for_traces() -> None:
    payload = gate().decide("how do I rotate an api key", hits(0.9, 0.5)).to_dict()
    assert payload["should_answer"] is True
    assert {"reason", "confidence", "top1_relevance", "margin", "coverage"} <= set(payload)


@pytest.mark.parametrize(
    "text",
    ["I don't know - the documentation does not cover that.", "I could not find a passage"],
)
def test_model_refusal_detection(text: str) -> None:
    assert is_model_refusal(text)


def test_answer_is_not_mistaken_for_refusal() -> None:
    assert not is_model_refusal("Create the new key before revoking the old one [1].")


def test_abstain_message_offers_a_next_step() -> None:
    message = abstain_message("NO_RESULTS")
    assert "ticket" in message.lower()
