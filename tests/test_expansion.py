"""Query expansion was evaluated, and the decision is arithmetic (RET-12).

RET-12 is conditional: *"multi-query, only if evaluation shows a measurable gain"*. The honest
way to close a conditional requirement is to measure it and let the numbers decide - so the
parts that need testing are the mechanism (expansion terms, fusion) and the decision rule (it
must refuse a gain that costs ranking quality where the answer is actually read).

The committed artifact is checked too, including the uncomfortable part: dev said no, the
held-out split said the opposite, and the flag stayed off anyway because the decision was made
before the held-out number existed.
"""

from __future__ import annotations

import json
from pathlib import Path

from eval.expansion import decide, expand, fuse, terms

DEV = Path("eval/reports/expansion_dev_20261222T1834.json")
TEST = Path("eval/reports/expansion_test_20261222T1834_confirm.json")


def test_terms_drop_stopwords_and_short_tokens() -> None:
    assert terms("How do I add the CORS middleware?") == ["add", "cors", "middleware"]


def test_expansion_prefers_terms_the_query_does_not_have() -> None:
    query = "how do I add CORS"
    feedback = ["add cors middleware allow_origins", "cors middleware middleware"]
    extra = expand(query, feedback)
    assert "middleware" in extra
    assert "cors" not in extra  # already in the query


def test_expansion_is_capped() -> None:
    feedback = [" ".join(f"term{i}" for i in range(50))]
    assert len(expand("query", feedback)) == 6


def test_fusion_rewards_agreement_between_rankings() -> None:
    fused = fuse([["a", "b", "c"], ["b", "a", "d"]])
    assert set(fused[:2]) == {"a", "b"}
    assert fused[-1] == "d"  # only one ranking supports it


def test_decision_rule_refuses_a_recall_gain_that_costs_nDCG() -> None:
    """The situation dev actually produced: more gold in the window, worse ordering in it."""
    verdict = decide({"recall@5": 0.0667, "ndcg@5": -0.0215})
    assert "not enabled" in verdict


def test_decision_rule_accepts_an_unambiguous_gain() -> None:
    assert "enable" in decide({"recall@5": 0.05, "ndcg@5": 0.02})


def test_decision_rule_rejects_no_gain() -> None:
    assert "no gain" in decide({"recall@5": 0.0, "ndcg@5": 0.0})


def test_committed_dev_artifact_matches_its_own_numbers() -> None:
    payload = json.loads(DEV.read_text(encoding="utf-8"))
    base, exp, delta = payload["baseline"], payload["expanded"], payload["delta"]
    for key, value in delta.items():
        assert abs((exp[key] - base[key]) - value) < 1e-6, key
    assert "not enabled" in payload["verdict_on_dev"]
    assert payload["expansion"]["llm_calls"] == 0


def test_held_out_run_did_not_change_the_decision() -> None:
    """The test split is a confirmation. It is not allowed to flip a decision made on dev."""
    dev = json.loads(DEV.read_text(encoding="utf-8"))
    test = json.loads(TEST.read_text(encoding="utf-8"))
    assert test["baseline"]["n_questions"] == 39
    assert dev["verdict_on_dev"], "dev must record a verdict"
    assert test.get("verdict_on_dev") is None, "the held-out run must not carry a dev verdict"
    # and the dev decision stands even though the held-out nDCG moved the other way
    assert "not enabled" in dev["verdict_on_dev"]
    assert test["delta"]["ndcg@5"] > 0
