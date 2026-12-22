"""Deterministic retrieval metrics (EVAL-04).

Definitions match docs/PRD.md section 14.2. Doc-level relevance: a retrieved
chunk is relevant when its `doc_id` is in the question's gold documents. This is
the coarser, more conservative choice - it cannot be inflated by lucky
chunk-level hits inside an irrelevant document.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence


def recall_at_k(ranked_doc_ids: Sequence[str], gold: frozenset[str], k: int) -> float:
    """1.0 if any gold document appears in the top-k, else 0.0."""
    if not gold:
        return 0.0
    return 1.0 if set(ranked_doc_ids[:k]) & gold else 0.0


def mrr_at_k(ranked_doc_ids: Sequence[str], gold: frozenset[str], k: int) -> float:
    """Reciprocal rank of the first relevant document within top-k."""
    for rank, doc_id in enumerate(ranked_doc_ids[:k], start=1):
        if doc_id in gold:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked_doc_ids: Sequence[str], gold: frozenset[str], k: int) -> float:
    """Binary-relevance nDCG@k with log2 discount.

    Document ids are de-duplicated first: repeated chunks of the same page must
    not multiply-count as separate relevant hits (that bug produced nDCG > 1).
    """
    ranked = list(dict.fromkeys(ranked_doc_ids))[:k]
    dcg = 0.0
    for rank, doc_id in enumerate(ranked, start=1):
        if doc_id in gold:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(gold), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile - no interpolation, so small samples stay honest."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1))
    return ordered[idx]


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def bootstrap_ci(
    values: Sequence[float], iters: int = 2000, alpha: float = 0.05, seed: int = 42
) -> tuple[float, float]:
    """Percentile bootstrap CI for a mean.

    With 16-22 questions per split, a point estimate alone invites over-reading
    a 2-point difference. Any claimed improvement must clear this interval.
    """
    if len(values) < 2:
        return (mean(values), mean(values))
    rng = random.Random(seed)  # noqa: S311 - resampling, not cryptography
    n = len(values)
    means = []
    for _ in range(iters):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[int(alpha / 2 * iters)]
    hi = means[min(iters - 1, int((1 - alpha / 2) * iters))]
    return (round(lo, 4), round(hi, 4))
