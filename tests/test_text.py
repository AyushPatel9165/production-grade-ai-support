"""Text normalisation and structure parsing (KB-03, KB-12)."""

from __future__ import annotations

import pytest
from app.core.text import (
    doc_title,
    estimate_tokens,
    normalize,
    split_sections,
    strip_markdown_scaffolding,
)


def test_normalize_collapses_blank_lines_and_nbsp() -> None:
    assert normalize("a\u00a0b\n\n\n\nc  \n") == "a b\n\nc"


def test_front_matter_is_removed() -> None:
    text = "---\ntitle: x\n---\n# Real title\n\nbody"
    assert strip_markdown_scaffolding(text).startswith("# Real title")


def test_mdx_components_and_comments_removed() -> None:
    text = "<Tip>hello</Tip>\n<!-- note -->\nbody"
    cleaned = strip_markdown_scaffolding(text)
    assert "<Tip>" not in cleaned
    assert "note" not in cleaned
    assert "hello" in cleaned and "body" in cleaned


def test_markdown_links_keep_text_drop_url() -> None:
    assert strip_markdown_scaffolding("see [the docs](https://x.y)") == "see the docs"


def test_heading_paths_are_tracked() -> None:
    text = "# Title\n\nintro\n\n## Child\n\nchild body\n\n### Grandchild\n\ndeep"
    sections = split_sections(text)
    paths = [s.path for s in sections]
    assert ("Title", "Child") in paths
    assert ("Title", "Child", "Grandchild") in paths


def test_headings_inside_code_fence_are_not_headings() -> None:
    text = "# Title\n\n```bash\n# not a heading\n```\n\n## Real\n\nbody"
    headings = [s.heading for s in split_sections(text)]
    assert "not a heading" not in headings
    assert "Real" in headings


def test_mkdocs_anchor_suffix_is_stripped() -> None:
    text = "# OAuth2 with JWT { #oauth2-with-jwt }\n\nbody"
    assert doc_title(text, "fallback") == "OAuth2 with JWT"


@pytest.mark.parametrize(("text", "expected"), [("", 0), ("abcd", 1), ("a" * 400, 100)])
def test_estimate_tokens_is_deterministic(text: str, expected: int) -> None:
    assert estimate_tokens(text) == expected
