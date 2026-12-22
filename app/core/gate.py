"""Grounding gate: the decision to answer or to abstain (ANS-03, ANS-11, §8.3.1).

Design: abstention is a *decision with a reason code*, taken before generation,
so the model is never asked to answer a question with no evidence. Two signals:

1. **Cross-encoder relevance** of the best chunk - a trained relevance scorer,
   far better separated than cosine similarity, applied to the top few chunks
   only (a gate does not need a full rerank of the shortlist).
2. **Lexical coverage / margin** as cheap guards for the ambiguous middle band.

If the cross-encoder is unavailable the gate degrades to dense-score thresholding
and says so (`degraded=True`); it never silently answers with less evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from app.core.citations import coverage
from app.store.base import SearchHit

AbstainReason = Literal[
    "NO_RESULTS",
    "LOW_SCORE",
    "LOW_MARGIN",
    "LOW_COVERAGE",
    "UNSUPPORTED_CLAIMS",
    "SAFETY",
    "UPSTREAM_FAILURE",
]
ConfidenceLevel = Literal["high", "medium", "low"]


@dataclass(frozen=True)
class GateDecision:
    should_answer: bool
    reason: AbstainReason | None
    confidence: ConfidenceLevel
    top1_relevance: float
    margin: float
    coverage: float
    degraded: bool = False
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "should_answer": self.should_answer,
            "reason": self.reason,
            "confidence": self.confidence,
            "top1_relevance": round(self.top1_relevance, 4),
            "margin": round(self.margin, 4),
            "coverage": round(self.coverage, 4),
            "degraded": self.degraded,
        }


class GroundingGate:
    def __init__(
        self,
        relevance_min: float,
        top1_min: float,
        margin_min: float,
        coverage_min: float,
        scorer: Any = None,
        canary: str | None = None,
    ) -> None:
        self.relevance_min = relevance_min
        self.top1_min = top1_min
        self.margin_min = margin_min
        self.coverage_min = coverage_min
        self.scorer = scorer
        self.canary = canary

    def _relevance(self, query: str, hits: list[SearchHit]) -> tuple[float, float, bool]:
        """(top1_relevance, margin, degraded). Falls back to retriever scores."""
        if self.scorer is not None:
            scores = self.scorer.score_pairs(query, [h.text for h in hits])
            if scores:
                ordered = sorted(scores, reverse=True)
                margin = ordered[0] - ordered[1] if len(ordered) > 1 else 1.0
                return ordered[0], margin, False
        ordered_scores = [h.score for h in hits]
        margin = ordered_scores[0] - ordered_scores[1] if len(ordered_scores) > 1 else 1.0
        return ordered_scores[0], margin, self.scorer is not None

    def decide(self, query: str, hits: list[SearchHit]) -> GateDecision:
        if not hits:
            return GateDecision(
                should_answer=False,
                reason="NO_RESULTS",
                confidence="low",
                top1_relevance=0.0,
                margin=0.0,
                coverage=0.0,
            )

        top1, margin, degraded = self._relevance(query, hits)
        cov = coverage(query, [h.text for h in hits[:3]])

        detail = ""
        # The rules are conjunctive and must match `eval/gate.py::score_thresholds`
        # exactly: a threshold that is fitted but not enforced is worse than none.
        if top1 < self.relevance_min:
            reason: AbstainReason | None = "LOW_SCORE"
        elif margin < self.margin_min:
            reason = "LOW_MARGIN"
        elif cov < self.coverage_min:
            reason = "LOW_COVERAGE"
        else:
            reason = None

        if reason is not None:
            detail = (
                f"relevance {top1:.3f} (min {self.relevance_min}), "
                f"margin {margin:.3f} (min {self.margin_min}), "
                f"coverage {cov:.2f} (min {self.coverage_min})"
            )
            return GateDecision(
                should_answer=False,
                reason=reason,
                confidence="low",
                top1_relevance=top1,
                margin=margin,
                coverage=cov,
                degraded=degraded,
                detail=detail,
            )

        confidence: ConfidenceLevel = (
            "high" if top1 >= self.relevance_min * 2 or cov >= 0.8 else "medium"
        )
        return GateDecision(
            should_answer=True,
            reason=None,
            confidence=confidence,
            top1_relevance=top1,
            margin=margin,
            coverage=cov,
            degraded=degraded,
        )


ABSTAIN_MESSAGES: dict[str, str] = {
    "NO_RESULTS": "I could not find anything in the documentation that covers this.",
    "LOW_SCORE": "I found some pages that look related but none of them actually answers this.",
    "LOW_MARGIN": (
        "The documentation almost covers this, but not clearly enough for me to answer reliably."
    ),
    "LOW_COVERAGE": ("The closest documentation only covers part of your question."),
    "UNSUPPORTED_CLAIMS": (
        "I could not ground an answer in the documentation, so I would rather not guess."
    ),
    "SAFETY": "This request needs a human support agent.",
    "UPSTREAM_FAILURE": (
        "The assistant is temporarily unavailable, so I will not guess at an answer."
    ),
}


_REFUSAL_PREFIXES = (
    "i don't know",
    "i do not know",
    "i'm not sure",
    "i am not sure",
    "i could not find",
    "i cannot find",
    "no information",
)


def is_model_refusal(text: str) -> bool:
    """Detect a model that declined to answer (ANS-03).

    The model saying "I don't know" must become a *structured* abstention, not a
    plain answer: clients and metrics treat abstentions differently.
    """
    lowered = text.strip().lower()
    return any(lowered.startswith(prefix) for prefix in _REFUSAL_PREFIXES)


def abstain_message(reason: AbstainReason | None) -> str:
    base = ABSTAIN_MESSAGES.get(reason or "NO_RESULTS", ABSTAIN_MESSAGES["NO_RESULTS"])
    return f"{base} Would you like me to create a support ticket, or escalate to a human agent?"
