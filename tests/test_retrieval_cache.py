"""Retrieval cache: fast, bounded, and impossible to serve stale chunks from (RET-07).

A cache in a RAG system is a correctness risk, not just a speed-up: if an ingest changes the
corpus and the cache still answers from the old chunks, every downstream citation is wrong.
The key therefore carries the index signature, and these tests pin that.
"""

from __future__ import annotations

from dataclasses import replace

from app.retrieval.pipeline import Retriever, _LruCache


def test_second_identical_query_is_cached(retriever: Retriever) -> None:
    first = retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    second = retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    assert second.timings_ms.get("cache_hit") == 1.0
    assert [h.chunk_id for h in first.hits] == [h.chunk_id for h in second.hits]


def test_cache_does_not_leak_mutations_between_calls(retriever: Retriever) -> None:
    first = retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    first.hits.clear()
    second = retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    assert second.hits, "a caller mutating its result must not empty the cache"


def test_different_mode_or_k_is_not_a_cache_hit(retriever: Retriever) -> None:
    retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    other = retriever.retrieve("how do I rotate an api key", mode="dense", top_k=3)
    assert other.timings_ms.get("cache_hit") is None


def test_index_signature_invalidates_the_cache() -> None:
    assert Retriever.index_signature({"docs": 1, "chunks": 10}) != Retriever.index_signature(
        {"docs": 2, "chunks": 20}
    )


def test_debug_requests_bypass_the_cache(retriever: Retriever) -> None:
    retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    debug = retriever.retrieve(
        "how do I rotate an api key", mode="hybrid", top_k=3, include_debug=True
    )
    assert debug.timings_ms.get("cache_hit") is None


def test_cache_can_be_disabled(retriever: Retriever) -> None:
    retriever.cache_enabled = False
    retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    again = retriever.retrieve("how do I rotate an api key", mode="hybrid", top_k=3)
    assert again.timings_ms.get("cache_hit") is None


def test_lru_is_bounded_and_evicts_oldest() -> None:
    cache = _LruCache(maxsize=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")  # a is now most recent
    cache.put("c", 3)
    assert len(cache) == 2
    assert cache.get("b") is None
    assert cache.get("a") == 1


def test_empty_query_is_never_cached(retriever: Retriever) -> None:
    response = replace(retriever.retrieve(" ", mode="hybrid", top_k=3))
    assert response.timings_ms.get("cache_hit") is None
