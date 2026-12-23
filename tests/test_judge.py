"""Judge parsing and scoring, pinned without a network (EVAL-07).

A judge that fails open is worse than no judge: if a malformed reply were treated as
"no claims, therefore 1.0", every faithfulness number in this repo would be fiction.
These tests exist to keep that from happening silently.
"""

from __future__ import annotations

import pytest
from eval.judge import JudgeError, LLMJudge, parse_verdict


def _judge() -> LLMJudge:
    # backoff is zeroed: the retry *shape* is what these tests pin, not how long CI waits for it
    return LLMJudge(
        base_url="https://example.invalid/v1",
        api_key="k",
        model="judge-under-test",
        backoff_base_s=0.0,
        backoff_max_s=0.0,
    )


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


def test_a_404_is_not_retried_but_a_429_is() -> None:
    """Retrying a wrong model name burns the budget and reports the error minutes later.

    Found while trying to run a *second* judge model: the free tier answered 404 for one model
    name and 429 for the next, and the harness could not tell "this will never work" from
    "wait a minute". 429 and 5xx are worth backing off; other 4xx are configuration errors.
    """
    import httpx
    from eval.judge import _retryable

    def status_error(code: int) -> httpx.HTTPStatusError:
        request = httpx.Request("POST", "https://example.invalid/chat/completions")
        response = httpx.Response(code, request=request)
        return httpx.HTTPStatusError("boom", request=request, response=response)

    assert _retryable(status_error(429)) is True
    assert _retryable(status_error(503)) is True
    assert _retryable(status_error(404)) is False
    assert _retryable(status_error(400)) is False
    assert _retryable(JudgeError("unparseable reply")) is True


def test_judge_can_use_its_own_endpoint_and_key() -> None:
    """A cross-vendor judge must not be forced onto the generator's endpoint.

    Self-preference bias is only measurable if the judge can be a *different*
    provider; wiring it to `openai_base_url` unconditionally would make
    JUDGE_MODEL alone look like a second opinion when it is not.
    """
    from types import SimpleNamespace

    from eval.judge import get_judge

    settings = SimpleNamespace(
        openai_base_url="https://generator.invalid/v1",
        openai_api_key="generator-key",
        judge_base_url="https://judge.invalid/v1",
        judge_api_key="judge-key",
        judge_model="judge-model",
        llm_model="generator-model",
    )
    judge = get_judge(settings)
    assert judge.base_url == "https://judge.invalid/v1"
    assert judge.api_key == "judge-key"
    assert judge.model == "judge-model"


def test_judge_falls_back_to_the_generator_endpoint() -> None:
    from types import SimpleNamespace

    from eval.judge import get_judge

    settings = SimpleNamespace(
        openai_base_url="https://generator.invalid/v1",
        openai_api_key="generator-key",
        judge_base_url="",
        judge_api_key="",
        judge_model="",
        llm_model="generator-model",
    )
    judge = get_judge(settings)
    assert judge.base_url == "https://generator.invalid/v1"
    assert judge.api_key == "generator-key"
    assert judge.model == "generator-model"
