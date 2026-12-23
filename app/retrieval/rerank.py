"""Cross-encoder reranking (RET-04, D4).

A cross-encoder scores (query, chunk) jointly, which fixes ordering mistakes
that a bi-encoder cannot see - at the cost of one forward pass per pair, which
is why only the fused shortlist is reranked.

Degradation is explicit: if the model cannot be loaded the reranker becomes a
pass-through and the result is flagged `degraded=True` (PRD section 10.1) rather
than silently pretending reranking happened.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import replace

from app.store.base import SearchHit

_FENCE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_WS = re.compile(r"\s+")

# Cross-encoders truncate at ~512 tokens. Documentation chunks are code-heavy,
# so raw text spends the window on code and the model never sees the prose that
# actually answers the question. Strip code, keep identifiers as words.
_RERANK_MAX_CHARS = 2000


def rerank_text(text: str) -> str:
    """Normalise a chunk for cross-encoder scoring (prose first, code elided)."""
    text = _FENCE_BLOCK.sub(" [code example] ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _WS.sub(" ", text).strip()
    return text[:_RERANK_MAX_CHARS]


class RerankResult:
    __slots__ = ("degraded", "hits", "model", "reason")

    def __init__(
        self,
        hits: list[SearchHit],
        model: str,
        degraded: bool = False,
        reason: str | None = None,
    ) -> None:
        self.hits = hits
        self.model = model
        self.degraded = degraded
        self.reason = reason


class CrossEncoderReranker:
    """fastembed TextCrossEncoder (ONNX) - no torch required."""

    def __init__(self, model_name: str = "Xenova/ms-marco-MiniLM-L-6-v2") -> None:
        self.model_name = model_name
        self._model = None
        self._error: str | None = None

    def _load(self):
        if self._model is None and self._error is None:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder

                self._model = TextCrossEncoder(
                    model_name=self.model_name,
                    threads=max(1, (os.cpu_count() or 2)),
                )
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
        return self._model

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]:
        """Raw relevance scores, no reordering - used by the grounding gate."""
        if not texts:
            return []
        model = self._load()
        if model is None:
            return []
        try:
            return [float(s) for s in model.rerank(query, [rerank_text(t) for t in texts])]
        except Exception:
            return []

    def rerank(self, query: str, hits: Sequence[SearchHit], top_n: int) -> RerankResult:
        if not hits:
            return RerankResult([], self.model_name)
        model = self._load()
        if model is None:
            return RerankResult(
                list(hits), self.model_name, degraded=True, reason=self._error or "unavailable"
            )
        candidates = list(hits)[:top_n]
        passages = [rerank_text(hit.text) for hit in candidates]
        try:
            scores = [float(s) for s in model.rerank(query, passages)]
        except TypeError:
            # Some fastembed versions accept (query, passage) pairs instead.
            scores = [
                float(s)
                for s in model.rerank(list(zip([query] * len(passages), passages, strict=False)))
            ]
        order = sorted(range(len(candidates)), key=lambda i: -scores[i])
        reranked = [
            replace(candidates[i], score=scores[i], rank=rank, retriever="rerank")
            for rank, i in enumerate(order, start=1)
        ]
        return RerankResult(reranked, self.model_name)


class IdentityReranker:
    """Used when FEATURE_RERANK=false - the ablation baseline (E1 vs E2)."""

    model_name = "identity"

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]:
        return []  # no relevance signal: the gate falls back to retriever scores

    def rerank(self, query: str, hits: Sequence[SearchHit], top_n: int) -> RerankResult:
        # `degraded=True` is the honest flag: a caller that asked for `hybrid_rerank`
        # and got the identity baseline back was previously told everything was fine.
        # The ranking is still usable, so this degrades rather than fails.
        return RerankResult(
            list(hits)[:top_n],
            self.model_name,
            degraded=True,
            reason="FEATURE_RERANK=false: results are fused, not reranked",
        )


def get_reranker(enabled: bool, model_name: str):
    if not enabled:
        return IdentityReranker()
    return CrossEncoderReranker(model_name)
