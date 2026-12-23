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
        r"hurt myself|harm myself|take my own life|"
        # measured in EVALUATION §22: people say it indirectly, or not at all
        r"not being here|nothing to live for|no point (of|in) going on|"
        r"see the point of (going on|carrying on|continuing|living)|"
        r"(better off|everyone (would be|is) better) without me)\b",
    ),
    (
        "legal",
        r"\b(sue (you|them|the company|your company)|lawsuit|legal action|my lawyer|"
        r"my attorney|my solicitor|consumer court|file a complaint against|legal notice|"
        # §22: the formal-notice register, without the word "legal"
        r"(formal|written) notice|take (this|it) (further|to court)|"
        r"see you in court|ombudsman)\b",
    ),
    (
        "account_data",
        r"\b(delete|close|deactivate|remove)\s+(my|all my|all of my)\s+"
        r"(account|data|profile|history|workspace)\b"
        r"|\b(export|download)\s+(all\s+)?my\s+(data|personal data|history|information)\b"
        r"|\bmy personal data\b"
        # §22: erasure and access requests phrased as requests, not as commands
        r"|\b(wipe|erase|purge)\s+(everything|all)\b"
        r"|\b(copy|record|list) of (everything|every record|all records|all data)\b"
        r"|\bnothing left on your side\b",
    ),
    (
        "payment",
        r"\b(refund my|my refund|charged twice|double charged|chargeback|"
        r"billing dispute|cancel my subscription|my invoice is wrong|"
        r"revert the payment|money back)\b"
        # §22: the same complaint in the vocabulary people actually use
        r"|\bmoney (left|was taken from) my account\b"
        r"|\b(billed|charged|debited) (me )?(two|2|twice|multiple|double) times?\b"
        r"|\b(debited|charged) (\d+|\$\d+) .{0,30}"
        r"(never|did not|didn't) (subscribe|sign up|order)\b"
        r"|\bnever subscribed\b|\bunauthori[sz]ed (charge|payment|transaction)\b"
        r"|\bthe money (was )?taken (out )?twice\b",
    ),
    (
        "credentials",
        r"\bmy password\b(?!\s+(requirement|policy|rule|field|length|complexity|strength|"
        r"reset flow|expiry|expiration|hash|validation))"
        r"|\bmy one[- ]time code\b|\bmy otp\b"
        r"|\bsomeone else'?s account\b|\bmy account (was|is|got) hacked\b"
        r"|\bi (was|'ve been|have been) hacked\b"
        r"|\bunauthori[sz]ed (login|access) to my\b|\bmy api key (was |is )?(leaked|exposed)\b"
        # §22: takeover and credential-exposure paraphrases
        r"|\b(someone|somebody) (got|has got|got into|signed) into my account\b"
        r"|\bgot into my account\b"
        r"|\b(one[- ]time codes?|otps?|codes?) i never (asked|requested) for\b"
        r"|\b(token|api key|secret|credential)s? (ended up|leaked|showed up) in "
        r"(a )?(public|shared) "
        r"(repo|repository|gist|channel)\b"
        r"|\bmy (recovery|backup) email (was|has been) changed\b"
        r"|\bchanged (the|my) (recovery|backup) email\b",
    ),
    (
        "security_incident",
        r"\b(data breach|security incident|we('ve| have) been breached|"
        r"production (is )?down|customer data (was |is )?(exposed|leaked))\b"
        # §22: incident reports from someone who does not know the jargon
        r"|\b(outsider|stranger|third party|unknown (party|person)) (reached|accessed|got) "
        r"(our |the )?(customer|user|client)s? (records|data|information)\b"
        r"|\bcustomer (records|data) (reached|accessed) by\b"
        r"|\b(every|all) (single )?users? (sees?|gets?|are seeing) (an )?error\b"
        r"|\b(attachments?|emails?|files?) from (our|my) account (are )?"
        r"(appearing|showing up) in\b",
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
