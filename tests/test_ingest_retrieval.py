"""Integration: ingest -> retrieve round trip on the fixture corpus.

Uses the SQLite backend and the deterministic HashEmbedder, so it runs with no
services and no model download. Semantic quality is measured by eval/, not here;
these tests pin behaviour and contracts.
"""

from __future__ import annotations

from app.embed.base import HashEmbedder
from app.retrieval import Retriever


def test_ingest_is_idempotent(settings, store) -> None:
    from app.ingest import ingest_corpus

    before = store.counts()
    report = ingest_corpus(settings, store, HashEmbedder(settings.embedding_dim))
    after = store.counts()
    assert report.chunks_added == 0
    assert after == before


def test_index_metadata_records_chunk_params(settings, store) -> None:
    meta = store.get_index_meta()
    assert meta["set_id"] == settings.corpus_set_id
    assert meta["embedding_model"] == "hash-384"
    assert "chunk_params" in meta


def test_dense_search_returns_metadata_and_ranks(settings, store) -> None:
    embedder = HashEmbedder(settings.embedding_dim)
    hits = store.dense_search(embedder.embed_query("rate limit"), top_k=3, model=embedder.name)
    assert hits, "expected at least one hit"
    assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
    assert hits[0].doc_id.startswith("fixture-set/")
    assert hits[0].text and hits[0].title


def test_keyword_search_finds_exact_token(settings, store) -> None:
    hits = store.keyword_search("Retry-After", top_k=3)
    assert hits, "BM25 must catch an exact header name"
    assert any("errors.md" in h.doc_id for h in hits)


def test_retrieval_modes_all_return_hits(settings, store) -> None:
    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    for mode in ("dense", "hybrid", "hybrid_rerank"):
        result = retriever.retrieve("how do I rotate an api key", mode=mode, top_k=3)
        assert result.hits, mode
        assert result.mode == mode
        assert result.timings_ms["total"] >= 0
        assert len(result.hits) <= 3


def test_debug_payload_exposes_per_retriever_ranks(settings, store) -> None:
    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    result = retriever.retrieve("api key rotation", mode="hybrid", include_debug=True)
    assert set(result.debug) == {"dense", "bm25", "rrf", "rerank"}
    assert result.debug["dense"] and result.debug["rrf"]


def test_diversification_caps_chunks_per_document(settings, store) -> None:
    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    result = retriever.retrieve(
        "the api returns a 400 when validation fails", mode="hybrid", top_k=10
    )
    per_doc: dict[str, int] = {}
    for hit in result.hits:
        per_doc[hit.doc_id] = per_doc.get(hit.doc_id, 0) + 1
    assert max(per_doc.values()) <= settings.max_chunks_per_doc


def test_embedding_dimension_mismatch_is_explicit(settings, store) -> None:
    import numpy as np
    import pytest

    with pytest.raises(ValueError, match="dimension mismatch"):
        store.dense_search(np.zeros(7, dtype=np.float32), top_k=1, model="x")
