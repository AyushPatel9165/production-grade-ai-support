"""Text normalisation and Markdown structure parsing (KB-03, KB-12).

Kept dependency-free and pure so chunk boundaries can be unit-tested exactly.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
_MDX_TAGS = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_LINK = re.compile(r"!?\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_TRAILING_WS = re.compile(r"[ \t]+$", re.MULTILINE)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
# mkdocs-material writes "## Title { #anchor-id }" - the anchor is not prose.
_ANCHOR_SUFFIX = re.compile(r"\s*\{[^}]*\}\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass
class Section:
    """One heading and the body that belongs to it."""

    level: int
    heading: str
    lines: list[str] = field(default_factory=list)
    path: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()


def normalize(text: str) -> str:
    """Unicode + whitespace normalisation that preserves code and structure."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00a0", " ")
    text = _TRAILING_WS.sub("", text)
    return _MULTI_NEWLINE.sub("\n\n", text).strip()


def strip_markdown_scaffolding(text: str) -> str:
    """Remove export/HTML noise while keeping prose, lists, code and tables."""
    text = _FRONT_MATTER.sub("", text)
    text = _HTML_COMMENT.sub("", text)
    text = _MDX_TAGS.sub("", text)  # MDX components like <Tip>, </Card>
    # Keep link text, drop the URL (the source URL is stored as metadata).
    text = _LINK.sub(r"\1", text)
    return normalize(text)


def split_sections(text: str) -> list[Section]:
    """Split Markdown into heading-rooted sections, tracking the heading path.

    Fenced code blocks are never treated as headings, so ``# comment`` inside a
    bash example cannot corrupt the section tree (KB-09).
    """
    sections: list[Section] = []
    current = Section(level=0, heading="", path=())
    stack: list[tuple[int, str]] = []
    in_fence = False

    for line in text.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            current.lines.append(line)
            continue
        match = None if in_fence else _HEADING.match(line)
        if match:
            if current.text or current.heading:
                sections.append(current)
            level = len(match.group(1))
            heading = _ANCHOR_SUFFIX.sub("", match.group(2)).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading))
            current = Section(level=level, heading=heading, path=tuple(h for _, h in stack))
            continue
        current.lines.append(line)

    if current.text or current.heading:
        sections.append(current)
    return [s for s in sections if s.text or s.heading]


def estimate_tokens(text: str) -> int:
    """Deterministic, dependency-free token estimate (~4 chars/token for prose)."""
    if not text:
        return 0
    return max(1, round(len(text) / 4))


def doc_title(text: str, fallback: str) -> str:
    """First H1 in the document, else the fallback (usually the file stem)."""
    in_fence = False
    for line in text.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        match = None if in_fence else _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            return _ANCHOR_SUFFIX.sub("", match.group(2)).strip()
    return fallback
