"""Local Ollama adapter: same protocol, no key, no per-query cost (§10.6)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator

import httpx

from app.llm.base import LLMRequest, LLMResult
from app.llm.openai_client import LLMUnavailable


class OllamaLLM:
    name = "ollama"

    def __init__(
        self,
        model: str = "llama3.1",
        timeout_s: int = 60,
        base_url: str = "http://localhost:11434",
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.base_url = base_url.rstrip("/")

    def generate(self, request: LLMRequest, prompt: str) -> LLMResult:
        started = time.perf_counter()
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.0},
                },
                timeout=self.timeout_s,
            )
            response.raise_for_status()
            body = response.json()
        except Exception as exc:
            raise LLMUnavailable(f"ollama: {exc}") from exc

        return LLMResult(
            text=body.get("response", ""),
            tool_call=None,
            model=self.model,
            tokens_in=int(body.get("prompt_eval_count", 0)),
            tokens_out=int(body.get("eval_count", 0)),
            cost_usd=0.0,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )

    def stream(self, request: LLMRequest, prompt: str) -> Iterator[str]:
        """Newline-delimited JSON from /api/generate with `stream: true`."""
        try:
            with httpx.stream(
                "POST",
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": True,
                    "options": {"temperature": 0.0},
                },
                timeout=self.timeout_s,
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        body = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    piece = body.get("response")
                    if piece:
                        yield str(piece)
        except LLMUnavailable:
            raise
        except Exception as exc:
            raise LLMUnavailable(f"ollama stream failed: {exc}") from exc
