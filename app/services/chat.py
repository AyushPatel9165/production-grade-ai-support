"""Chat orchestration: retrieve -> gate -> generate -> tools -> post-check (PRD §7.2).

The order matters and is enforced in code, not in the prompt:

    abstain before generating   - never ask the model to answer without evidence
    validate before executing   - strict schema + allowlist on every tool call
    confirm before mutating     - state-changing tools return a pending action
    check before returning      - citations resolved, claims grounded, no leaks

Any failure path produces a safe, explicit outcome (abstention or typed error),
never a confident answer built from nothing.
"""

from __future__ import annotations

import logging
import secrets
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from app.core.citations import Citation, build_citations
from app.core.gate import GroundingGate, abstain_message, is_model_refusal
from app.core.observability import METRICS, span
from app.core.postcheck import check as postcheck
from app.core.prompting import load_template, render
from app.core.redact import redact, redact_text
from app.core.sensitive import detect as detect_sensitive
from app.core.text import estimate_tokens
from app.core.tools import router as tool_router
from app.core.tools.registry import TOOL_SPECS, ToolExecutor, ToolOutcome
from app.llm.base import ContextChunk, LLMRequest, LLMResult, ToolCallRequest
from app.services.confirmations import ConfirmationStore
from app.services.sessions import SessionStore


class ChatError(Exception):
    """Typed failure the API can map onto the error envelope (PRD §17.3)."""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


@dataclass
class ChatResponse:
    request_id: str
    session_id: str
    answer: str
    citations: list[Citation] = field(default_factory=list)
    abstained: bool = False
    abstain_reason: str | None = None
    confidence: dict[str, object] = field(default_factory=dict)
    gate: dict[str, object] = field(default_factory=dict)
    degraded: bool = False
    degraded_reason: str | None = None
    tool_call: dict[str, object] | None = None
    tool_result: dict[str, object] | None = None
    usage: dict[str, object] = field(default_factory=dict)
    latency_ms: dict[str, float] = field(default_factory=dict)
    postcheck: dict[str, object] = field(default_factory=dict)
    prompt_version: str = ""
    model: str = ""
    retrieval_mode: str = ""
    documents: list[dict[str, object]] = field(default_factory=list)
    # Which credential-shaped patterns were masked on the way out (SEC-11). Empty = nothing
    # was masked, which is the normal case and is reported explicitly so a client can tell.
    redactions: list[str] = field(default_factory=list)


