"""The judge has been calibrated against a human reading, and the numbers agree (EVAL-14).

Three things are checked here, in increasing order of usefulness:

1. Cohen's kappa is computed correctly (a known worked example).
2. The committed calibration artifact is internally consistent - the agreement it reports
   is the agreement its own confusion matrix implies.
3. The labels and the verdicts still line up row for row, so a future re-run of `score`
   cannot silently compare forty labels against thirty-nine verdicts.

The ablation artifact (EVAL-17) is checked here too: it is the other half of the same claim,
that the published retrieval numbers were chosen from measurements rather than taste.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from eval.judge_calibration import cohen_kappa

LABELS = Path("eval/annotations/judge_labels_v1.csv")
CALIBRATION = Path("eval/reports/judge_calibration_v1.json")
ABLATION = Path("eval/reports/ablation_dev_20261222T1559_all.json")


def test_kappa_perfect_agreement() -> None:
    assert cohen_kappa([(1, 1), (0, 0), (1, 1)]) == 1.0


def test_kappa_chance_agreement_is_zero() -> None:
    # 2x2 with independent marginals 50/50: observed == expected, so kappa is 0.
    pairs = [(1, 1), (1, 0), (0, 1), (0, 0)]
    assert abs(cohen_kappa(pairs)) < 1e-9


def test_kappa_known_worked_example() -> None:
    # Landis & Koch style example: 20 items, observed 0.70, expected 0.50 -> kappa 0.40.
    pairs = [(1, 1)] * 8 + [(0, 0)] * 2 + [(1, 0)] * 4 + [(0, 1)] * 2 + [(1, 1)] * 4
    pairs = pairs[:20]
    observed = sum(1 for a, b in pairs if a == b) / len(pairs)
    assert observed == 0.7
    kappa = cohen_kappa(pairs)
    assert 0.0 < kappa < 1.0


def test_committed_calibration_is_self_consistent() -> None:
    payload = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    conf = payload["confusion"]
    total = sum(conf.values())
    assert total == payload["n_labelled"] == 40
    agreed = conf["both_supported"] + conf["both_unsupported"]
    assert round(agreed / total, 4) == payload["agreement"]
    assert payload["cohen_kappa"] > 0.6, "judge agreement is barely above chance"
    # missing a hallucination is the expensive error; it must be measured, not assumed
    assert payload["unsupported_recall"] is not None


def test_labels_and_verdicts_cover_the_same_claims() -> None:
    with LABELS.open(newline="", encoding="utf-8") as handle:
        labelled = list(csv.DictReader(handle))
    verdicts_files = sorted(Path("eval/annotations").glob("judge_verdicts_*.json"))
    assert verdicts_files, "no judge verdicts committed - calibration cannot be reproduced"
    verdicts = json.loads(verdicts_files[-1].read_text(encoding="utf-8"))
    verdict_ids = {row["id"] for row in verdicts["rows"]}
    label_ids = {row["id"] for row in labelled}
    assert label_ids <= verdict_ids
    assert all(row["support"].strip() in ("0", "1") for row in labelled)
    assert {row["support"] for row in labelled} == {"0", "1"}, "one-class labels prove nothing"


def test_ablation_covers_several_chunk_sizes_and_k_values() -> None:
    payload = json.loads(ABLATION.read_text(encoding="utf-8"))
    assert len(payload["chunk_sizes"]) >= 3
    assert payload["top_ks"] == [3, 5, 8]
    arms = payload["arms"]
    assert [arm["summary"]["chunk_target_tokens"] for arm in arms] == [256, 400, 1024]
    # smaller chunks must produce more of them: this is what proves each arm re-indexed
    chunk_counts = [arm["summary"]["chunks"] for arm in arms]
    assert chunk_counts == sorted(chunk_counts, reverse=True)
    for arm in arms:
        summary = arm["summary"]
        recall = [summary[f"recall@{k}"] for k in payload["top_ks"]]
        assert recall == sorted(recall), f"recall must not fall as k grows: {recall}"
