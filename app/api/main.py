"""FastAPI app: health, readiness and the retrieval debug endpoint (API-01, API-10, RET-10).

Phase 1 exposes retrieval only. `/v1/chat` arrives in Phase 2 together with the
grounding gate, citations and the tool flow - it is deliberately absent rather
than stubbed, so nothing can return an ungrounded answer.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import get_settings


class CitationOut(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    url: str
    quote: str = Field(description="verbatim chunk text (truncated)")
    score: float


class RetrievalResponse(BaseModel):
    query: str
    mode: str
    request_id: str
    latency_ms: float
    timings_ms: dict[str, float]
    degraded: bool
    degraded_reason: str | None
    params: dict[str, object]
    results: list[CitationOut]
    debug: dict[str, object] | None = None


class HealthOut(BaseModel):
    status: Literal["ok"]
    version: str
    env: str


class ReadyOut(BaseModel):
    status: Literal["ready", "not_ready"]
    backend: str
    documents: int
    chunks: int
    embedding_model: str
    detail: str | None = None


def _state(app: FastAPI) -> dict[str, Any]:
    return app.state.stack  # type: ignore[no-any-return]


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.embed.base import get_embedder
    from app.retrieval import Retriever
    from app.store import open_store

    settings = get_settings()
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    store = open_store(settings)
    app.state.stack = {
        "settings": settings,
        "store": store,
        "embedder": embedder,
        "retriever": Retriever(settings, store, embedder),
    }
    yield
    store.close()


app = FastAPI(
    title="DocPilot - AI support copilot",
    version=get_settings().app_version,
    description="Retrieval service (Phase 1). Grounded chat arrives in Phase 2.",
    lifespan=lifespan,
)


@app.get("/", tags=["ops"])
def root() -> dict[str, object]:
    """Human-friendly landing payload so the service is explorable in a browser."""
    settings = get_settings()
    return {
        "service": "DocPilot - AI support copilot",
        "phase": "1 - retrieval only",
        "version": settings.app_version,
        "store_backend": settings.store_backend,
        "endpoints": {
            "health": "/healthz",
            "readiness": "/readyz",
            "retrieval_debug": (
                "/v1/retrieval/debug?q=how+do+I+rotate+an+API+key&mode=hybrid&debug=true"
            ),
            "openapi": "/docs",
        },
        "not_built_yet": "POST /v1/chat (grounded answers, citations, tools) arrives in Phase 2",
    }


@app.get("/healthz", response_model=HealthOut, tags=["ops"])
def healthz() -> HealthOut:
    settings = get_settings()
    return HealthOut(status="ok", version=settings.app_version, env=settings.app_env)


@app.get("/readyz", response_model=ReadyOut, tags=["ops"])
def readyz() -> ReadyOut:
    stack = _state(app)
    store = stack["store"]
    settings = stack["settings"]
    try:
        counts = store.counts()  # type: ignore[attr-defined]
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"store unavailable: {exc}") from exc
    ready = counts["chunks"] > 0
    return ReadyOut(
        status="ready" if ready else "not_ready",
        backend=store.backend,  # type: ignore[attr-defined]
        documents=counts["documents"],
        chunks=counts["chunks"],
        embedding_model=str(settings.embedding_model),  # type: ignore[attr-defined]
        detail=None if ready else "index is empty - run `docpilot ingest`",
    )


@app.get("/v1/retrieval/debug", response_model=RetrievalResponse, tags=["retrieval"])
def retrieval_debug(
    q: str = Query(min_length=2, max_length=500, description="search query"),
    mode: Literal["dense", "hybrid", "hybrid_rerank"] = "hybrid_rerank",
    top_k: int = Query(default=5, ge=1, le=20),
    debug: bool = Query(default=True, description="include per-retriever ranks"),
) -> RetrievalResponse:
    stack = _state(app)
    if stack["store"].counts()["chunks"] == 0:  # type: ignore[attr-defined]
        raise HTTPException(status_code=503, detail="index is empty - run `docpilot ingest`")

    started = time.perf_counter()
    result = stack["retriever"].retrieve(q, mode=mode, top_k=top_k, include_debug=debug)
    elapsed = round((time.perf_counter() - started) * 1000, 2)

    return RetrievalResponse(
        query=result.query,
        mode=result.mode,
        request_id=f"req_{int(started * 1000)}",
        latency_ms=elapsed,
        timings_ms=result.timings_ms,
        degraded=result.degraded,
        degraded_reason=result.degraded_reason,
        params=result.params,
        results=[
            CitationOut(
                chunk_id=h.chunk_id,
                doc_id=h.doc_id,
                title=h.title,
                section_path=h.section_path,
                url=h.url,
                quote=h.text[:400],
                score=round(h.score, 6),
            )
            for h in result.hits
        ],
        debug=result.debug or None,
    )