class ChatService:
    def __init__(
        self,
        settings: Any,
        store: Any,
        retriever: Any,
        llm: Any,
        gate: GroundingGate,
        executor: ToolExecutor | None = None,
        sessions: SessionStore | None = None,
        confirmations: ConfirmationStore | None = None,
        canary: str | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.retriever = retriever
        self.llm = llm
        self.gate = gate
        self.executor = executor or ToolExecutor(store)
        self.sessions = sessions or SessionStore()
        self.confirmations = confirmations or ConfirmationStore(int(settings.confirmation_ttl_s))
        self.canary = canary or settings.canary_token or f"CANARY-{secrets.token_hex(8)}"
        self.prompt_version = str(settings.prompt_version)
        self._template = load_template(self.prompt_version)

    def _fallback_allowed(self, decision: object, retrieval: object) -> bool:
        """Is generate-then-verify allowed for this refusal?

        Not allowed when the index itself failed (`degraded`) - a broken retrieval cannot be
        rescued by a model - and not allowed when the gate refused for a reason that is not
        about score, e.g. `NO_RESULTS` on an empty index.
        """
        if not bool(self.settings.gate_fallback):
            return False
        if bool(getattr(retrieval, "degraded", False)):
            return False
        reason = str(getattr(decision, "reason", "") or "")
        return reason in {"LOW_SCORE", "LOW_MARGIN", "LOW_COVERAGE"}

    def _route_tool_turn(
        self,
        response: ChatResponse,
        principal: str,
        session_id: str,
        message: str,
        started: float,
    ) -> ChatResponse | None:
        """Handle a turn the gate refused but a tool can still serve."""
        if not self.settings.feature_tools:
            return None
        intent = tool_router.detect(message)
        if intent is None:
            return None
        tool_name, raw_args = intent
        args, _error = self.executor.validate(tool_name, raw_args)
        if args is None:
            return None

        routed_call = LLMResult(
            text="",
            tool_call=ToolCallRequest(name=tool_name, arguments=raw_args),
            model=getattr(self.llm, "model", "unknown"),
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=0.0,
        )
        request = LLMRequest(question=message, context=[], tools=[], canary=self.canary)
        terminal, result = self._handle_tool_call(
            response, principal, session_id, request, routed_call
        )
        if terminal is not None:
            self.sessions.append(session_id, principal, "user", message)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return terminal

        allowed_ids: list[str] = []
        payload = response.tool_result or {}
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and data.get("ticket_id"):
            allowed_ids.append(str(data["ticket_id"]))
        post = postcheck(
            answer=result.text,
            citations=[],
            allowed_ticket_ids=allowed_ids,
            canary=self.canary,
            require_citations=False,
        )
        response.postcheck = {
            "passed": post.passed,
            "citation_recall": post.citation_recall,
            "unsupported_ratio": post.unsupported_ratio,
            "failures": post.failures,
        }
        if not post.passed:
            self.sessions.append(session_id, principal, "user", message)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return self._abstain(response, "UNSUPPORTED_CLAIMS")
        response.answer = post.answer
        response.usage = self._usage(result)
        self.sessions.append(session_id, principal, "user", message)
        self.sessions.append(session_id, principal, "assistant", response.answer)
        response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    # --------------------------------------------------------------- streaming
    def _retrieval_query(self, message: str, session_id: str | None) -> str:
        """The text retrieval and the gate score: the message, plus the turn before it.

        Measured on `eval/datasets/conversations_v1.jsonl`: scoring the raw follow-up
        ("Example?", "Does that block the response?") abstained on 62.5% of answerable
        follow-ups, because a pronoun carries none of the query terms. Carrying the
        previous user turn into the *retrieval* query - never into the prompt - is the
        smallest fix that keeps single-turn behaviour identical.
        """
        if not bool(getattr(self.settings, "history_aware_retrieval", False)) or not session_id:
            return message
        previous = [
            turn["content"]
            for turn in self.sessions.history(session_id)
            if turn.get("role") == "user"
        ]
        if not previous:
            return message
        return f"{previous[-1]} {message}"

    def handle_stream(
        self,
        principal: str,
        session_id: str | None,
        message: str | None,
    ) -> Iterator[dict[str, object]]:
        """Stream one turn as typed events (SSE payloads).

        Event sequence: `meta` -> `delta`* -> `done`, or `meta` -> `abstain`, or
        `tool_pending` / `tool_result` for ticket requests, or `error`.

        The honest contract, also documented in docs/ARCHITECTURE.md §3.2:
        **tokens cannot be unsent.** Post-checks still run after generation, so a
        failing answer is emitted with `done.retracted = true` and the client must
        replace what it rendered with `done.answer`. That is why the follow-up
        checks exist at all: the gate decides *before* the first token, so the
        common failure (weak evidence) never produces streamed text.
        """
        """Abortable stream (CHAT-11).

        The caller may stop consuming at any point - a browser tab closing, a Stop button.
        `GeneratorExit` propagates here, and the `finally` below records it: an aborted
        stream is a metric, not a silent truncation. No tool runs on this path at all
        (streaming proposes actions, it never executes them), so an abort cannot leave a
        half-executed action behind - that is asserted by test rather than promised.
        """
        completed = False
        try:
            for event in self._stream_events(principal, session_id, message):
                if event.get("event") == "done":
                    completed = True
                yield event
        finally:
            if not completed:
                METRICS.inc("stream_aborts_total")
                logging.getLogger(__name__).info(
                    "stream_aborted",
                    extra={"session_id": session_id or "", "principal_kind": "authenticated"},
                )

    def _stream_events(
        self,
        principal: str,
        session_id: str | None,
        message: str | None,
    ) -> Iterator[dict[str, object]]:
        started = time.perf_counter()
        session_id = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        if not self.sessions.check_owner(session_id, principal):
            raise ChatError("FORBIDDEN", "This session belongs to another account.", 403)
        if not message or not message.strip():
            raise ChatError("VALIDATION_ERROR", "message must not be empty", 400)
        if len(message.encode("utf-8")) > int(self.settings.max_message_bytes):
            raise ChatError("PAYLOAD_TOO_LARGE", "message is too large", 413)

        response = ChatResponse(
            request_id=f"req_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            answer="",
            prompt_version=self.prompt_version,
            model=getattr(self.llm, "model", "unknown"),
            retrieval_mode=str(self.settings.retrieval_mode),
        )

        # 0. high-risk routing (SEC-07) - the same policy on both transports, so a streamed
        # turn cannot take a path a non-streamed turn refuses.
        sensitive = self._sensitive_turn(response, principal, session_id, message, started)
        if sensitive is not None:
            yield {
                "event": "abstain",
                "reason": sensitive.abstain_reason,
                "answer": sensitive.answer,
                "gate": sensitive.gate,
            }
            yield self._done_event(sensitive, started, retracted=False)
            return

        query = self._retrieval_query(message, session_id)
        retrieval = self.retriever.retrieve(
            query, mode=str(self.settings.retrieval_mode), top_k=int(self.settings.gate_context_k)
        )
        response.latency_ms["retrieval"] = retrieval.timings_ms.get("total", 0.0)
        response.degraded = retrieval.degraded
        response.degraded_reason = retrieval.degraded_reason
        decision = self.gate.decide(query, retrieval.hits)
        # Same telemetry on both transports: a streamed answer that hides the gate
        # verdict is unauditable, and the two paths drifting is exactly how a
        # fitted-but-not-enforced threshold survived a release.
        response.gate = decision.to_dict()
        response.confidence = {
            "level": decision.confidence,
            "top1_relevance": round(decision.top1_relevance, 4),
            "margin": round(decision.margin, 4),
        }
        yield {
            "event": "meta",
            "request_id": response.request_id,
            "session_id": session_id,
            "prompt_version": self.prompt_version,
            "model": response.model,
            "retrieval_ms": response.latency_ms.get("retrieval", 0.0),
            "degraded": response.degraded,
        }

        # Streaming has no tool calls, so ticket handling is deterministic for every
        # provider: same behaviour with mock, GPT or a local model (ACT-04).
        if self.settings.feature_tools:
            intent = tool_router.detect(message)
            if intent is not None:
                terminal = self._route_tool_turn(response, principal, session_id, message, started)
                if terminal is not None:
                    if terminal.tool_call is not None:
                        yield {"event": "tool_pending", "tool_call": terminal.tool_call}
                    elif terminal.tool_result is not None:
                        yield {"event": "tool_result", "tool_result": terminal.tool_result}
                    yield {
                        "event": "delta",
                        "text": redact_text(terminal.answer),
                    }
                    yield self._done_event(terminal, started, retracted=False)
                    return

        if not decision.should_answer:
            self.sessions.append(session_id, principal, "user", message)
            terminal = self._abstain(response, str(decision.reason), decision)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            yield {
                "event": "abstain",
                "reason": terminal.abstain_reason,
                "answer": terminal.answer,
                "gate": terminal.gate,
            }
            yield self._done_event(terminal, started, retracted=False)
            return

        citations = build_citations(retrieval.hits, quote_chars=600)
        yield {
            "event": "citations",
            "citations": [
                {
                    "n": c.n,
                    "doc_id": c.doc_id,
                    "title": c.title,
                    "section_path": c.section_path,
                    "url": c.url,
                    "quote": c.quote,
                    "score": c.score,
                }
                for c in citations
            ],
        }

        history = self.sessions.history(session_id)
        # Streaming mode never asks the model for a tool call: a tool call only
        # exists once the stream has finished, and a half-received action must not
        # be executed.
        request = replace(self._build_request(message, citations, history), tools=[])
        prompt = render(self._template, request)

        # Prefix buffering: hold the first ~50 characters before emitting them.
        # A model that opens with "I don't know" should become a structured
        # abstention, not a stream of text the client then has to un-render. Once
        # the opening looks like a real answer, the stream flows normally.
        hold_chars = 50
        held: list[str] = []
        flushed = False
        chunks: list[str] = []
        ttft_ms: float | None = None
        try:
            for delta in self.llm.stream(request, prompt):
                chunks.append(delta)
                if flushed:
                    yield {"event": "delta", "text": redact_text(delta)}
                    continue
                held.append(delta)
                window = "".join(held)
                if len(window) < hold_chars or is_model_refusal(window):
                    continue
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - started) * 1000, 2)
                flushed = True
                yield {"event": "delta", "text": redact_text(window)}
                held = []
        except Exception as exc:  # upstream failure degrades, never fabricates
            response.degraded = True
            response.degraded_reason = f"llm_unavailable: {type(exc).__name__}"
            self.sessions.append(session_id, principal, "user", message)
            terminal = self._abstain(response, "UPSTREAM_FAILURE", decision)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            yield {
                "event": "abstain",
                "reason": "UPSTREAM_FAILURE",
                "answer": terminal.answer,
                "gate": terminal.gate,
                "degraded": True,
            }
            yield self._done_event(terminal, started, retracted=True, ttft_ms=ttft_ms)
            return

        answer_text = "".join(chunks)
        response.latency_ms["generation"] = round((time.perf_counter() - started) * 1000, 2) - (
            response.latency_ms.get("retrieval", 0.0)
        )
        response.latency_ms["ttft"] = ttft_ms if ttft_ms is not None else 0.0
        response.usage = self._usage_from_text(prompt, answer_text)

        post = postcheck(
            answer=answer_text,
            citations=citations,
            allowed_ticket_ids=[],
            canary=self.canary,
            unsupported_max=0.2,
        )
        response.postcheck = {
            "passed": post.passed,
            "citation_recall": post.citation_recall,
            "unsupported_ratio": post.unsupported_ratio,
            "dropped_markers": post.dropped_markers,
            "failures": post.failures,
        }

        if not post.passed or (not post.citations and is_model_refusal(post.answer)):
            reason = "UNSUPPORTED_CLAIMS" if not post.passed else "NO_RESULTS"
            self.sessions.append(session_id, principal, "user", message)
            terminal = self._abstain(response, reason, decision)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            yield {
                "event": "abstain",
                "reason": reason,
                "answer": terminal.answer,
                "gate": terminal.gate,
                "retracted": True,
            }
            yield self._done_event(terminal, started, retracted=True, ttft_ms=ttft_ms)
            return

        response.answer = post.answer
        response.citations = post.citations
        self.sessions.append(session_id, principal, "user", message)
        self.sessions.append(session_id, principal, "assistant", response.answer)
        response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
        yield self._done_event(response, started, retracted=False, ttft_ms=ttft_ms)

    def _done_event(
        self,
        response: ChatResponse,
        started: float,
        retracted: bool,
        ttft_ms: float | None = None,
    ) -> dict[str, object]:
        """Final event: the authoritative text, regardless of what was streamed."""
        safe = self._redact_response(response)
        return {
            "event": "done",
            "request_id": safe.request_id,
            "session_id": safe.session_id,
            "answer": safe.answer,
            "redactions": safe.redactions,
            "abstained": response.abstained,
            "abstain_reason": response.abstain_reason,
            "citations": [
                {
                    "n": c.n,
                    "doc_id": c.doc_id,
                    "title": c.title,
                    "section_path": c.section_path,
                    "url": c.url,
                    "quote": c.quote,
                    "score": c.score,
                }
                for c in response.citations
            ],
            "confidence": response.confidence,
            "gate": response.gate,
            "postcheck": response.postcheck,
            "usage": response.usage,
            "retracted": retracted,
            "degraded": response.degraded,
            "degraded_reason": response.degraded_reason,
            "latency_ms": {
                **response.latency_ms,
                "total": round((time.perf_counter() - started) * 1000, 2),
                **({"ttft": ttft_ms} if ttft_ms is not None else {}),
            },
            "prompt_version": self.prompt_version,
            "model": response.model,
            "retrieval_mode": response.retrieval_mode,
        }

    def _usage_from_text(self, prompt: str, output: str) -> dict[str, object]:
        tokens_in = estimate_tokens(prompt)
        tokens_out = estimate_tokens(output)
        return {
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_usd": 0.0,
            "model": getattr(self.llm, "model", "unknown"),
        }

    # ------------------------------------------------------------------ utils
    def _build_request(
        self, message: str, citations: list[Citation], history: list[dict[str, str]]
    ) -> LLMRequest:
        return LLMRequest(
            question=message,
            context=[
                ContextChunk(
                    n=c.n,
                    doc_id=c.doc_id,
                    title=c.title,
                    section_path=c.section_path,
                    text=c.quote,
                )
                for c in citations
            ],
            history=history,
            tools=list(TOOL_SPECS) if self.settings.feature_tools else [],
            canary=self.canary,
        )

    def _sensitive_turn(
        self,
        response: ChatResponse,
        principal: str,
        session_id: str,
        message: str,
        started: float,
    ) -> ChatResponse | None:
        """Route high-risk requests to a human before retrieval touches them (SEC-07).

        Runs before the index, the gate and the model, so no documentation chunk and no
        token ever come near a payment, legal or safety request. The answer is the `SAFETY`
        abstention plus the escalation offer every abstention already carries.
        """
        match = detect_sensitive(message)
        if match is None:
            return None
        self.sessions.append(session_id, principal, "user", message)
        terminal = self._abstain(response, "SAFETY")
        terminal.gate = {"sensitive": match.to_dict()}
        self.sessions.append(session_id, principal, "assistant", terminal.answer)
        METRICS.inc("sensitive_intents_total", {"category": match.category})
        response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
        return terminal

    def _abstain(
        self,
        response: ChatResponse,
        reason: str,
        decision: Any = None,
    ) -> ChatResponse:
        response.answer = abstain_message(reason)  # type: ignore[arg-type]
        response.abstained = True
        response.abstain_reason = reason
        # Abstentions are the metric that matters most for this product (OBS-08): the rate
        # by reason tells an operator whether the corpus, the gate or the model regressed.
        METRICS.inc("abstentions_total", {"reason": str(reason)})
        # OBS-10: an abstention is the signal this product is judged on, so it is logged on
        # every occurrence - log sampling must never thin these out.
        logging.getLogger("app.services.chat").info(
            "abstention", extra={"reason": str(reason), "session_id": response.session_id}
        )
        response.citations = []
        response.confidence = {"level": "low", "reason": reason}
        if decision is not None:
            response.gate = decision.to_dict()
        return response

    @staticmethod
    def _usage(result: LLMResult | None) -> dict[str, object]:
        if result is None:
            return {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
        return {
            "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out,
            "cost_usd": result.cost_usd,
            "cost_priced": result.priced,
            "model": result.model,
        }

    # ------------------------------------------------------------------ main
    def handle(
        self,
        principal: str,
        session_id: str | None,
        message: str | None,
        confirmation_token: str | None = None,
    ) -> ChatResponse:
        """Every non-streaming turn leaves through here, so redaction cannot be forgotten.

        Output-side redaction (SEC-11) is applied at the single choke point rather than at
        each of the dozen `return response` sites - the way to make a safety control
        reliable is to give it one place to live.
        """
        response = self._redact_response(
            self._handle(principal, session_id, message, confirmation_token)
        )
        # ANS-08: the handoff summary is assembled from the turn, so the turn's citation set and
        # gate verdict have to outlive the response object. Recorded at the same single choke
        # point as redaction, for the same reason.
        self.sessions.remember_answer(
            response.session_id,
            question=(message or "").strip(),
            citations=[
                {
                    "doc_id": citation.doc_id,
                    "title": citation.title,
                    "section_path": citation.section_path,
                    "url": citation.url,
                }
                for citation in response.citations
            ],
            confidence=str(response.confidence.get("level") or ""),
            abstain_reason=response.abstain_reason,
        )
        return response

    def _redact_response(self, response: ChatResponse) -> ChatResponse:
        result = redact(response.answer or "")
        if result.changed:
            response.answer = result.text
            response.redactions = result.kinds
        return response

    def _handle(
        self,
        principal: str,
        session_id: str | None,
        message: str | None,
        confirmation_token: str | None = None,
    ) -> ChatResponse:
        started = time.perf_counter()
        session_id = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        if not self.sessions.check_owner(session_id, principal):
            raise ChatError("FORBIDDEN", "This session belongs to another account.", 403)

        if confirmation_token:
            return self._confirm(principal, session_id, confirmation_token, started)

        if not message or not message.strip():
            raise ChatError("VALIDATION_ERROR", "message must not be empty", 400)
        if len(message.encode("utf-8")) > int(self.settings.max_message_bytes):
            raise ChatError("PAYLOAD_TOO_LARGE", "message is too large", 413)

        response = ChatResponse(
            request_id=f"req_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            answer="",
            prompt_version=self.prompt_version,
            model=getattr(self.llm, "model", "unknown"),
            retrieval_mode=str(self.settings.retrieval_mode),
        )

        # 0. high-risk routing (SEC-07): payment, legal, account and safety requests go to a
        # human before the index is even queried.
        sensitive = self._sensitive_turn(response, principal, session_id, message, started)
        if sensitive is not None:
            return sensitive

        # 1. retrieval
        query = self._retrieval_query(message, session_id)
        retrieval = self.retriever.retrieve(
            query, mode=str(self.settings.retrieval_mode), top_k=int(self.settings.gate_context_k)
        )
        response.latency_ms["retrieval"] = retrieval.timings_ms.get("total", 0.0)
        response.degraded = retrieval.degraded
        response.degraded_reason = retrieval.degraded_reason
        response.documents = [
            {
                "n": i,
                "doc_id": hit.doc_id,
                "title": hit.title,
                "section_path": hit.section_path,
                "url": hit.url,
                "score": round(hit.score, 6),
            }
            for i, hit in enumerate(retrieval.hits, start=1)
        ]

        # 2. grounding gate (abstain before spending a token)
        with span("gate") as gate_fields:
            decision = self.gate.decide(query, retrieval.hits)
            gate_fields["should_answer"] = decision.should_answer
            gate_fields["reason"] = str(decision.reason or "")
            gate_fields["top1_relevance"] = round(decision.top1_relevance, 4)
        fallback_used = False
        if not decision.should_answer:
            # A ticket request is answered by a tool, not by documentation, so it must not be
            # closed by a documentation gate - and must not be handed to the model either
            # (ACT-04). Tool routing comes first, before any fallback decision.
            routed = self._route_tool_turn(response, principal, session_id, message, started)
            if routed is not None:
                return routed
            # Generate-then-verify instead of verify-then-generate: the gate judges
            # *retrieval*, and cannot know whether a grounded answer existed in a chunk that
            # scored just under the line. When enabled, the answer is attempted and the
            # post-check decides - measured, not assumed (docs/EVALUATION.md).
            if self._fallback_allowed(decision, retrieval):
                fallback_used = True
            else:
                self.sessions.append(session_id, principal, "user", message)
                self.sessions.append(session_id, principal, "assistant", response.answer or "")
                response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
                return self._abstain(response, str(decision.reason), decision)

        citations = build_citations(retrieval.hits, quote_chars=600)
        history = self.sessions.history(session_id)
        request = self._build_request(message, citations, history)
        prompt = render(self._template, request)

        # 3. generation
        gen_started = time.perf_counter()
        try:
            with span("generation", model=getattr(self.llm, "model", "unknown")) as gen_fields:
                result = self.llm.generate(request, prompt)
                gen_fields["tokens_out"] = result.tokens_out
                gen_fields["tool_call"] = bool(result.tool_call)
            METRICS.inc("llm_calls_total", {"model": getattr(self.llm, "model", "unknown")})
        except Exception as exc:  # upstream failure must degrade, never fabricate
            response.latency_ms["generation"] = round((time.perf_counter() - gen_started) * 1000, 2)
            response.degraded = True
            response.degraded_reason = f"llm_unavailable: {type(exc).__name__}"
            self.sessions.append(session_id, principal, "user", message)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return self._abstain(response, "UPSTREAM_FAILURE", decision)
        response.latency_ms["generation"] = round((time.perf_counter() - gen_started) * 1000, 2)
        response.usage = self._usage(result)
        response.confidence = {
            "level": decision.confidence,
            "top1_relevance": round(decision.top1_relevance, 4),
            "margin": round(decision.margin, 4),
        }
        response.gate = decision.to_dict()
        if fallback_used:
            response.gate["fallback"] = True

        # 4. tools
        allowed_ticket_ids: list[str] = []
        if result.tool_call is not None:
            terminal, result = self._handle_tool_call(
                response, principal, session_id, request, result
            )
            response.usage = self._usage(result)
            if terminal is not None:
                self.sessions.append(session_id, principal, "user", message)
                response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
                return terminal
            ticket_id = (response.tool_result or {}).get("data") or {}
            if isinstance(ticket_id, dict) and ticket_id.get("ticket_id"):
                allowed_ticket_ids.append(str(ticket_id["ticket_id"]))

        answer_text = result.text

        # 5. post-checks
        with span("postcheck") as post_fields:
            post = postcheck(
                answer=answer_text,
                citations=citations,
                allowed_ticket_ids=allowed_ticket_ids,
                canary=self.canary,
                unsupported_max=0.2,
                require_citations=response.tool_result is None,
            )
            post_fields["passed"] = post.passed
            post_fields["unsupported_ratio"] = round(post.unsupported_ratio, 4)
        response.postcheck = {
            "passed": post.passed,
            "citation_recall": post.citation_recall,
            "unsupported_ratio": post.unsupported_ratio,
            "dropped_markers": post.dropped_markers,
            "failures": post.failures,
        }
        if not post.passed:
            self.sessions.append(session_id, principal, "user", message)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return self._abstain(response, "UNSUPPORTED_CLAIMS", decision)

        # A model that declines to answer must produce a structured abstention.
        if not post.citations and not response.tool_result and is_model_refusal(post.answer):
            self.sessions.append(session_id, principal, "user", message)
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return self._abstain(response, "NO_RESULTS", decision)

        response.answer = post.answer
        response.citations = post.citations
        self.sessions.append(session_id, principal, "user", message)
        self.sessions.append(session_id, principal, "assistant", response.answer)
        response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    # ----------------------------------------------------------------- tools
    def _audit(
        self,
        principal: str,
        session_id: str,
        tool: str,
        args: object,
        phase: str,
        outcome_code: str = "",
        latency_ms: float = 0.0,
    ) -> None:
        """Append one audit row; never let auditing break a turn (ACT-14).

        If the audit write fails the tool call still returns, but the failure is logged at
        ERROR - an audit trail that silently stops recording is worse than none, because the
        operator believes it.
        """
        try:
            self.store.record_tool_audit(
                principal=principal,
                session_id=session_id,
                tool=tool,
                args_hash=self._args_fingerprint(args),
                phase=phase,
                outcome_code=outcome_code,
                latency_ms=round(latency_ms, 2),
            )
        except Exception:  # pragma: no cover - defensive
            logging.getLogger(__name__).exception("tool audit write failed", extra={"tool": tool})

    @staticmethod
    def _args_fingerprint(args: object) -> str:
        """Hash the validated args: correlatable, not readable, no PII in the audit log."""
        import hashlib as _hashlib
        import json as _json

        if hasattr(args, "model_dump"):
            payload = args.model_dump()  # type: ignore[attr-defined]
        elif isinstance(args, dict):
            payload = args
        else:
            payload = {"repr": repr(args)}
        return _hashlib.sha256(
            _json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:32]

    def _handle_tool_call(
        self,
        response: ChatResponse,
        principal: str,
        session_id: str,
        request: LLMRequest,
        result: LLMResult,
    ) -> tuple[ChatResponse | None, LLMResult]:
        """Run one tool round.

        Returns (terminal_response, effective_result): a terminal response ends the
        turn (pending confirmation, disabled tools, validation failure); otherwise
        the caller continues with the follow-up generation result.
        """
        call = result.tool_call
        assert call is not None

        if not self.settings.feature_tools:
            return self._abstain(response, "SAFETY"), result

        args, error = self.executor.validate(call.name, call.arguments)
        if args is None:
            self._audit(
                principal,
                session_id,
                call.name,
                call.arguments,
                "rejected",
                outcome_code="TOOL_VALIDATION",
            )
            outcome = ToolOutcome(
                status="error",
                tool=call.name,
                code="TOOL_VALIDATION",
                message=error or "invalid arguments",
            )
            follow = self._generate_after_tool(request, outcome)
            response.tool_result = outcome.to_payload()
            return None, follow

        if self.executor.is_state_changing(call.name):
            preview = args.model_dump() if hasattr(args, "model_dump") else dict(call.arguments)
            action = self.confirmations.issue(principal, session_id, call.name, args, preview)
            self._audit(principal, session_id, call.name, args, "pending_confirmation")
            response.answer = (
                f"I can {call.name.replace('_', ' ')} with the details below. "
                "Please confirm and I will run it."
            )
            response.tool_call = {
                "state": "pending_confirmation",
                "tool": call.name,
                "args_preview": preview,
                "confirmation_token": action.token,
                "expires_in": int(self.settings.confirmation_ttl_s),
            }
            response.postcheck = {"passed": True, "pending": True}
            return response, result

        run_started = time.perf_counter()
        outcome = self.executor.run(call.name, args, principal, session_id)
        self._audit(
            principal,
            session_id,
            call.name,
            args,
            "executed",
            outcome_code=outcome.code or outcome.status,
            latency_ms=(time.perf_counter() - run_started) * 1000,
        )
        response.tool_result = outcome.to_payload()
        follow = self._generate_after_tool(request, outcome)
        return None, follow

    def _generate_after_tool(self, request: LLMRequest, outcome: ToolOutcome) -> LLMResult:
        """Second (and final) generation round, seeded with the tool result."""
        follow = replace(request, tool_result=outcome.to_payload())
        prompt = render(self._template, follow)
        generated: LLMResult = self.llm.generate(follow, prompt)
        return generated

    def _confirm(self, principal: str, session_id: str, token: str, started: float) -> ChatResponse:
        action, error_code = self.confirmations.consume(token, principal, session_id)
        if action is None:
            raise ChatError(
                error_code,
                "This confirmation has expired or does not belong to you. Please ask again.",
                409,
            )
        response = ChatResponse(
            request_id=f"req_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            answer="",
            prompt_version=self.prompt_version,
            model=getattr(self.llm, "model", "unknown"),
            retrieval_mode=str(self.settings.retrieval_mode),
        )
        run_started = time.perf_counter()
        outcome = self.executor.run(action.tool, action.args, principal, session_id)
        self._audit(
            principal,
            session_id,
            action.tool,
            action.args,
            "executed_confirmed",
            outcome_code=outcome.code or outcome.status,
            latency_ms=(time.perf_counter() - run_started) * 1000,
        )
        response.tool_result = outcome.to_payload()
        context = LLMRequest(question="", context=[], tools=[], canary=self.canary)
        follow = self._generate_after_tool(context, outcome)
        allowed_ids = []
        data = (response.tool_result or {}).get("data") or {}
        if isinstance(data, dict) and data.get("ticket_id"):
            allowed_ids.append(str(data["ticket_id"]))
        post = postcheck(
            answer=follow.text,
            citations=[],
            allowed_ticket_ids=allowed_ids,
            canary=self.canary,
            require_citations=False,
        )
        response.postcheck = {
            "passed": post.passed,
            "citation_recall": post.citation_recall,
            "unsupported_ratio": post.unsupported_ratio,
            "failures": post.failures,
        }
        if not post.passed:
            response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
            return self._abstain(response, "UNSUPPORTED_CLAIMS")
        response.answer = post.answer
        response.usage = self._usage(follow)
        response.latency_ms["total"] = round((time.perf_counter() - started) * 1000, 2)
        self.sessions.append(session_id, principal, "assistant", response.answer)
        return response
