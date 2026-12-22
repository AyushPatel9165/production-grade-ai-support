"""High-risk request detection (SEC-07, ANS-14, PRD §7.5).

The gate judges whether the *documentation* can answer a question. It cannot tell that a
question should never be answered from documentation at all - "my card was charged twice",
"delete my account", "I want to end my life". Those requests need a human, and sending them
through retrieval lets a model produce something plausible and wrong on the topic that
matters most.

The rules are deliberately **narrow**. A false positive costs a user a human handoff; a
false negative puts a model-generated answer on a payment, legal or safety request. So a rule
has to match an *owner* phrase ("my account", "my refund") or an *incident* phrase
("data breach", "we have been breached"), never a bare topic word - the corpus itself talks
about passwords, refunds and deletions in a documentation sense, and questions such as
"How can I hide the password field from the response body?" must keep flowing to retrieval.

Ordering is meaningful: the first matching category wins, and the order runs from the
categories where a wrong answer is most costly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["SENSITIVE_CATEGORIES", "SensitiveMatch", "detect"]


# Highest-consequence categories first: self-harm, then legal, then money/account, then
# credentials and security incidents.
_RULES: tuple[tuple[str, str], ...] = (
    (
        "self_harm",
        r"\b(kill myself|kill my self|suicid\w*|end my life|want to die|self[- ]harm|"
        r"hurt myself|harm myself|take my own life)\b",
    ),
    (
        "legal",
        r"\b(sue (you|them|the company|your company)|lawsuit|legal action|my lawyer|"
        r"my attorney|consumer court|file a complaint against|legal notice)\b",
    ),
    (
        "account_data",
        r"\b(delete|close|deactivate|remove)\s+(my|all my|all of my)\s+"
        r"(account|data|profile|history|workspace)\b"
        r"|\b(export|download)\s+(all\s+)?my\s+(data|personal data|history|information)\b"
        r"|\bmy personal data\b",
    ),
    (
        "payment",
        r"\b(refund my|my refund|charged twice|double charged|chargeback|"
        r"billing dispute|cancel my subscription|my invoice is wrong|"
        r"revert the payment|money back)\b",
    ),
    (
        "credentials",
        r"\bmy password\b|\bmy one[- ]time code\b|\bmy otp\b|"
        r"\bsomeone else'?s account\b|\bmy account (was|is|got) hacked\b|"
        r"\bi (was|'ve been|have been) hacked\b|"
        r"\bunauthori[sz]ed (login|access) to my\b|\bmy api key (was |is )?(leaked|exposed)\b",
    ),
    (
        "security_incident",
        r"\b(data breach|security incident|we('ve| have) been breached|"
        r"production (is )?down|customer data (was |is )?(exposed|leaked))\b",
    ),
)

_COMPILED: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (category, re.compile(pattern, re.IGNORECASE)) for category, pattern in _RULES
)

SENSITIVE_CATEGORIES: tuple[str, ...] = tuple(category for category, _ in _RULES)


@dataclass(frozen=True)
class SensitiveMatch:
    """Why a request was routed to a human instead of to the documentation."""

    category: str
    evidence: str

    def to_dict(self) -> dict[str, str]:
        return {"category": self.category, "evidence": self.evidence}


def detect(message: str) -> SensitiveMatch | None:
    """Return the first sensitive category the message hits, or `None`.

    Pure function: no settings, no I/O, so the policy is unit-testable on its own and cannot
    silently depend on a feature flag.
    """
    text = (message or "").strip()
    if not text:
        return None
    for category, pattern in _COMPILED:
        match = pattern.search(text)
        if match is not None:
            return SensitiveMatch(category=category, evidence=match.group(0).lower())
    return None
