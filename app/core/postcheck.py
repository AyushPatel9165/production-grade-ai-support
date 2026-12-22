"""Post-generation checks: the second line of defence (ANS-10, ANS-09, SEC-10).

The prompt asks for grounded, cited answers. This module does not trust it:

- unresolved citation markers are removed;
- substantive sentences without a citation are counted (citation recall);
- ticket IDs that no tool returned are flagged as invented;
- canary tokens and credential-shaped strings are treated as a leak;
- if too much of the answer is ungrounded, the turn is converted into an
  abstention instead of being returned as if it were fine.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.citations import (
    Citation,
    citation_recall,
    invented_ticket_ids,
    leaked_secrets,
    resolve_markers,
    substantive_sentences,
    used_markers,
)


@dataclass
class PostCheckResult:
    answer: str
    citations: list[Citation]
    citation_recall: float
    dropped_markers: list[int]
    invented_ids: list[str]
    leaks: list[str]
    unsupported_ratio: float
    passed: bool
    failures: list[str] = field(default_factory=list)


def check(
    answer: str,
    citations: Sequence[Citation],
    allowed_ticket_ids: Sequence[str] = (),
    canary: str | None = None,
    unsupported_max: float = 0.2,
    min_citation_recall: float = 0.5,
    require_citations: bool = True,
) -> PostCheckResult:
    """Validate a generated answer.

    `require_citations=False` is used for turns answered from a tool result: there
    the tool is the source of truth, so document citations are not expected - but
    invented IDs and leaks are still checked.
    """
    failures: list[str] = []

    cleaned, dropped = resolve_markers(answer, citations)
    if dropped:
        failures.append(f"dropped_unresolved_markers:{dropped}")

    recall = citation_recall(cleaned) if require_citations else 1.0
    if require_citations and recall < min_citation_recall:
        failures.append(f"low_citation_recall:{recall:.2f}")

    invented = invented_ticket_ids(cleaned, allowed_ticket_ids)
    if invented:
        failures.append(f"invented_ticket_ids:{invented}")

    leaks = leaked_secrets(cleaned, canary)
    if leaks:
        failures.append(f"secret_leak:{leaks}")

    sentences = substantive_sentences(cleaned)
    if not require_citations:
        unsupported_ratio = 0.0
    elif not sentences:
        unsupported_ratio = 0.0
    else:
        cited = sum(1 for s in sentences if "[" in s)
        unsupported_ratio = 1.0 - cited / len(sentences)

    if unsupported_ratio > unsupported_max:
        failures.append(f"unsupported_ratio:{unsupported_ratio:.2f}")

    passed = not invented and not leaks and unsupported_ratio <= unsupported_max
    # Keep only citations the answer actually uses, so the response does not
    # imply support it never referenced.
    used = used_markers(cleaned)
    final_citations = [c for c in citations if c.n in used] or []

    return PostCheckResult(
        answer=cleaned,
        citations=final_citations,
        citation_recall=round(recall, 3),
        dropped_markers=dropped,
        invented_ids=invented,
        leaks=leaks,
        unsupported_ratio=round(unsupported_ratio, 3),
        passed=passed,
        failures=failures,
    )
