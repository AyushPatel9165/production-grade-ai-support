def test_identity_reranker_reports_itself_as_degraded() -> None:
    """`hybrid_rerank` with FEATURE_RERANK=false must not claim it reranked.

    Measured on dev v0.3: reranking lifts the gate's answer recall from 0.689 to
    0.711. A run that silently serves the fused baseline under the reranking mode
    therefore loses coverage while the response says nothing is wrong.
    """
    from app.retrieval.rerank import IdentityReranker
    from app.store.base import SearchHit

    hit = SearchHit(
        chunk_id="c1",
        doc_id="d1",
        score=0.5,
        rank=1,
        retriever="dense",
        text="x",
        title="t",
        section_path="s",
    )
    result = IdentityReranker().rerank("q", [hit], top_n=1)
    assert result.degraded is True
    assert result.reason and "FEATURE_RERANK" in result.reason
