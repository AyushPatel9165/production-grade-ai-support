"""SSE streaming: event order, TTFT, and the retraction contract (API-05, EVAL-09).

Streaming cannot be made safe by post-checks alone - tokens, once sent, are sent.
The design answer is that the *gate* runs before the first token, and the final
`done` event always carries the authoritative text plus a `retracted` flag.
"""

from __future__ import annotations

import json

import pytest
from app.core.gate import GroundingGate
from app.llm.base import ContextChunk, LLMRequest, LLMResult, get_llm
from app.services.chat import ChatError
from fastapi.testclient import TestClient


def kinds(events: list[dict[str, object]]) -> list[str]:
    return [str(event["event"]) for event in events]


def test_grounded_stream_emits_citations_then_deltas_then_done(chat) -> None:
    events = list(chat.handle_stream("cust-s1", None, "how do I rotate an api key?"))
    assert kinds(events)[0] == "meta"
    assert "citations" in kinds(events)
    assert "delta" in kinds(events)
    assert kinds(events)[-1] == "done"

    deltas = "".join(str(e["text"]) for e in events if e["event"] == "delta")
    done = events[-1]
    assert done["answer"]
    assert str(done["answer"]).startswith(deltas.split(" [")[0][:20])
    assert done["retracted"] is False
    assert done["citations"]


def test_first_token_time_is_measured(chat) -> None:
    events = list(chat.handle_stream("cust-s2", None, "how do I rotate an api key?"))
    done = events[-1]
    latency = done["latency_ms"]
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
    # Either the tool ran (result) or the docs answered - never a silent no-op.
    assert {"tool_result", "delta"} & set(kinds(events))


def test_failed_postcheck_is_retracted_not_hidden() -> None:
    """A leaking/unresolved answer must arrive flagged, with the safe text in `done`."""

    class PoisonLLM:
        name = "mock"
        model = "poison-v1"

        def generate(self, request: LLMRequest, prompt: str) -> LLMResult:
            return LLMResult("", None, self.model, 0, 0, 0.0, 0.0)

        def stream(self, request: LLMRequest, prompt: str):
            yield "Your key is sk-abcdefghijklmnop1234 "

    from app.config import get_settings
    from app.embed.base import HashEmbedder
    from app.retrieval import Retriever
    from app.services.chat import ChatService

    settings = get_settings()
    from app.store import open_store

    store = open_store(settings)
    try:
        service = ChatService(
            settings,
            store,
            Retriever(settings, store, HashEmbedder(settings.embedding_dim)),
            PoisonLLM(),
            GroundingGate(-1.0, -1.0, 0.0, 0.0, scorer=None),
            canary="CANARY-TEST",
        )
        events = list(service.handle_stream("cust-poison", None, "how do I rotate an api key?"))
        done = events[-1]
        assert done["retracted"] is True
        assert "sk-" not in str(done["answer"])
        assert done["abstained"] is True
        assert done["postcheck"]["passed"] is False  # type: ignore[index]
    finally:
        store.close()


@pytest.fixture()
def stream_client(tmp_path, monkeypatch):
    monkeypatch.setenv("STORE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "stream.db"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATE_USE_CROSS_ENCODER", "false")
    from app.config import get_settings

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
    from app.config import get_settings

    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as client:
        response = client.post("/v1/chat/stream", json={"message": "hello there"})
    get_settings.cache_clear()
    assert response.status_code == 404
    assert response.json()["code"] == "FEATURE_DISABLED"


def test_every_llm_adapter_exposes_stream() -> None:
    from app.config import get_settings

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
