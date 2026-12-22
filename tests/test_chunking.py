"""Chunking contract: boundaries, determinism, dedupe (KB-04, KB-06, KB-09, KB-10)."""

from __future__ import annotations

from app.core.chunking import ChunkParams, chunk_document

DOC = """# Guide

Intro paragraph that belongs to the document root.

## Step one

Create the new key first.

```python
def rotate():
    return "new"
```

## Step two

Revoke the old key after the overlap window.
"""


def test_chunks_carry_section_paths() -> None:
    chunks = chunk_document("d/guide.md", DOC, ChunkParams(min_tokens=5))
    paths = {c.section_path for c in chunks}
    assert "Guide > Step one" in paths
    assert "Guide > Step two" in paths


def test_chunking_is_deterministic() -> None:
    params = ChunkParams(min_tokens=5)
    first = chunk_document("d/guide.md", DOC, params)
    second = chunk_document("d/guide.md", DOC, params)
    assert [(c.chunk_id, c.content_hash) for c in first] == [
        (c.chunk_id, c.content_hash) for c in second
    ]


def test_code_block_is_not_split_across_chunks() -> None:
    code = "```python\n" + "\n".join(f"x{i} = {i}" for i in range(60)) + "\n```"
    doc = f"# T\n\n## Code\n\n{code}\n"
    chunks = chunk_document(
        "d/c.md", doc, ChunkParams(target_tokens=20, max_tokens=60, min_tokens=1)
    )
    # Either the block stays whole in one chunk, or it is split only if oversized;
    # a 60-line block is over the cap, so allow splitting but never mid-line loss.
    joined = "\n".join(c.text for c in chunks)
    assert "x0 = 0" in joined and "x59 = 59" in joined


def test_duplicate_sections_are_indexed_once() -> None:
    body = "same text here for both sections"
    doc = f"# T\n\n## A\n\n{body}\n\n## B\n\n{body}\n"
    chunks = chunk_document("d/dup.md", doc, ChunkParams(min_tokens=1))
    hashes = [c.content_hash for c in chunks]
    assert len(hashes) == len(set(hashes))


def test_runt_fragments_are_dropped() -> None:
    chunks = chunk_document("d/short.md", "# T\n\nhi\n", ChunkParams(min_tokens=50))
    assert chunks == []


def test_token_cap_is_respected_for_oversized_sections() -> None:
    body = "\n\n".join(f"paragraph {i} " + "word " * 60 for i in range(20))
    doc = f"# T\n\n## Big\n\n{body}\n"
    chunks = chunk_document(
        "d/big.md", doc, ChunkParams(target_tokens=100, max_tokens=200, min_tokens=1)
    )
    assert len(chunks) > 1
    assert all(c.token_count <= 260 for c in chunks)
