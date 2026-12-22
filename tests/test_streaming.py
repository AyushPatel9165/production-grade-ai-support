"""SSE streaming: event order, TTFT, and the retraction contract (API-05, EVAL-09).

Streaming cannot be made safe by post-checks alone - tokens, once sent, are sent.
The design answer is that the *gate* runs before the first token, the opening
characters are buffered, and the final `done` event always carries the
authoritative text plus a `retracted` flag.

Everything here is hermetic: no index, no network, no model download, so the suite
behaves the same on a laptop and in CI.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest
from app.config import get_settings
from app.core.gate import GroundingGate
from app.llm.base import ContextChunk, LLMRequest, LLMResult, get_llm
from app.services.chat import ChatError, ChatService
from app.store import open_store
from app.store.base import SearchHit
from fastapi.testclient import TestClient

# Assembled at runtime: it must trip our own post-check without looking like a
# credential to a secret scanner (gitleaks failed CI on the literal version).
FAKE_SECRET = "sk-" + "test" * 4


def kinds(events: list[dict[str, object]]) -> list[str]:
    return [str(event["event"]) for event in events]


# --------------------------------------------------------------------- stubs
class StubRetriever:
    """Returns one plausible hit without touching a store or an index."""

    def __init__(self, hits: list[SearchHit] | None = None) -> None:
        self._hits = hits if hits is not None else [make_hit()]

    def retrieve(
        self, query: str, mode: str = "hybrid", top_k: int = 5, include_debug: bool = False
    ):
        return StubResult(self._hits)


@dataclass
class StubResult:
    hits: list[SearchHit]
    timings_ms: dict[str, float] | None = None
    degraded: bool = False
    degraded_reason: str | None = None

    def __post_init__(self) -> None:
        if self.timings_ms is None:
            self.timings_ms = {"total": 1.0}


def make_hit() -> SearchHit:
    return SearchHit(
        chunk_id="c1",
        doc_id="fastapi-docs-en/tutorial/security/first-steps.md",
        score=0.9,
        rank=1,
        retriever="rrf",
        text="Add an API key header dependency to protect an endpoint.",
        title="Security - First Steps",
        section_path="Security > Check it",
        url="https://fastapi.tiangolo.com/tutorial/security/first-steps/",
    )


class PoisonLLM:
    """Streams a secret: the post-check must catch it after the tokens are sent."""

    name = "mock"
    model = "poison-v1"

    def generate(self, request: LLMRequest, prompt: str) -> LLMResult:
        return LLMResult("", None, self.model, 0, 0, 0.0, 0.0)

    def stream(self, request: LLMRequest, prompt: str):
        yield f"Here is the key: {FAKE_SECRET} and that is all. "
        yield "Rotate it by creating a new key first [1]."


class BrokenLLM:
    """Upstream failure mid-stream must degrade into an abstention."""

    name = "mock"
    model = "broken-v1"

    def generate(self, request: LLMRequest, prompt: str) -> LLMResult:
        raise RuntimeError("upstream down")

    def stream(self, request: LLMRequest, prompt: str):
        raise RuntimeError("upstream down")
        yield ""  # pragma: no cover - makes this a generator


def build_service(llm, gate: GroundingGate | None = None) -> ChatService:
    settings = get_settings().model_copy(update={"gate_use_cross_encoder": False})
    store = open_store(settings)
    gate = gate or GroundingGate(-1.0, -1.0, 0.0, 0.0, scorer=None)
    return ChatService(settings, store, StubRetriever(), llm, gate, canary="CANARY-TEST")


# ---------------------------------------------------------------- behaviour
def test_grounded_stream_emits_citations_then_deltas_then_done(chat) -> None:
    events = list(chat.handle_stream("cust-s1", None, "how do I rotate an api key?"))
    assert kinds(events)[0] == "meta"
    assert "citations" in kinds(events)
    assert "delta" in kinds(events)
    assert kinds(events)[-1] == "done"

    deltas = "".join(str(e["text"]) for e in events if e["event"] == "delta")
    done = events[-1]
    assert done["answer"]
    assert deltas.strip(), "a grounded answer must stream text"
    assert done["retracted"] is False
    assert done["citations"]


def test_stream_reports_the_same_gate_verdict_as_the_plain_turn(chat) -> None:
    """A streamed answer without its gate numbers is unauditable.

    The plain turn always recorded `response.gate`; the streaming path only did so
    when it abstained, so every grounded streamed answer reported `gate: {}`. That
    is the same class of bug as a calibrated-but-not-enforced threshold: the
    telemetry and the decision drift apart because only one path was updated.
    """
    events = list(chat.handle_stream("cust-s-gate", None, "how do I rotate an api key?"))
    done = events[-1]
    assert done["event"] == "done"
    gate = done["gate"]
    assert isinstance(gate, dict) and gate, "streamed answers must carry the gate verdict"
    for key in ("should_answer", "top1_relevance", "margin", "coverage"):
        assert key in gate, f"gate telemetry is missing {key}"
    assert done["confidence"], "confidence must be reported on the streaming path too"


def test_first_token_time_is_measured(chat) -> None:
    events = list(chat.handle_stream("cust-s2", None, "how do I rotate an api key?"))
    latency = events[-1]["latency_ms"]
    assert isinstance(latency, dict)
    assert "ttft" in latency
    assert float(latency["ttft"]) >= 0.0  # type: ignore[arg-type]
    assert float(latency["total"]) >= float(latency["ttft"])  # type: ignore[arg-type]


def test_abstention_streams_no_answer_tokens(chat) -> None:
    events = list(chat.handle_stream("cust-s3", None, "what is the capital of france?"))
    assert "delta" not in kinds(events), "an abstention must not stream generated text"
    abstain = next(e for e in events if e["event"] == "abstain")
    assert abstain["reason"] == "NO_RESULTS"
    assert events[-1]["abstained"] is True


def test_model_refusal_is_buffered_into_a_structured_abstention() -> None:
    """The first ~50 characters are held, so "I don't know" never reaches the client."""

    class RefusingLLM(PoisonLLM):
        def stream(self, request: LLMRequest, prompt: str):
            yield "I don't know"
            yield " - the documentation does not cover that."

    service = build_service(RefusingLLM())
    try:
        events = list(service.handle_stream("cust-refuse", None, "how do I rotate an api key?"))
        assert "delta" not in kinds(events)
        assert events[-1]["abstained"] is True
        assert events[-1]["abstain_reason"] == "NO_RESULTS"
    finally:
        service.store.close()


def test_stream_rejects_empty_message(chat) -> None:
    with pytest.raises(ChatError) as exc:
        list(chat.handle_stream("cust-s4", None, "  "))
    assert exc.value.code == "VALIDATION_ERROR"


def test_stream_session_ownership(chat) -> None:
    first = list(chat.handle_stream("cust-s5", None, "how do I rotate an api key?"))
    session_id = str(first[0]["session_id"])
    with pytest.raises(ChatError) as exc:
        list(chat.handle_stream("cust-other", session_id, "how do I rotate an api key?"))
    assert exc.value.code == "FORBIDDEN"


def test_tool_request_streams_pending_then_result(chat) -> None:
    events = list(chat.handle_stream("cust-s6", None, "What is the ticket status of TKT-0001?"))
    assert kinds(events)[-1] == "done"
    # A ticket request is routed deterministically in streaming mode, never silently
    # answered from documentation it does not have.
    assert "tool_result" in kinds(events)


def test_failed_postcheck_is_retracted_not_hidden() -> None:
    """A leaking answer arrives flagged, with the safe text in `done`."""
    service = build_service(PoisonLLM())
    try:
        events = list(service.handle_stream("cust-poison", None, "how do I rotate an api key?"))
        done = events[-1]
        assert done["retracted"] is True
        assert "sk-" not in str(done["answer"])
        assert done["abstained"] is True
        assert done["postcheck"]["passed"] is False  # type: ignore[index]
    finally:
        service.store.close()


def test_upstream_failure_degrades_to_an_abstention() -> None:
    service = build_service(BrokenLLM())
    try:
        events = list(service.handle_stream("cust-broken", None, "how do I rotate an api key?"))
        done = events[-1]
        assert done["degraded"] is True
        assert done["abstain_reason"] == "UPSTREAM_FAILURE"
        assert done["retracted"] is True
        assert "ticket" in str(done["answer"]).lower()
    finally:
        service.store.close()


def test_every_llm_adapter_exposes_stream() -> None:
    llm = get_llm("mock", get_settings())
    assert callable(llm.stream)
    deltas = list(
        llm.stream(
            LLMRequest(
                question="how do I add CORS",
                context=[
                    ContextChunk(
                        n=1,
                        doc_id="d",
                        title="t",
                        section_path="s",
                        text="Add CORSMiddleware so browsers accept cross-origin requests.",
                    )
                ],
            ),
            "prompt",
        )
    )
    assert deltas and isinstance(deltas[0], str)
    assert json.dumps(deltas)  # serialisable over SSE


# --------------------------------------------------------------------- HTTP
@pytest.fixture()
def stream_client(tmp_path, monkeypatch):
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "stream.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as client:
        yield client
    get_settings.cache_clear()


def test_sse_endpoint_streams_events(stream_client: TestClient) -> None:
    with stream_client.stream(
        "POST",
        "/v1/chat/stream",
        json={"message": "how do I rotate an api key"},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        body = "".join(response.iter_text())
    names = [line[7:] for line in body.splitlines() if line.startswith("event: ")]
    assert names[0] == "meta"
    assert names[-1] == "done"
    assert "abstain" in names  # empty index -> structured abstention, not a guess


def test_streaming_can_be_switched_off(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "off.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    monkeypatch.setenv("FEATURE_STREAMING", "false")
    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as client:
        response = client.post("/v1/chat/stream", json={"message": "hello there"})
    get_settings.cache_clear()
    assert response.status_code == 404
    assert response.json()["code"] == "FEATURE_DISABLED"
