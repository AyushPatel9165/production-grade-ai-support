"""Claim-level faithfulness with an LLM judge (EVAL-07, EVAL-08).

Everything else in this repo measures the *harness*: retrieval ranks, gate decisions,
latency, whether citations point at gold documents. Faithfulness - "is each claim in
the answer actually supported by the chunk it cites" - cannot be measured that way.
The extractive mock generator copies sentences, so its faithfulness is 1.0 by
construction; a real generator can hallucinate fluently, and only a reader can tell.

This module is that reader. Design choices, all of them deliberate:

* **One question, one JSON object.** The judge returns `{"claims": [...]}` with a
  boolean per claim. Free-text verdicts cannot be aggregated and are not comparable
  run to run.
* **Claims are quoted verbatim** from the answer, so a number can always be traced
  back to the sentence it came from (`rows[].claim`).
* **Unsupported citations count as unsupported claims.** A claim that cites `[3]`
  when chunk 3 says something else is not faithful, even if the claim is true.
* **The judge is not trusted blindly.** Parse failures are recorded, not swallowed:
  a judge that answers garbage would otherwise report a flattering 1.0. The report
  always states the error rate and the model that judged.
* **Known bias, stated in every artifact:** using the same model as generator and
  judge inflates agreement (self-preference). The CLI warns when the two match.

The judge never touches the answering path - it reads finished answers after the
fact, so a broken judge can make a *measurement* wrong but can never make the
product wrong.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

JUDGE_PROMPT_VERSION = "judge_faithfulness_v1"

SYSTEM_PROMPT = """You are a strict grounding auditor for a retrieval-augmented support assistant.

You receive:
  QUESTION: the user's question.
  ANSWER: the assistant's answer. Inline markers like [1], [3] point at sources.
  SOURCES: the exact text of each cited source, each labelled with its number.

Your job: split ANSWER into atomic factual claims and decide, per claim, whether the
cited source text actually supports it.

Rules:
- A claim is "supported" only if a source says the same thing. Paraphrase is fine.
- If a claim cites [n] but source n does not say it, the claim is NOT supported.
- If a claim carries no citation at all, it is NOT supported (the answer must be grounded).
- Opinions, hedges and offers of help ("Would you like me to open a ticket?") are not
  factual claims: put them in "non_claims", never in "claims".
- Do not reward fluency. Do not reward length. Judge only support.
- Copy each claim verbatim from ANSWER so it can be found again.

Reply with JSON only, no prose, no code fences:
{"claims": [{"claim": "<verbatim sentence or clause>", "citations": [<numbers>],
             "supported": true|false, "why": "<8 words max>"}],
 "non_claims": ["<verbatim>", "..."]}"""


class JudgeError(RuntimeError):
    """The judge could not produce a usable verdict."""


@dataclass
class JudgeVerdict:
    claims: list[dict[str, Any]] = field(default_factory=list)
    non_claims: list[str] = field(default_factory=list)
    faithfulness: float | None = None
    n_claims: int = 0
    n_supported: int = 0
    latency_ms: float = 0.0
    error: str | None = None
    raw: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "faithfulness": self.faithfulness,
            "n_claims": self.n_claims,
            "n_supported": self.n_supported,
            "latency_ms": round(self.latency_ms, 1),
            "error": self.error,
            "claims": self.claims,
        }


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _retryable(exc: Exception) -> bool:
    """429 and 5xx are worth retrying; other 4xx are configuration errors."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return True  # JudgeError (unparseable reply) is worth one more, stricter attempt


