"""Provider-agnostic LLM interface (PRD D7, §10.6).

Three implementations exist so that nothing depends on a key being present:
`mock` (deterministic, extractive), `openai` (hosted) and `ollama` (local).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol

from app.core.text import estimate_tokens


@dataclass(frozen=True)
class ContextChunk:
    n: int
    doc_id: str
    title: str
    section_path: str
    text: str


@dataclass(frozen=True)
class ToolCallRequest:
    name: str
    arguments: dict[str, object]


@dataclass
class LLMRequest:
    question: str
    context: list[ContextChunk]
    history: list[dict[str, str]] = field(default_factory=list)
    tools: list[dict[str, object]] = field(default_factory=list)
    canary: str = ""
    tool_result: dict[str, object] | None = None
    max_words: int = 200


@dataclass
class LLMResult:
    text: str
    tool_call: ToolCallRequest | None
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: float
    finish_reason: str = "stop"
    # False when the model has no entry in the price table. Reporting 0.0 for an
    # unpriced model would be a fabricated zero, so the flag travels with the number.
    priced: bool = True


class LLMClient(Protocol):
    """Provider contract.

    `generate` is the authoritative, fully-checked path. `stream` yields text
    deltas for clients that want first-token latency; the caller still runs every
    post-check afterwards and treats its own accumulated text as provisional.

    Streaming does **not** carry tool calls: a tool call is a structured JSON
    object that only exists once the model has finished. State-changing actions
    are therefore routed deterministically (`core/tools/router.py`) in streaming
    mode, so no ticket is ever created on the strength of a half-received stream.
    """

    name: str
    model: str

    def generate(self, request: LLMRequest, prompt: str) -> LLMResult: ...

    def stream(self, request: LLMRequest, prompt: str) -> Iterator[str]: ...


def estimate_usage(
    prompt: str, output: str, price_in: float = 0.0, price_out: float = 0.0
) -> tuple[int, int, float]:
    """Token/cost accounting from a price table supplied by the adapter."""
    tokens_in = estimate_tokens(prompt)
    tokens_out = estimate_tokens(output)
    cost = tokens_in / 1_000_000 * price_in + tokens_out / 1_000_000 * price_out
    return tokens_in, tokens_out, round(cost, 8)


def get_llm(provider: str, settings: object):
    if provider == "mock":
        from app.llm.mock import MockLLM

        return MockLLM()
    if provider == "openai":
        from app.llm.openai_client import OpenAILLM

        return OpenAILLM(
            api_key=str(settings.openai_api_key),  # type: ignore[attr-defined]
            model=str(settings.llm_model),  # type: ignore[attr-defined]
            timeout_s=int(settings.llm_timeout_s),  # type: ignore[attr-defined]
            temperature=float(settings.llm_temperature),  # type: ignore[attr-defined]
            max_output_tokens=int(settings.llm_max_output_tokens),  # type: ignore[attr-defined]
            max_attempts=int(settings.llm_max_attempts),  # type: ignore[attr-defined]
            backoff_base_s=float(settings.llm_backoff_base_s),  # type: ignore[attr-defined]
            backoff_max_s=float(settings.llm_backoff_max_s),  # type: ignore[attr-defined]
            base_url=str(settings.openai_base_url),  # type: ignore[attr-defined]
        )
    if provider == "ollama":
        from app.llm.ollama_client import OllamaLLM

        return OllamaLLM(model=str(settings.llm_model), timeout_s=int(settings.llm_timeout_s))  # type: ignore[attr-defined]
    raise ValueError(f"unknown LLM_PROVIDER: {provider!r}")
