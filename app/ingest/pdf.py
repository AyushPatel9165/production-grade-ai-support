"""PDF text extraction for ingestion (KB-02, KB-05).

`pypdf` is an optional dependency (the `docs` extra) because the default corpus is
Markdown and CI should not pay for a parser it never exercises. That makes two behaviours
mandatory here:

1. **A clear failure when the parser is missing.** "PDF support" that raises
   `ModuleNotFoundError` from inside a chunker is not support; the operator gets one
   actionable line instead.
2. **Page numbers preserved.** KB-05 requires "section, page or location" metadata, so each
   page becomes its own `## Page N` section. Without that a citation can point at a
   paragraph in a 300-page manual with no way to find it.

The extracted text is normalised (form feeds dropped, trailing spaces stripped) so the
content hash of an unchanged PDF is stable - ingestion idempotency (KB-07) depends on it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

__all__ = ["PdfPage", "PdfSupportMissing", "available", "extract_pages", "pdf_to_markdown"]

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_TRAILING_SPACE = re.compile(r"[ \t]+\n")


class PdfSupportMissing(RuntimeError):
    """Raised when a PDF is ingested but the optional parser is not installed."""


@dataclass(frozen=True)
class PdfPage:
    number: int
    text: str

    @property
    def chars(self) -> int:
        return len(self.text)


def available() -> bool:
    """Is the optional PDF parser importable right now?"""
    try:
        import pypdf  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


def _reader_class() -> type:
    try:
        from pypdf import PdfReader
    except ModuleNotFoundError as exc:  # pragma: no cover - exercised via monkeypatch
        raise PdfSupportMissing(
            "PDF ingestion needs the optional parser: pip install '.[docs]' "
            "(or `pip install pypdf`). Markdown corpora do not need it."
        ) from exc
    return PdfReader


def _normalise(text: str) -> str:
    """Make extracted text deterministic: NFC, no hyphen breaks, no trailing spaces."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _TRAILING_SPACE.sub("\n", text)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


def extract_pages(path: Path) -> list[PdfPage]:
    """Extract text page by page. Page numbers are 1-based, like every PDF viewer."""
    reader_class = _reader_class()
    reader = reader_class(str(path))
    pages: list[PdfPage] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # a single unparsable page must not lose the document
            text = ""
        pages.append(PdfPage(number=index, text=_normalise(text)))
    return pages


def pdf_to_markdown(path: Path, title: str | None = None) -> str:
    """Render a PDF as Markdown with one `## Page N` section per page.

    Empty pages are dropped rather than emitted as blank sections: a blank section would
    still become a retrieval candidate, and a citation pointing at an empty page is worse
    than no citation.
    """
    heading = title or path.stem.replace("_", " ").replace("-", " ").strip()
    lines = [f"# {heading}", ""]
    for page in extract_pages(path):
        if not page.text:
            continue
        lines += [f"## Page {page.number}", "", page.text, ""]
    return "\n".join(lines).strip() + "\n"
