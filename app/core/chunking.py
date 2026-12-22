"""Heading-aware chunking (KB-04, KB-09, KB-10, KB-12).

Strategy, in order:
1. split the document on Markdown headings, keeping the heading path;
2. inside a section, pack paragraphs into windows of ~`chunk_target_tokens`;
3. never split a fenced code block or a table unless it alone exceeds the cap;
4. carry an overlap of ~`chunk_overlap` of the previous window;
5. hash normalised content for dedupe, and drop fragments below `chunk_min_tokens`.

Determinism: given the same file and the same settings, the produced chunk ids,
hashes and order are identical - which is what makes re-indexing verifiable
(KB-07) and makes eval runs comparable (EVAL-13).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.core.text import Section, estimate_tokens, normalize, split_sections

_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class ChunkParams:
    target_tokens: int = 400
    overlap: float = 0.15
    min_tokens: int = 50
    max_tokens: int = 800
    chunker_version: int = 1

    @classmethod
    def from_settings(cls, settings: object) -> ChunkParams:
        return cls(
            target_tokens=settings.chunk_target_tokens,  # type: ignore[attr-defined]
            overlap=settings.chunk_overlap,  # type: ignore[attr-defined]
            min_tokens=settings.chunk_min_tokens,  # type: ignore[attr-defined]
            max_tokens=settings.chunk_max_tokens,  # type: ignore[attr-defined]
            chunker_version=settings.chunker_version,  # type: ignore[attr-defined]
        )


@dataclass(frozen=True)
class ChunkDraft:
    chunk_id: str
    doc_id: str
    ordinal: int
    text: str
    section_path: str
    heading: str
    char_start: int
    char_end: int
    token_count: int
    content_hash: str

    @property
    def embed_input(self) -> str:
        """Text handed to the embedder: section context helps short chunks."""
        if self.section_path:
            return f"{self.section_path}\n\n{self.text}"
        return self.text


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def _blocks(lines: list[str]) -> list[str]:
    """Group lines into paragraphs, keeping fenced code blocks atomic."""
    blocks: list[str] = []
    buffer: list[str] = []
    in_fence = False

    def flush() -> None:
        if buffer:
            block = "\n".join(buffer).strip()
            if block:
                blocks.append(block)
            buffer.clear()

    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
            buffer.append(line)
            if not in_fence:
                flush()  # code block ends -> one atomic block
            continue
        if in_fence:
            buffer.append(line)
            continue
        if not line.strip():
            flush()
            continue
        buffer.append(line)
    flush()
    return blocks


def _split_oversized_block(block: str, target_tokens: int) -> list[str]:
    """Last resort for a single block larger than the cap: split on lines."""
    out: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for line in block.split("\n"):
        line_tokens = estimate_tokens(line)
        if current and current_tokens + line_tokens > target_tokens:
            out.append("\n".join(current))
            current, current_tokens = [], 0
        current.append(line)
        current_tokens += line_tokens
    if current:
        out.append("\n".join(current))
    return out


def _windows(blocks: list[str], params: ChunkParams) -> list[list[str]]:
    """Pack blocks into token-bounded windows with trailing overlap."""
    windows: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0

    for block in blocks:
        block_tokens = estimate_tokens(block)
        if block_tokens > params.max_tokens:
            for piece in _split_oversized_block(block, params.target_tokens):
                piece_tokens = estimate_tokens(piece)
                if current and current_tokens + piece_tokens > params.max_tokens:
                    windows.append(current)
                    current = _overlap_tail(current, params)
                    current_tokens = sum(estimate_tokens(b) for b in current)
                current.append(piece)
                current_tokens += piece_tokens
            continue

        if current and current_tokens + block_tokens > params.target_tokens:
            windows.append(current)
            current = _overlap_tail(current, params)
            current_tokens = sum(estimate_tokens(b) for b in current)
        current.append(block)
        current_tokens += block_tokens

    if current:
        windows.append(current)
    return windows


def _overlap_tail(window: list[str], params: ChunkParams) -> list[str]:
    """Keep the trailing blocks that fit inside the overlap budget."""
    budget = int(params.target_tokens * params.overlap)
    if budget <= 0:
        return []
    tail: list[str] = []
    used = 0
    for block in reversed(window):
        block_tokens = estimate_tokens(block)
        if used + block_tokens > budget:
            break
        tail.insert(0, block)
        used += block_tokens
    return tail


def _section_output(
    section: Section, doc_id: str, ordinal_start: int, params: ChunkParams, offsets: dict[str, int]
) -> tuple[list[ChunkDraft], int]:
    """Chunk one section. Returns drafts and the next free ordinal."""
    path = " > ".join(section.path) if section.path else ""
    body = section.text
    blocks = _blocks(section.lines) if body else []
    if not blocks:
        return [], ordinal_start

    drafts: list[ChunkDraft] = []
    ordinal = ordinal_start
    search_from = 0

    for window in _windows(blocks, params):
        text = "\n\n".join(window).strip()
        tokens = estimate_tokens(text)
        if tokens < params.min_tokens and drafts:
            # Merge a runt tail into the previous chunk instead of indexing noise.
            previous = drafts[-1]
            merged = f"{previous.text}\n\n{text}".strip()
            drafts[-1] = _rebuild(previous, merged, ordinal - 1, params)
            continue
        if tokens < params.min_tokens and not drafts and tokens * 4 < params.min_tokens:
            continue
        char_start = body.find(text[:60], search_from)
        if char_start < 0:
            char_start = offsets.get(section.heading, 0)
        char_start = max(char_start, 0)
        char_end = char_start + len(text)
        search_from = max(search_from, char_start)
        drafts.append(
            ChunkDraft(
                chunk_id=f"{doc_id}:{ordinal:03d}",
                doc_id=doc_id,
                ordinal=ordinal,
                text=text,
                section_path=path,
                heading=section.heading,
                char_start=char_start,
                char_end=char_end,
                token_count=tokens,
                content_hash=content_hash(text),
            )
        )
        ordinal += 1
    return drafts, ordinal


def _rebuild(previous: ChunkDraft, text: str, ordinal: int, params: ChunkParams) -> ChunkDraft:
    return ChunkDraft(
        chunk_id=previous.chunk_id,
        doc_id=previous.doc_id,
        ordinal=ordinal,
        text=text,
        section_path=previous.section_path,
        heading=previous.heading,
        char_start=previous.char_start,
        char_end=previous.char_start + len(text),
        token_count=estimate_tokens(text),
        content_hash=content_hash(text),
    )


def chunk_document(
    doc_id: str,
    text: str,
    params: ChunkParams | None = None,
) -> list[ChunkDraft]:
    """Split one normalised document into ordered, deduplicated chunks."""
    params = params or ChunkParams()
    sections = split_sections(text)

    drafts: list[ChunkDraft] = []
    ordinal = 0
    seen: set[str] = set()
    offsets: dict[str, int] = {}

    for section in sections:
        section_drafts, ordinal = _section_output(section, doc_id, ordinal, params, offsets)
        for draft in section_drafts:
            # Duplicate content inside one document is indexed once (KB-06).
            if draft.content_hash in seen:
                continue
            seen.add(draft.content_hash)
            drafts.append(draft)
    return drafts
