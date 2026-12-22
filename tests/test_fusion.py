"""RRF fusion maths (RET-03)."""

from __future__ import annotations

from app.retrieval.fusion import contributions, rrf_fuse
from app.store.base import SearchHit


def hit(chunk_id: str, rank: int, retriever: str, doc: str | None = None) -> SearchHit:
    return SearchHit(
        chunk_id=chunk_id,
        doc_id=doc or f"doc-{chunk_id}",
        score=1.0 / rank,
        rank=rank,
        retriever=retriever,
        text=f"text {chunk_id}",
    )


def test_rrf_score_is_sum_of_reciprocal_ranks() -> None:
    dense = [hit("a", 1, "dense"), hit("b", 2, "dense")]
    bm25 = [hit("b", 1, "bm25")]
    fused = rrf_fuse([dense, bm25], k=60)
    scores = {h.chunk_id: h.score for h in fused}
    assert scores["a"] == 1 / 61
    assert scores["b"] == 1 / 62 + 1 / 61
    assert fused[0].chunk_id == "b", "agreement between retrievers must win"


def test_rrf_is_order_independent_for_equal_scores() -> None:
    fused = rrf_fuse([[hit("a", 1, "dense")], [hit("b", 1, "bm25")]], k=60)
    assert [h.chunk_id for h in fused] == ["a", "b"]  # deterministic tie-break


def test_rrf_keeps_metadata_and_marks_retriever() -> None:
    fused = rrf_fuse([[hit("a", 1, "dense")]], k=60)
    assert fused[0].retriever == "rrf"
    assert fused[0].text == "text a"
    assert fused[0].rank == 1


def test_contributions_records_position_in_each_list() -> None:
    dense = [hit("a", 1, "dense")]
    bm25 = [hit("b", 1, "bm25"), hit("a", 2, "bm25")]
    # Position within the result list is what RRF uses, so that is what is reported.
    assert contributions([dense, bm25])["a"] == {"dense": 1, "bm25": 2}


def test_rrf_rejects_invalid_k() -> None:
    import pytest

    with pytest.raises(ValueError, match="k must be"):
        rrf_fuse([[hit("a", 1, "dense")]], k=0)
