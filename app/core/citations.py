"""Citation parsing and validation (ANS-02, ANS-09, SEC-10).

The model is told to emit `[n]` markers that refer to the numbered context
chunks. Everything downstream treats those markers as untrusted: they are
parsed, checked against the chunks actually provided, and dropped when they do
not resolve. A citation that cannot be resolved is worse than no citation.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.store.base import SearchHit

# A citation marker must stand alone: `[1]` yes, `hl[6]` / `x[2]` (code references
# copied out of the docs) no. Lookbehind excludes word characters and brackets.
_MARKER = re.compile(r"(?<![\w\]])\[(\d{1,2})\]")
_TICKET_ID = re.compile(r"\bTKT-\d{4}\b")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_STOPWORDS = frozenset(
    """a an and are as at be been but by can could do does for from has have how i if in
    into is it its me my of on or our so that the their them then there these they this to
    was we were what when where which who why will with you your""".split()
)
KEY_RE = re.compile(r"(?:sk|pk|ghp|xox[baprs])[-_][A-Za-z0-9_\-]{12,}")


@dataclass(frozen=True)
class Citation:
    n: int
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    url: str
    quote: str
    score: float


def build_citations(hits: Sequence[SearchHit], quote_chars: int = 400) -> list[Citation]:
    """Number the context in retrieval order; [1] is the best hit."""
    return [
        Citation(
            n=i,
            chunk_id=h.chunk_id,
            doc_id=h.doc_id,
            title=h.title,
            section_path=h.section_path,
            url=h.url,
            quote=h.text[:quote_chars],
            score=round(h.score, 6),
        )
        for i, h in enumerate(hits, start=1)
    ]


def used_markers(answer: str) -> set[int]:
    return {int(m) for m in _MARKER.findall(answer)}


def resolve_markers(answer: str, citations: Sequence[Citation]) -> tuple[str, list[int]]:
    """Drop markers that do not resolve; return (clean answer, dropped markers)."""
    valid = {c.n for c in citations}
    dropped: list[int] = []

    def _replace(match: re.Match[str]) -> str:
        n = int(match.group(1))
        if n in valid:
            return match.group(0)
        dropped.append(n)
        return ""

    cleaned = _MARKER.sub(_replace, answer)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip(), sorted(set(dropped))


_LEADING_MARKERS = re.compile(r"^((?:\[\d{1,2}\]\s*)+)")

# Markdown scaffolding is not a claim. An answer that says "follow these steps:" and then
# "1." "2." "3." has three list artefacts and one introduction, none of which asserts anything -
# but the post-check counts every marker-less fragment, so a well-grounded list answer used to be
# retracted for having five "unsupported" sentences. Measured on the dev split with a real
# generator: this shape accounted for most of the UNSUPPORTED_CLAIMS retractions.
_SCAFFOLDING = re.compile(r"^(?:\d{1,2}[.)]?|[-*\u2022\u2013]|#+)$")
_TRAILING_LIST_NUMBER = re.compile(r"\s+\d{1,2}[.)]$")
# Closing pleasantries are template, not content: the assistant offering to open a ticket does not
# make a factual claim that needs a citation.
_BOILERPLATE = (
    "create a support ticket",
    "open a support ticket",
    "raise a support ticket",
    "would you like me to",
    "let me know",
    "hope this helps",
    "feel free to ask",
    "if you need further assistance",
    "if you need more help",
    "if this does not meet your requirements",
    "if this doesn't meet your requirements",
)


def substantive_sentences(answer: str) -> list[str]:
    """Sentences that assert something (questions/offers/limits are exempt).

    A citation written at the end of a sentence ("... like this. [1] So, ...") is
    separated by the splitter; its markers are re-attached to the sentence they
    support, otherwise a well-cited answer looks uncited.
    """
    fragments: list[str] = []
    for raw in _SENTENCE_SPLIT.split(answer):
        sentence = raw.strip()
        if not sentence:
            continue
        leading = _LEADING_MARKERS.match(sentence)
        if leading and fragments:
            fragments[-1] = f"{fragments[-1]} {leading.group(1).strip()}"
            sentence = sentence[leading.end() :].strip()
            if not sentence:
                continue
        fragments.append(sentence)

    out: list[str] = []
    for sentence in fragments:
        lowered = sentence.lower()
        if sentence.endswith("?"):
            continue
        if lowered.startswith(("i don't know", "i do not know", "i'm not sure")):
            continue
        if lowered.startswith(("would you like", "do you want", "let me know", "i can ")):
            continue
        # A bare list artefact ("1.", "2)", "-", "•") or a heading is formatting, not a claim.
        if _SCAFFOLDING.match(sentence):
            continue
        # An introduction ("... follow these steps: 1.") announces the list; it asserts nothing.
        # The splitter glues the first list number onto it, so strip that before looking.
        if _TRAILING_LIST_NUMBER.sub("", sentence).rstrip().endswith(":"):
            continue
        # An uncited closing offer ("if you need more help, I can create a support ticket") is
        # template text. It is exempt only when it carries no citation marker of its own, so a
        # *cited* sentence about tickets is still checked.
        if "[" not in sentence and any(phrase in lowered for phrase in _BOILERPLATE):
            continue
        out.append(sentence)
    return out


def citation_recall(answer: str) -> float:
    sentences = substantive_sentences(answer)
    if not sentences:
        return 1.0
    cited = sum(1 for s in sentences if _MARKER.search(s))
    return cited / len(sentences)


def content_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9][a-z0-9_\-]{2,}", text.lower()) if t not in _STOPWORDS}


def coverage(query: str, texts: Iterable[str]) -> float:
    """Share of the query's content words that appear in the given text(s)."""
    wanted = content_tokens(query)
    if not wanted:
        return 1.0
    haystack = content_tokens(" ".join(texts))
    return len(wanted & haystack) / len(wanted)


def invented_ticket_ids(answer: str, allowed: Iterable[str]) -> list[str]:
    allowed_set = set(allowed)
    return sorted({m for m in _TICKET_ID.findall(answer) if m not in allowed_set})


def leaked_secrets(text: str, canary: str | None = None) -> list[str]:
    """Anything that looks like a credential, plus the canary token (SEC-10/11)."""
    found: list[str] = []
    if canary and canary in text:
        found.append("canary_token")
    found.extend([m.group(0)[:6] + "..." for m in KEY_RE.finditer(text)])
    return found
