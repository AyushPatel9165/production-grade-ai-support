"""Judge parsing and scoring, pinned without a network (EVAL-07).

A judge that fails open is worse than no judge: if a malformed reply were treated as
"no claims, therefore 1.0", every faithfulness number in this repo would be fiction.
These tests exist to keep that from happening silently.
"""

from __future__ import annotations

import pytest
from eval.judge import JudgeError, LLMJudge, parse_verdict


def _judge() -> LLMJudge:
    return LLMJudge(base_url="https://example.invalid/v1", api_key="k", model="judge-under-test")


def test_parses_a_clean_verdict() -> None:
    claims, non_claims = parse_verdict(
        '{"claims": [{"claim": "Use CORSMiddleware.", "citations": [1], "supported": true,'
        ' "why": "source 1 says so"}], "non_claims": ["Want a ticket?"]}'
    )
    assert claims[0]["claim"] == "Use CORSMiddleware."
    assert claims[0]["citations"] == [1]
    assert claims[0]["supported"] is True
    assert non_claims == ["Want a ticket?"]


def test_tolerates_a_code_fence_and_leading_prose() -> None:
    fenced = (
        "Here you go:\n```json\n"
        '{"claims": [{"claim": "A.", "citations": [], "supported": false}]}\n```'
    )
    claims, _ = parse_verdict(fenced)
    assert claims[0]["supported"] is False


def test_empty_answer_is_not_scored() -> None:
    """No answer means nothing to judge - never an implicit pass."""
    verdict = _judge().judge("q", "   ", [])
    assert verdict.error == "empty answer"
    assert verdict.faithfulness is None


def test_non_json_reply_raises_instead_of_passing() -> None:
    with pytest.raises(JudgeError):
        parse_verdict("The answer looks fine to me, 9/10.")


def test_claims_without_text_are_dropped() -> None:
    claims, _ = parse_verdict('{"claims": [{"claim": "", "supported": true}, {"claim": "Real."}]}')
    assert [c["claim"] for c in claims] == ["Real."]


def test_faithfulness_is_supported_over_total() -> None:
    """3 claims, 2 supported -> 0.6667. The unsupported one must not round away."""
    reply = (
        '{"claims": ['
        '{"claim": "a", "supported": true},'
        '{"claim": "b", "supported": true},'
        '{"claim": "c", "citations": [2], "supported": false}], "non_claims": []}'
    )
    judge = _judge()
    judge._call = lambda user, strict=False: reply  # type: ignore[method-assign]
    verdict = judge.judge("q", "Answer [1] and [2].", [{"n": 1, "title": "t", "quote": "q"}])
    assert verdict.n_claims == 3
    assert verdict.n_supported == 2
    assert verdict.faithfulness == 0.6667


def test_judge_never_raises_on_a_broken_provider() -> None:
    """A judge outage makes a measurement missing, not a run crashed."""
    judge = _judge()

    def boom(user: str, strict: bool = False) -> str:
        raise JudgeError("no JSON object in judge reply")

    judge._call = boom  # type: ignore[method-assign]
    verdict = judge.judge("q", "Answer [1].", [{"n": 1, "title": "t", "quote": "q"}])
    assert verdict.faithfulness is None
    assert verdict.error and "JudgeError" in verdict.error


def test_retry_asks_for_json_only() -> None:
    seen: list[bool] = []

    def flaky(user: str, strict: bool = False) -> str:
        seen.append(strict)
        if len(seen) == 1:
            raise JudgeError("first reply was prose")
        return '{"claims": [{"claim": "a", "supported": true}]}'

    judge = _judge()
    judge._call = flaky  # type: ignore[method-assign]
    verdict = judge.judge("q", "Answer [1].", [{"n": 1, "title": "t", "quote": "q"}])
    assert seen == [False, True]
    assert verdict.faithfulness == 1.0
