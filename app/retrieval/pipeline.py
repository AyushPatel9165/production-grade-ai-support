"""Retrieval pipeline: dense + lexical -> RRF -> rerank -> diversifier -> context.

Every stage is timed and recorded so latency can be attributed (OBS-03, RET-09)
and so baseline vs improved runs are comparable (EVAL-10). Three modes exist to
make the ablation honest:

    dense         E0 baseline - vector search only, no fusion, no rerank
    hybrid        E1 - dense + BM25 fused with RRF
    hybrid_rerank E2/E3 - hybrid + cross-encoder rerank (production default)
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.core.observability import METRICS, span
from app.embed.base import Embedder
from app.retrieval.fusion import contributions, rrf_fuse
from app.retrieval.rerank import get_reranker
from app.store.base import SearchHit, Store

log = logging.getLogger(__name__)

Mode = Literal["dense", "hybrid", "hybrid_rerank"]


@dataclass
class RetrievalResult:
    query: str
    mode: Mode
    hits: list[SearchHit]
    timings_ms: dict[str, float] = field(default_factory=dict)
    degraded: bool = False
    degraded_reason: str | None = None
    params: dict[str, object] = field(default_factory=dict)
    debug: dict[str, object] = field(default_factory=dict)

    @property
    def top_doc_ids(self) -> list[str]:
        return [hit.doc_id for hit in self.hits]


class _LruCache:
    """Minimal LRU: an OrderedDict with a size cap. No dependency, no thread surprises."""

    def __init__(self, maxsize: int = 256) -> None:
        self.maxsize = max(1, maxsize)
        self._data: OrderedDict[str, object] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> object | None:
        with self._lock:
            if key not in self._data:
                return None
            self._data.move_to_end(key)
            return self._data[key]

    def put(self, key: str, value: object) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


class Retriever:
    def __init__(self, settings, store: Store, embedder: Embedder) -> None:
        self.settings = settings
        self.store = store
        self.embedder = embedder
        self._reranker = None
        self._rerank_mismatch_logged = False
        # Small, bounded, per-process: support traffic repeats the same questions, and a
        # cache that cannot be invalidated is worse than none, so the key carries the index
        # signature (RET-07).
        self.cache_enabled = bool(getattr(settings, "retrieval_cache", True))
        self._cache = _LruCache(int(getattr(settings, "retrieval_cache_size", 256)))

    def _warn_if_mode_needs_rerank(self, mode: str) -> None:
        """`hybrid_rerank` + `FEATURE_RERANK=false` is a silent downgrade; say so.

        Measured on dev v0.3: the gate's answer recall is 0.711 with reranking and
        0.689 without, so this mismatch costs real coverage while the response
        still claims the reranking mode.
        """
        if mode == "hybrid_rerank" and not bool(self.settings.feature_rerank):
            if not self._rerank_mismatch_logged:
                self._rerank_mismatch_logged = True
                log.warning(
                    "retrieval_mode=hybrid_rerank but FEATURE_RERANK=false: serving the "
                    "fused baseline (degraded=True). Set FEATURE_RERANK=true to rerank."
                )

    @property
    def reranker(self):
        if self._reranker is None:
            self._reranker = get_reranker(
                bool(self.settings.feature_rerank), str(self.settings.rerank_model)
            )
        return self._reranker

    def _diversify(self, hits: Sequence[SearchHit], limit: int) -> list[SearchHit]:
        """Cap chunks per document so one long page cannot fill the context (RET-11)."""
        per_doc = int(self.settings.max_chunks_per_doc)
        seen: dict[str, int] = {}
        out: list[SearchHit] = []
        for hit in hits:
            used = seen.get(hit.doc_id, 0)
            if used >= per_doc:
                continue
            seen[hit.doc_id] = used + 1
            out.append(hit)
            if len(out) >= limit:
                break
        return out

    def retrieve(
        self,
        query: str,
        mode: Mode = "hybrid_rerank",
        top_k: int | None = None,
        include_debug: bool = False,
    ) -> RetrievalResult:
        """Cached retrieval (RET-07).

        Support traffic is repetitive - the same twenty questions arrive all day - and
        retrieval is a pure function of (query, mode, top_k, index contents). The cache key
        includes the index signature, so an ingest invalidates it automatically instead of
        serving chunks from a document that no longer exists. Debug requests bypass the
        cache: they exist to show the machinery, not to be fast.
        """
        self._warn_if_mode_needs_rerank(mode)
        with span("retrieval", mode=mode, top_k=top_k or 0) as fields:
            result = self._cached_retrieve(
                query, mode=mode, top_k=top_k, include_debug=include_debug
            )
            fields["hits"] = len(result.hits)
            fields["degraded"] = result.degraded
            fields["cache_hit"] = result.timings_ms.get("cache_hit", 0.0) > 0
        return result

    def _cached_retrieve(
        self,
        query: str,
        mode: Mode = "hybrid_rerank",
        top_k: int | None = None,
        include_debug: bool = False,
    ) -> RetrievalResult:
        if include_debug:
            return self._retrieve(query, mode=mode, top_k=top_k, include_debug=True)

        key = self._cache_key(query, mode, top_k)
        if key is not None:
            cached = self._cache.get(key)
            if isinstance(cached, RetrievalResult):
                hit: RetrievalResult = copy.deepcopy(cached)
                # timings_ms is numeric; a cache hit is reported as 0.0 ms of work.
                hit.timings_ms = {**hit.timings_ms, "cache_hit": 1.0}
                return hit
        result = self._retrieve(query, mode=mode, top_k=top_k, include_debug=False)
        if key is not None:
            self._cache.put(key, copy.deepcopy(result))
        return result

    def _cache_key(self, query: str, mode: Mode, top_k: int | None) -> str | None:
        """`None` disables caching for this call (e.g. an empty or oversized query)."""
        if not self.cache_enabled or not query.strip() or len(query) > 2000:
            return None
        counts = self.store.counts()
        return "|".join(
            [
                str(self.index_signature(counts)),
                mode,
                str(top_k or self.settings.context_top_k),
                query.strip().lower(),
            ]
        )

    @staticmethod
    def index_signature(counts: dict[str, int]) -> str:
        return f"{counts.get('docs', 0)}:{counts.get('chunks', 0)}"

    def _retrieve(
        self,
        query: str,
        mode: Mode = "hybrid_rerank",
        top_k: int | None = None,
        include_debug: bool = False,
    ) -> RetrievalResult:
        s = self.settings
        top_k = top_k or int(s.context_top_k)
        timings: dict[str, float] = {}

        t0 = time.perf_counter()
        qvec = self.embedder.embed_query(query)
        timings["embed"] = (time.perf_counter() - t0) * 1000

        dense_hits: list[SearchHit] = []
        bm25_hits: list[SearchHit] = []
        fused: list[SearchHit] = []
        rerank_info: dict[str, object] = {}
        degraded = False
        degraded_reason = None

        if mode in ("dense", "hybrid", "hybrid_rerank"):
            t0 = time.perf_counter()
            dense_hits = self.store.dense_search(qvec, int(s.dense_top_k), self.embedder.name)
            timings["dense"] = (time.perf_counter() - t0) * 1000

        if mode in ("hybrid", "hybrid_rerank"):
            t0 = time.perf_counter()
            bm25_hits = self.store.keyword_search(query, int(s.bm25_top_k))
            timings["bm25"] = (time.perf_counter() - t0) * 1000

            t0 = time.perf_counter()
            fused = rrf_fuse([dense_hits, bm25_hits], k=int(s.rrf_k))
            timings["fusion"] = (time.perf_counter() - t0) * 1000
            ranked = fused
        else:
            ranked = dense_hits

        if mode == "hybrid_rerank":
            t0 = time.perf_counter()
            result = self.reranker.rerank(query, ranked, int(s.rerank_top_n))
            timings["rerank"] = (time.perf_counter() - t0) * 1000
            ranked = result.hits
            degraded = result.degraded
            degraded_reason = result.reason
            rerank_info = {"model": result.model, "degraded": result.degraded}

        t0 = time.perf_counter()
        selected = self._diversify(ranked, top_k)
        timings["select"] = (time.perf_counter() - t0) * 1000
        timings["total"] = sum(timings.values())

        debug: dict[str, object] = {}
        if include_debug:
            contrib = contributions([dense_hits, bm25_hits])
            debug = {
                "dense": [
                    {
                        "chunk_id": h.chunk_id,
                        "doc_id": h.doc_id,
                        "score": round(h.score, 6),
                        "rank": h.rank,
                    }
                    for h in dense_hits[:10]
                ],
                "bm25": [
                    {
                        "chunk_id": h.chunk_id,
                        "doc_id": h.doc_id,
                        "score": round(h.score, 6),
                        "rank": h.rank,
                    }
                    for h in bm25_hits[:10]
                ],
                "rrf": [
                    {
                        "chunk_id": h.chunk_id,
                        "doc_id": h.doc_id,
                        "score": round(h.score, 6),
                        "rank": h.rank,
                        "found_by": contrib.get(h.chunk_id, {}),
                    }
                    for h in fused[:10]
                ],
                "rerank": rerank_info,
            }

        # OBS-08: per-stage latency and outcome as metrics, not only as a field in the
        # response - otherwise "retrieval feels slow" can only be answered by reading a
        # request body somebody happened to keep.
        for stage, stage_ms in timings.items():
            METRICS.observe("retrieval_stage_ms", round(stage_ms, 3), {"stage": stage})
        METRICS.inc(
            "retrieval_requests_total",
            {"mode": mode, "degraded": "true" if degraded else "false"},
        )

        return RetrievalResult(
            query=query,
            mode=mode,
            hits=selected,
            timings_ms={k: round(v, 3) for k, v in timings.items()},
            degraded=degraded,
            degraded_reason=degraded_reason,
            params={
                "dense_top_k": s.dense_top_k,
                "bm25_top_k": s.bm25_top_k,
                "rrf_k": s.rrf_k,
                "rerank_top_n": s.rerank_top_n,
                "context_top_k": top_k,
                "max_chunks_per_doc": s.max_chunks_per_doc,
                "embedding_model": self.embedder.name,
            },
            debug=debug,
        )
