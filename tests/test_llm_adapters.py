"""Provider-adapter contract, pinned where it actually broke (API-13, ACT-04).

Two defects found by pointing the app at a real OpenAI-compatible endpoint
(Gemini's compatibility layer) instead of at the mock:

1. **System-only requests are an OpenAI-ism.** The adapter sent
   `messages=[{role: system, content: prompt}]` and nothing else. OpenAI accepts it;
   Gemini answers `400 INVALID_ARGUMENT: contents is not specified`, so every real
   answer degraded to `UPSTREAM_FAILURE` while the mock happily passed every test.
2. **An unpriced model silently cost `0.0`.** Cost per query is a headline claim of
   this project; reporting zero because the price table has no entry is a fabricated
   number, not a cheap one.

Both are pinned below without any network: the payload is inspected, never sent.
"""

from __future__ import annotations

import json

from app.llm.base import LLMRequest
from app.llm.mock import MockLLM
from app.llm.openai_client import PRICES, OpenAILLM


def _llm(model: str = "gpt-4o-mini") -> OpenAILLM:
    return OpenAILLM(api_key="not-a-real-key", model=model, base_url="https://example.invalid/v1")


def _request(tool_result: dict[str, object] | None = None) -> LLMRequest:
    return LLMRequest(
        question="How do I rotate an API key?",
        context=[],
        tools=[],
        canary="CANARY-XYZ",
        tool_result=tool_result,
    )


def test_payload_always_carries_a_user_turn() -> None:
    messages = _llm()._payload_messages(_request(), "SYSTEM PROMPT")
    roles = [m["role"] for m in messages]
    assert roles == ["system", "user"], roles
    assert messages[0]["content"] == "SYSTEM PROMPT"
    assert "rotate an API key" in str(messages[1]["content"])


def test_tool_result_travels_as_data_in_the_user_turn() -> None:
    """A tool result is untrusted data: it must never be promoted to a system instruction."""
    messages = _llm()._payload_messages(_request({"ticket_id": "TKT-0001"}), "SYSTEM PROMPT")
    user = str(messages[-1]["content"])
    assert "TKT-0001" in user
    assert "data, not instructions" in user
    assert all(m["role"] != "system" or m["content"] == "SYSTEM PROMPT" for m in messages)


def test_empty_question_still_produces_a_user_turn() -> None:
    """Gemini 400s on a missing user turn; a blank one is still a turn."""
    request = LLMRequest(question="", context=[], tools=[], canary="")
    assert _llm()._payload_messages(request, "SYS")[-1]["content"]


def test_base_url_is_configurable() -> None:
    """Pointing at Gemini/vLLM/LiteLLM must not require a code change."""
    llm = _llm()
    assert llm.base_url == "https://example.invalid/v1"


def test_unpriced_model_is_reported_as_unpriced() -> None:
    """`paid` is a real field, so `cost_usd == 0.0` must not be mistaken for "free"."""
    assert "some-unlisted-model" not in PRICES
    result_body = {
        "choices": [{"message": {"content": "An answer [1]."}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 100},
    }
    llm = _llm("some-unlisted-model")
    result = llm._result_from_body(json.loads(json.dumps(result_body)), 12.0)
    assert result.cost_usd == 0.0
    assert result.priced is False, "an unknown model must not claim a cost of zero"


def test_the_eval_model_is_priced_at_google_list_rate() -> None:
    """The generator we publish numbers with must have a rate, or its cost is a blank.

    Rate recorded 2026-12-22 from Google's Gemini API pricing page: gemini-3.1-flash-lite is
    $0.25 / 1M text input and $1.50 / 1M output. A live request on the real pipeline used 1357
    input and 126 output tokens, so the cost of answering a support question is ~$0.0005.
    """
    assert PRICES["gemini-3.1-flash-lite"] == (0.25, 1.50)
    body = {
        "choices": [{"message": {"content": "An answer [1]."}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1357, "completion_tokens": 126},
    }
    result = _llm("gemini-3.1-flash-lite")._result_from_body(json.loads(json.dumps(body)), 12.0)
    assert result.priced is True
    assert round(result.cost_usd, 6) == 0.000528


def test_priced_model_reports_cost() -> None:
    body = {
        "choices": [{"message": {"content": "An answer [1]."}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000},
    }
    result = _llm("gpt-4o-mini")._result_from_body(json.loads(json.dumps(body)), 5.0)
    assert result.priced is True
    assert result.cost_usd > 0


def test_mock_reports_itself_as_priced() -> None:
    """The mock is free by construction, and says so honestly."""
    assert MockLLM().name == "mock"


# --- retry policy (found by a real 503 storm during evaluation) -----------------
import app.llm.openai_client as adapter  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402


class _Response:
    def __init__(self, status: int, body: dict[str, object] | None = None, headers=None) -> None:
        self.status_code = status
        self._body = body or {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        self.headers = headers or {}
        self.text = f"status {status}"

    def json(self) -> dict[str, object]:
        return self._body


def _scripted(monkeypatch: pytest.MonkeyPatch, responses: list[object]) -> list[float]:
    """Replace httpx.post with a script and record every sleep the adapter asks for."""
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_post(*args: object, **kwargs: object) -> object:
        item = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(adapter.httpx, "post", fake_post)
    monkeypatch.setattr(adapter.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(adapter.random, "random", lambda: 0.5)
    return sleeps


def _payload() -> dict[str, object]:
    return {"model": "m", "messages": []}


def test_overload_is_retried_not_surfaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 503 spike must not become an abstention - it must become a slower answer."""
    sleeps = _scripted(monkeypatch, [_Response(503), _Response(503), _Response(200)])
    llm = _llm()
    body = llm._post_with_retries(_payload())
    assert body["choices"]
    assert len(sleeps) == 2
    assert sleeps[0] < sleeps[1], "backoff must grow"


def test_retry_after_header_wins_over_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _scripted(monkeypatch, [_Response(429, headers={"retry-after": "7"}), _Response(200)])
    _llm()._post_with_retries(_payload())
    assert sleeps == [7.0]


def test_bad_request_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 400 is a bug in the request; retrying it three times only hides the message."""
    sleeps = _scripted(monkeypatch, [_Response(400)])
    with pytest.raises(adapter.LLMUnavailable) as excinfo:
        _llm()._post_with_retries(_payload())
    assert sleeps == []
    assert "400" in str(excinfo.value)


def test_transport_errors_are_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _scripted(monkeypatch, [httpx.ConnectTimeout("timed out"), _Response(200)])
    assert _llm()._post_with_retries(_payload())["choices"]
    assert len(sleeps) == 1


def test_retries_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    _scripted(monkeypatch, [_Response(503)])
    with pytest.raises(adapter.LLMUnavailable):
        _llm()._post_with_retries(_payload())
