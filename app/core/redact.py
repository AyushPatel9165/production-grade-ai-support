"""Output-side redaction (SEC-11).

The system prompt tells the model not to repeat secrets, and a test checks it. That is a
*behaviour* guarantee, and behaviour drifts. This module is the belt to that braces: before
an answer leaves the service, anything shaped like a credential or personal contact detail
is masked, and the fact that it happened is reported instead of hidden.

Deliberate choices:

* **Shape, not meaning.** No attempt to decide whether a token is "really" a key. If it
  looks like one, it is masked - the cost of over-masking a docstring is small, the cost of
  leaking a live key in a support transcript is not.
* **Masked, not removed.** `sk-…4f2a` keeps the answer readable and gives support a way to
  correlate without holding the secret.
* **Reported.** `redact()` returns what it masked so the response can say
  `redactions: ["api_key"]`, which is observable and testable.
* **Cheap.** Pure regexes, no network, no dependencies, safe to call on every answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Ordered: the credential patterns run before the generic hex one so the report says
# "provider_token" rather than "hex_blob".
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("google_key", re.compile(r"\bAQ\.[A-Za-z0-9_\-]{20,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "private_key_block",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    ),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    (
        "phone",
        re.compile(
            r"(?<![\w.])(?:\+\d{1,3}[\s\-]?)?(?:\(\d{2,4}\)[\s\-]?)?\d{3,5}[\s\-]\d{3,5}(?:[\s\-]\d{2,5})?(?![\w.])"
        ),
    ),
    ("hex_secret", re.compile(r"\b[a-f0-9]{32,}\b")),
    ("bearer_header", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}")),
    ("password_field", re.compile(r"(?i)\b(?:password|passwd|secret|token)\s*[:=]\s*\S{6,}")),
]

# Emails inside a code sample are documentation, not a leak, and the corpus is full of
# example addresses. Only mask them when they are not obviously placeholders.
_PLACEHOLDER = re.compile(r"(?i)(example\.(com|org|net)|user@|name@|test@|your[-_]?email)")


@dataclass
class Redaction:
    text: str
    kinds: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.kinds)


def _mask(match: re.Match[str]) -> str:
    value = match.group(0)
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:3]}…{value[-4:]}"


def redact(text: str) -> Redaction:
    """Mask credential-shaped and contact-shaped strings. Order-stable and idempotent."""
    if not text:
        return Redaction(text=text)
    kinds: list[str] = []
    output = text
    for kind, pattern in _PATTERNS:

        def _replace(match: re.Match[str], kind: str = kind) -> str:
            if kind == "email" and _PLACEHOLDER.search(match.group(0)):
                return match.group(0)
            kinds.append(kind)
            return _mask(match)

        output = pattern.sub(_replace, output)
    # stable, de-duplicated order for a deterministic response body
    return Redaction(text=output, kinds=list(dict.fromkeys(kinds)))


def redact_text(text: str) -> str:
    """Convenience wrapper for log lines, where the report is not needed."""
    return redact(text).text