def parse_verdict(raw: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract claims from a judge reply. Tolerant about prose, strict about shape."""
    text = _strip_code_fence(raw)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise JudgeError(f"no JSON object in judge reply: {raw[:120]!r}")
    try:
        body = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise JudgeError(f"judge reply is not valid JSON: {exc}") from exc
    claims = body.get("claims")
    if not isinstance(claims, list):
        raise JudgeError("judge reply has no 'claims' list")
    clean: list[dict[str, Any]] = []
    for item in claims:
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim") or "").strip()
        if not claim:
            continue
        clean.append(
            {
                "claim": claim[:400],
                "citations": [int(n) for n in (item.get("citations") or []) if str(n).isdigit()],
                "supported": bool(item.get("supported")),
                "why": str(item.get("why") or "")[:80],
            }
        )
    non_claims = [str(x)[:200] for x in (body.get("non_claims") or []) if str(x).strip()]
    return clean, non_claims


class LLMJudge:
    """OpenAI-compatible faithfulness judge. No SDK, one endpoint, one JSON object."""

    name = "llm_judge"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout_s: int = 60,
        max_output_tokens: int = 700,
        attempts: int = 4,
        backoff_base_s: float = 2.0,
        backoff_max_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.max_output_tokens = max_output_tokens
        self.attempts = attempts
        self.backoff_base_s = backoff_base_s
        self.backoff_max_s = backoff_max_s

    # ------------------------------------------------------------------ public
    def judge(
        self,
        question: str,
        answer: str,
        citations: list[dict[str, object]],
    ) -> JudgeVerdict:
        """Score one finished answer. Never raises: an unusable verdict carries `error`."""
        verdict = JudgeVerdict()
        if not answer.strip():
            verdict.error = "empty answer"
            return verdict

        user = self._render(question, answer, citations)
        started = time.perf_counter()
        last_error: str | None = None
        for attempt in range(self.attempts):
            try:
                raw = self._call(user, strict=attempt > 0)
                claims, non_claims = parse_verdict(raw)
                supported = [c for c in claims if c["supported"]]
                verdict = JudgeVerdict(
                    claims=claims,
                    non_claims=non_claims,
                    n_claims=len(claims),
                    n_supported=len(supported),
                    # No atomic claims (e.g. a pure abstention) is not a faithfulness
                    # failure and not a 1.0 either: it is not scorable.
                    faithfulness=round(len(supported) / len(claims), 4) if claims else None,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    raw=raw[:4000],
                )
                return verdict
            except (JudgeError, httpx.HTTPError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                # A 4xx that is not 429 will fail the same way forever (a wrong model name, a bad
                # key): spending the retry budget on it just makes the run slower and the error
                # later. Everything else backs off - free tiers rate-limit the judge hardest.
                if not _retryable(exc):
                    break
                if attempt < self.attempts - 1:
                    time.sleep(min(self.backoff_base_s * (2**attempt), self.backoff_max_s))
        verdict.error = last_error or "judge failed"
        verdict.latency_ms = (time.perf_counter() - started) * 1000
        return verdict

    # ----------------------------------------------------------------- private
    def _render(self, question: str, answer: str, citations: list[dict[str, object]]) -> str:
        blocks = []
        for citation in citations:
            blocks.append(
                f"[{citation.get('n')}] {citation.get('title')} — {citation.get('section_path')}\n"
                f"{str(citation.get('quote') or '')[:900]}"
            )
        sources = "\n\n".join(blocks) or "(the answer cites nothing)"
        return (
            f"QUESTION:\n{question}\n\nANSWER:\n{answer}\n\nSOURCES:\n{sources}\n\n"
            "Reply with the JSON object only."
        )

    def _call(self, user: str, *, strict: bool) -> str:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user if not strict else user + "\n\nJSON ONLY. No prose."},
        ]
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "messages": messages,
                "temperature": 0.0,
                "max_tokens": self.max_output_tokens,
            },
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        body = response.json()
        try:
            return str(body["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError) as exc:
            raise JudgeError(f"unexpected provider response: {str(body)[:120]}") from exc


def get_judge(settings: object) -> LLMJudge:
    """Build the judge from settings. `JUDGE_MODEL` falls back to the generator model."""
    api_key = str(getattr(settings, "judge_api_key", "")) or str(
        getattr(settings, "openai_api_key", "")
    )
    if not api_key:
        raise JudgeError("OPENAI_API_KEY (or JUDGE_API_KEY) is required for the LLM judge")
    model = str(getattr(settings, "judge_model", "") or getattr(settings, "llm_model", ""))
    return LLMJudge(
        base_url=str(
            getattr(settings, "judge_base_url", "")
            or getattr(settings, "openai_base_url", "https://api.openai.com/v1")
        ),
        api_key=api_key,
        model=model,
        timeout_s=int(getattr(settings, "llm_timeout_s", 60)),
        max_output_tokens=int(getattr(settings, "judge_max_output_tokens", 700)),
        attempts=int(getattr(settings, "judge_attempts", 4)),
        backoff_base_s=float(getattr(settings, "judge_backoff_base_s", 2.0)),
        backoff_max_s=float(getattr(settings, "judge_backoff_max_s", 30.0)),
    )
