"""Metric maths must be exact - these numbers end up in the README (EVAL-04)."""

from __future__ import annotations

import pytest
from eval.metrics import bootstrap_ci, mean, mrr_at_k, ndcg_at_k, percentile, recall_at_k

GOLD = frozenset({"gold-doc"})


def test_recall_at_k() -> None:
    assert recall_at_k(["a", "gold-doc"], GOLD, 5) == 1.0
    assert recall_at_k(["a", "b", "c", "d", "e", "gold-doc"], GOLD, 5) == 0.0
    assert recall_at_k(["a"], GOLD, 5) == 0.0


def test_recall_is_zero_without_gold() -> None:
    assert recall_at_k(["a"], frozenset(), 5) == 0.0


def test_mrr_at_k() -> None:
    assert mrr_at_k(["gold-doc"], GOLD, 5) == 1.0
    assert mrr_at_k(["a", "gold-doc"], GOLD, 5) == 0.5
    assert mrr_at_k(["a", "b", "gold-doc"], GOLD, 5) == pytest.approx(1 / 3)
    assert mrr_at_k(["a", "b", "c", "d", "e", "gold-doc"], GOLD, 5) == 0.0


def test_ndcg_at_k_is_one_for_perfect_ranking() -> None:
    assert ndcg_at_k(["gold-doc", "a"], GOLD, 5) == pytest.approx(1.0)


def test_ndcg_at_k_discounts_position() -> None:
    second = ndcg_at_k(["a", "gold-doc"], GOLD, 5)
    assert second == pytest.approx(1 / 1.5849625007211563)


def test_ndcg_never_exceeds_one_with_repeated_documents() -> None:
    # Guards the regression that produced nDCG > 1 before doc-level dedupe.
    assert ndcg_at_k(["gold-doc", "gold-doc", "gold-doc"], GOLD, 5) <= 1.0


def test_percentile_nearest_rank() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 100.0]
    assert percentile(values, 50) == 3.0
    assert percentile(values, 100) == 100.0
    assert percentile([], 95) == 0.0


def test_bootstrap_ci_brackets_the_mean() -> None:
    values = [1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    lo, hi = bootstrap_ci(values, iters=500)
    assert lo <= mean(values) <= hi
    assert (lo, hi) == bootstrap_ci(values, iters=500), "must be deterministic (seeded)"


def test_bootstrap_ci_degenerates_for_single_sample() -> None:
    assert bootstrap_ci([0.5]) == (0.5, 0.5)
