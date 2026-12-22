"""Reciprocal Rank Fusion (RET-03, D3).

RRF is rank-based on purpose: dense cosine scores and BM25 scores live on
incomparable scales, and any weighted sum would need per-query normalisation
that is easy to get subtly wrong. `score = sum(1 / (k + rank))` needs a single
parameter (`k=60`, from the original paper) and no tuning.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from app.store.base import SearchHit


def rrf_fuse(
    result_lists: Sequence[Sequence[SearchHit]],
    k: int = 60,
    limit: int | None = None,
) -> list[SearchHit]:
    """Fuse ranked lists into one ranking (higher score = better)."""
    if k < 1:
        raise ValueError("RRF k must be >= 1")

    fused: dict[str, float] = {}
    best: dict[str, SearchHit] = {}
    for hits in result_lists:
        for position, hit in enumerate(hits, start=1):
            fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (k + position)
            existing = best.get(hit.chunk_id)
            if existing is None or (not existing.text and hit.text):
                best[hit.chunk_id] = hit

    ordered = sorted(fused.items(), key=lambda item: (-item[1], item[0]))
    if limit is not None:
        ordered = ordered[:limit]
    return [
        replace(best[chunk_id], score=score, rank=rank, retriever="rrf")
        for rank, (chunk_id, score) in enumerate(ordered, start=1)
    ]


def contributions(result_lists: Sequence[Sequence[SearchHit]]) -> dict[str, dict[str, int]]:
    """Which retriever ranked a chunk where - used by /v1/retrieval/debug (RET-10)."""
    out: dict[str, dict[str, int]] = {}
    for hits in result_lists:
        for position, hit in enumerate(hits, start=1):
            out.setdefault(hit.chunk_id, {})[hit.retriever] = position
    return out
