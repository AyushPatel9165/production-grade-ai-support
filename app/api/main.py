"""FastAPI application: grounded chat, streaming, retrieval debug, tickets, UI.

`POST /v1/chat` and `/v1/chat/stream` are the product surface; `/v1/retrieval/debug`
exists so a miss can be explained instead of guessed at. The three HTML pages in
`app/api/static/` are the human surface and are served from the same process, so a
deploy never needs a second web server (deploy/DEPLOY.md §2).
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.api.schemas import (
    ChatRequestBody,
    ChatResponseBody,
    CitationOut,
    DocumentUploadBody,
    ErrorBody,
    EscalateTicketBody,
    FeedbackBody,
    FeedbackOut,
    OpsSummaryOut,
    ReindexOut,
    SessionMessagesOut,
    SummaryBody,
    TicketOut,
    ToolCallOut,
)
from app.api.security import Authenticator, Principal, RateLimiter, require_scope
from app.config import get_settings
from app.core.observability import (
    LOG_SAMPLER,
    METRICS,
    REQUEST_ID,
    configure_logging,
)
from app.core.tools.schemas import EscalateArgs

configure_logging(get_settings().log_level)
logger = logging.getLogger(__name__)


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
    llm_provider: str
    detail: str | None = None


def _stack(app: FastAPI) -> dict[str, Any]:
    return app.state.stack  # type: ignore[no-any-return]


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.core.gate import GroundingGate
    from app.embed.base import get_embedder
    from app.llm.base import get_llm
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.services.chat import ChatService
    from app.store import open_store

    settings = get_settings()
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    store = open_store(settings)
    retriever = Retriever(settings, store, embedder)
    # The gate uses the cross-encoder as a relevance scorer even when reranking
    # of the result order is disabled: two different questions, one model.
    scorer = (
        CrossEncoderReranker(str(settings.rerank_model))
        if settings.gate_use_cross_encoder
        else None
    )
    gate = GroundingGate(
        relevance_min=float(settings.gate_relevance_min),
        top1_min=float(settings.gate_top1_min),
        margin_min=float(settings.gate_margin_min),
        coverage_min=float(settings.gate_coverage_min),
        scorer=scorer,
    )
    llm = get_llm(str(settings.llm_provider), settings)
    service = ChatService(settings, store, retriever, llm, gate)

    app.state.stack = {
        "settings": settings,
        "store": store,
        "embedder": embedder,
        "retriever": retriever,
        "gate": gate,
        "llm": llm,
        "service": service,
        # Shared handles for the PRD §17.1 routes that are not chat turns: session history and
        # the HTTP form of ticket escalation must see the *same* stores the chat path uses,
        # otherwise the two surfaces disagree about who owns a session or a ticket.
        "sessions": service.sessions,
        "tools": service.executor.tools,
    }
    # OBS-10: the sampling policy is configuration, and it is announced at startup so an
    # operator reading the logs knows whether they are seeing all of them.
    LOG_SAMPLER.rate = float(settings.log_sample_rate)
    if LOG_SAMPLER.rate < 1.0:
        logger.info(
            "log sampling active rate=%.2f (errors and abstentions are always retained)",
            LOG_SAMPLER.rate,
        )
    # A configuration footgun worth naming out loud: GATE_MARGIN_MIN is fitted against
    # cross-encoder scores (0..1-ish, e.g. measured margin 0.80 on a good question). With the
    # reranker switched off, the same threshold is applied to fused retriever scores around
    # 0.03, so *every* question falls below it and the service abstains on everything while
    # looking perfectly healthy. Found by driving the API over HTTP with the flag off.
    if not settings.gate_use_cross_encoder and settings.gate_margin_min > 0:
        logger.warning(
            "GATE_MARGIN_MIN=%.2f with GATE_USE_CROSS_ENCODER=false: the threshold is fitted "
            "against cross-encoder scores, so on retriever scores it abstains on everything - "
            "set GATE_MARGIN_MIN=0 for an offline/reranker-free run",
            settings.gate_margin_min,
        )
        METRICS.inc("config_warnings_total")
    app.state.auth = Authenticator(str(settings.auth_api_keys), str(settings.app_env))
    app.state.limiter = RateLimiter()
    logger.info(
        "startup complete env=%s backend=%s llm=%s gate>%.2f canary=%s",
        settings.app_env,
        store.backend,
        llm.name,
        settings.gate_relevance_min,
        "set" if service.canary else "unset",
    )
    yield
    store.close()


app = FastAPI(
    title="Production-Grade AI Support - AI support copilot",
    version=get_settings().app_version,
    description=(
        "Grounded support assistant: hybrid retrieval, citations, abstention and "
        "confirmation-gated ticket tools."
    ),
    lifespan=lifespan,
)


# ---------------------------------------------------------------- error shapes
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail: dict[str, Any] = exc.detail if isinstance(exc.detail, dict) else {}
    body = ErrorBody(
        code=str(detail.get("code") or _status_code(exc.status_code)),
        message=str(detail.get("message") or exc.detail),
        request_id=getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}"),
        details={k: v for k, v in detail.items() if k not in {"code", "message"}},
    )
    headers = getattr(exc, "headers", None) or {}
    return JSONResponse(status_code=exc.status_code, content=body.model_dump(), headers=headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    body = ErrorBody(
        code="VALIDATION_ERROR",
        message="request failed schema validation",
        request_id=getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}"),
        details={"errors": exc.errors()[:5]},
    )
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=body.model_dump())


def _status_code(code: int) -> str:
    return {
        400: "VALIDATION_ERROR",
        401: "UNAUTHENTICATED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFIRMATION_REQUIRED",
        413: "PAYLOAD_TOO_LARGE",
        429: "RATE_LIMITED",
        500: "INTERNAL",
        503: "DEPENDENCY_UNAVAILABLE",
        504: "UPSTREAM_TIMEOUT",
    }.get(code, "INTERNAL")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = f"req_{uuid.uuid4().hex[:12]}"
    request.state.request_id = request_id
    # The id travels in a context var so a log written deep inside retrieval still belongs
    # to this request without threading the id through every signature (OBS-02, OBS-07).
    token = REQUEST_ID.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        METRICS.observe("http_request_ms", elapsed_ms)
        REQUEST_ID.reset(token)
    response.headers["X-Request-ID"] = request_id
    route = request.url.path
    METRICS.inc("http_requests_total", {"route": route, "status": str(response.status_code)})
    # OBS-10: the counters above are exact for every request; only the log line is sampled,
    # and never for a 4xx/5xx - the one request you need at 3am is the one that failed.
    if LOG_SAMPLER.should_log(response.status_code):
        logger.info(
            "http_request",
            extra={
                "route": route,
                "method": request.method,
                "status": response.status_code,
                "latency_ms": round(elapsed_ms, 2),
                "request_id": request_id,
            },
        )
    return response


# --------------------------------------------------------------------- routes
STATIC_DIR = Path(__file__).parent / "static"

# Static assets (css/js) are mounted, the three pages get clean URLs below.
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    """The product page, not JSON: `/` is what a human opens first."""
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/chat", include_in_schema=False)
def chat_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "chat.html", media_type="text/html")


@app.get("/dashboard", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "dashboard.html", media_type="text/html")


@app.get("/explorer", include_in_schema=False)
def explorer_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "explorer.html", media_type="text/html")


@app.get("/metrics", include_in_schema=False)
def metrics_endpoint() -> Response:
    """Prometheus text format (OBS-09). Process-local on purpose - see observability.py."""
    return Response(content=METRICS.render(), media_type="text/plain; version=0.0.4")


@app.get("/v1", tags=["ops"])
def api_index() -> dict[str, object]:
    """Machine-readable map of the service. `/` is the human page."""
    settings = get_settings()
    return {
        "service": "Production-Grade AI Support - AI support copilot",
        "phase": "2 - grounded chat, citations, abstention, ticket tools",
        "version": settings.app_version,
        "store_backend": settings.store_backend,
        "llm_provider": settings.llm_provider,
        "endpoints": {
            "ui_home": "/",
            "ui_chat": "/chat",
            "ui_retrieval": "/explorer",
            "health": "/healthz",
            "readiness": "/readyz",
            "chat": "POST /v1/chat",
            "chat_stream": "POST /v1/chat/stream (SSE)",
            "retrieval_debug": "/v1/retrieval/debug?q=how+do+I+rotate+an+API+key&mode=hybrid",
            "tickets": "/v1/tickets/{ticket_id}",
            "openapi": "/docs",
        },
    }


@app.get("/healthz", response_model=HealthOut, tags=["ops"])
def healthz() -> HealthOut:
    settings = get_settings()
    return HealthOut(status="ok", version=settings.app_version, env=settings.app_env)


@app.get("/readyz", response_model=ReadyOut, tags=["ops"])
def readyz() -> ReadyOut:
    """Real dependency probe: this asks the store a question, it does not report intent.

    AC-20: with Postgres stopped, `counts()` raises and this returns 503 - which is exactly
    what a load balancer needs to see in order to stop sending traffic to the pod. A readiness
    check that only says "the process is up" keeps a broken replica in rotation.
    """
    stack = _stack(app)
    store = stack["store"]
    settings = stack["settings"]
    try:
        counts = store.counts()
    except Exception as exc:
        METRICS.inc("readiness_failures_total")
        raise HTTPException(
            status_code=503,
            detail={"code": "DEPENDENCY_UNAVAILABLE", "message": f"{store.backend}: {exc}"},
        ) from exc
    ready = counts["chunks"] > 0
    return ReadyOut(
        status="ready" if ready else "not_ready",
        backend=store.backend,
        documents=counts["documents"],
        chunks=counts["chunks"],
        embedding_model=str(settings.embedding_model),
        llm_provider=str(settings.llm_provider),
        detail=None if ready else "index is empty - run `production-grade-ai-support ingest`",
    )


@app.get("/v1/admin/documents", tags=["admin"])
def admin_list_documents(
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    include_retired: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict[str, object]:
    """List what is in the index, including retired pages (KB-08).

    Read-only and admin-scoped: the knowledge base is the thing the answers are made of, so
    "what is actually in there" is an operational question, not a customer one.
    """
    store = _stack(app)["store"]
    rows = store.list_documents(include_retired=include_retired, limit=limit)
    return {"count": len(rows), "documents": rows}


@app.post("/v1/admin/documents", tags=["admin"])
def admin_upload_document(
    request: Request,
    body: DocumentUploadBody,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> dict[str, object]:
    """Write one Markdown page into the corpus and index it immediately (KB-08)."""
    from app.embed.base import get_embedder
    from app.ingest import ingest_document

    settings = _stack(app)["settings"]
    _enforce_rate_limit(request, principal, "admin", 10, 60)
    store = _stack(app)["store"]
    root = Path(settings.data_dir) / str(settings.corpus_set_id)
    target = (root / body.path).resolve()
    if root.resolve() not in target.parents:
        raise HTTPException(
            status_code=400,
            detail={"code": "VALIDATION_ERROR", "message": "path escapes the corpus directory"},
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    try:
        report = ingest_document(settings, store, embedder, body.path)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=400, detail={"code": "VALIDATION_ERROR", "message": str(exc)}
        ) from exc
    METRICS.inc("admin_document_uploads_total")
    return {"path": body.path, **report.__dict__}


@app.post("/v1/admin/documents/{doc_id:path}/retire", tags=["admin"])
def admin_retire_document(
    doc_id: str, principal: Annotated[Principal, Depends(require_scope("admin"))]
) -> dict[str, object]:
    """Soft-delete a page: its chunks stop being retrievable, nothing is destroyed (KB-15)."""
    store = _stack(app)["store"]
    retired = store.retire_document(doc_id)
    return {"doc_id": doc_id, "chunks_retired": retired}


@app.post("/v1/admin/documents/{doc_id:path}/restore", tags=["admin"])
def admin_restore_document(
    doc_id: str, principal: Annotated[Principal, Depends(require_scope("admin"))]
) -> dict[str, object]:
    store = _stack(app)["store"]
    return {"doc_id": doc_id, "chunks_restored": store.restore_document(doc_id)}


@app.get("/v1/ops/audit", tags=["ops"])
def ops_audit(
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    limit: int = Query(default=25, ge=1, le=200),
) -> dict[str, object]:
    """Recent tool invocations, newest first (ACT-14).

    Admin scope: this is the trail that answers "who asked for that ticket to be created,
    and did they confirm it?" - it is not customer-visible.
    """
    store = _stack(app)["store"]
    rows = store.list_tool_audit(limit=limit)
    return {"count": len(rows), "entries": rows, "args_stored": "sha256 hash only"}


@app.get("/v1/ops/summary", response_model=OpsSummaryOut, tags=["ops"])
def ops_summary(principal: Annotated[Principal, Depends(require_scope("admin"))]) -> OpsSummaryOut:
    """Everything the dashboard paints, in one call (OBS-06).

    Admin scope, not `chat`: the index size, the abstention reasons and the feedback counts
    are operational data and must not be readable with a customer key.
    """
    stack = _stack(app)
    store = stack["store"]
    settings = stack["settings"]
    counts = store.counts()
    ready = {"status": "ready" if counts["chunks"] > 0 else "not_ready", **counts}
    return OpsSummaryOut(
        environment=str(settings.app_env),
        version=str(settings.app_version),
        store_backend=store.backend,
        model=str(settings.llm_model),
        index=counts,
        readiness=ready,
        metrics=METRICS.snapshot(),
        feedback=store.feedback_summary(),
        sampling=LOG_SAMPLER.describe(),
        pricing={"status": "unpriced", "note": "no published rate for this model"},
    )


@app.get("/v1/retrieval/debug", response_model=RetrievalResponse, tags=["retrieval"])
def retrieval_debug(
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    q: str = Query(min_length=2, max_length=500, description="search query"),
    mode: Literal["dense", "hybrid", "hybrid_rerank"] = "hybrid",
    top_k: int = Query(default=5, ge=1, le=20),
    debug: bool = Query(default=True, description="include per-retriever ranks"),
) -> RetrievalResponse:
    stack = _stack(app)
    if stack["store"].counts()["chunks"] == 0:
        raise HTTPException(
            status_code=503,
            detail={"code": "DEPENDENCY_UNAVAILABLE", "message": "index is empty - run ingest"},
        )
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
                n=i,
                chunk_id=h.chunk_id,
                doc_id=h.doc_id,
                title=h.title,
                section_path=h.section_path,
                url=h.url,
                quote=h.text[:400],
                score=round(h.score, 6),
            )
            for i, h in enumerate(result.hits, start=1)
        ],
        debug=result.debug or None,
    )


def _enforce_rate_limit(
    request: Request, principal: Principal, bucket: str, limit: int, window: int
) -> None:
    limiter: RateLimiter = request.app.state.limiter
    allowed, retry_after = limiter.check(principal.key_id, bucket, limit, window)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "RATE_LIMITED",
                "message": f"rate limit exceeded for {bucket}",
                "retry_after_s": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )


@app.post("/v1/chat", response_model=ChatResponseBody, tags=["chat"])
def chat(
    request: Request,
    body: ChatRequestBody,
    principal: Annotated[Principal, Depends(require_scope("chat"))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ChatResponseBody:
    """One turn. `Idempotency-Key` makes a retried POST safe (API-13).

    Mobile clients retry on a timeout they cannot distinguish from a lost request; without
    this header the retry creates a second ticket. Same key + same message = the stored
    response replayed with `idempotent_replay: true`; same key + different message = 409,
    because silently answering a different question under an old key is worse than an error.
    """
    from app.services.chat import ChatError

    settings = _stack(app)["settings"]
    _enforce_rate_limit(request, principal, "chat", int(settings.rate_limit_chat_per_min), 60)

    store = _stack(app)["store"]
    fingerprint = ""
    if idempotency_key:
        import hashlib
        import json as _json

        key = idempotency_key.strip()[:128]
        fingerprint = hashlib.sha256(
            _json.dumps(
                {"message": body.message, "session_id": body.session_id}, sort_keys=True
            ).encode()
        ).hexdigest()[:32]
        seen = store.find_idempotent(principal.key_id, key)
        if seen is not None:
            if str(seen["fingerprint"]) != fingerprint:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "IDEMPOTENCY_CONFLICT",
                        "message": "Idempotency-Key was already used with a different message",
                    },
                )
            replayed = ChatResponseBody.model_validate_json(str(seen["payload"]))
            replayed.idempotent_replay = True
            METRICS.inc("idempotent_replays_total")
            return replayed
    service = _stack(app)["service"]
    try:
        result = service.handle(
            principal=principal.key_id,
            session_id=body.session_id,
            message=body.message,
            confirmation_token=body.confirmation_token,
        )
    except ChatError as exc:
        raise HTTPException(
            status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}
        ) from exc

    response_body = ChatResponseBody(
        request_id=result.request_id,
        session_id=result.session_id,
        answer=result.answer,
        citations=[
            CitationOut(
                n=c.n,
                chunk_id=c.chunk_id,
                doc_id=c.doc_id,
                title=c.title,
                section_path=c.section_path,
                url=c.url,
                quote=c.quote,
                score=c.score,
            )
            for c in result.citations
        ],
        abstained=result.abstained,
        abstain_reason=result.abstain_reason,
        confidence=result.confidence,
        gate=result.gate,
        degraded=result.degraded,
        degraded_reason=result.degraded_reason,
        tool_call=ToolCallOut(**result.tool_call) if result.tool_call else None,
        tool_result=result.tool_result,
        usage=result.usage,
        latency_ms=result.latency_ms,
        postcheck=result.postcheck,
        prompt_version=result.prompt_version,
        model=result.model,
        retrieval_mode=result.retrieval_mode,
        redactions=result.redactions,
    )
    if idempotency_key:
        store.remember_idempotent(
            principal.key_id,
            idempotency_key.strip()[:128],
            fingerprint,
            response_body.model_dump_json(),
        )
    return response_body


@app.post("/v1/chat/stream", tags=["chat"])
def chat_stream(
    request: Request,
    body: ChatRequestBody,
    principal: Annotated[Principal, Depends(require_scope("chat"))],
) -> StreamingResponse:
    """Server-sent events: `meta` -> `citations` -> `delta`* -> `done`.

    `done.answer` is the only authoritative text. If `done.retracted` is true the
    post-check rejected the answer after the tokens were already sent, and the
    client must replace what it rendered (see docs/ARCHITECTURE.md §3.2).
    """
    import json as _json

    from app.services.chat import ChatError

    stack = _stack(app)
    settings = stack["settings"]
    if not settings.feature_streaming:
        raise HTTPException(
            status_code=404,
            detail={"code": "FEATURE_DISABLED", "message": "streaming is disabled"},
        )
    _enforce_rate_limit(request, principal, "chat", int(settings.rate_limit_chat_per_min), 60)
    service = stack["service"]

    def sse(event: dict[str, object]) -> str:
        name = str(event.get("event", "message"))
        return f"event: {name}\ndata: {_json.dumps(event, default=str)}\n\n"

    def generate():
        try:
            for event in service.handle_stream(
                principal=principal.key_id,
                session_id=body.session_id,
                message=body.message,
            ):
                yield sse(event)
        except ChatError as exc:
            yield sse(
                {
                    "event": "error",
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": getattr(request.state, "request_id", ""),
                }
            )
        except Exception as exc:  # never leak a traceback into a stream
            logger.exception("stream failed: %s", exc)
            yield sse(
                {
                    "event": "error",
                    "code": "INTERNAL",
                    "message": "the stream failed; nothing was written",
                    "request_id": getattr(request.state, "request_id", ""),
                }
            )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # proxies must not buffer a stream
        },
    )


@app.post("/v1/feedback", response_model=FeedbackOut, tags=["chat"])
def submit_feedback(
    request: Request,
    body: FeedbackBody,
    principal: Annotated[Principal, Depends(require_scope("chat"))],
) -> FeedbackOut:
    """Record answer feedback (CHAT-05).

    `free_text` is redacted before it is stored: feedback boxes are exactly where a user
    pastes a stack trace containing a key, and a stored key is a leaked key (SEC-11).
    """
    from app.core.observability import METRICS
    from app.core.redact import redact_text

    settings = _stack(app)["settings"]
    _enforce_rate_limit(request, principal, "feedback", int(settings.rate_limit_chat_per_min), 60)
    store = _stack(app)["store"]
    clean = redact_text(body.free_text) if body.free_text else None
    row = store.record_feedback(
        principal=principal.key_id,
        request_id=body.request_id,
        rating=body.rating,
        reason_code=body.reason_code,
        free_text=clean,
    )
    label = "up" if body.rating == 1 else "down" if body.rating == -1 else "neutral"
    METRICS.inc("feedback_total", {"rating": label})
    return FeedbackOut(
        feedback_id=str(row["feedback_id"]),
        request_id=str(row["request_id"]),
        rating=int(row["rating"]),
        reason_code=row["reason_code"] if row["reason_code"] else None,
        created_at=str(row["created_at"]),
    )


@app.post("/v1/summary", tags=["chat"])
def ticket_summary(
    request: Request,
    body: SummaryBody,
    principal: Annotated[Principal, Depends(require_scope("chat"))],
) -> dict[str, object]:
    """Structured handoff summary for the current session (ANS-08).

    Assembled deterministically from the session, the citations of the last answer and the
    gate verdict - no model call, so escalation still composes when the provider is down,
    and the summary cannot invent a symptom the customer never reported.
    """
    from app.core.summary import build_summary

    settings = _stack(app)["settings"]
    _enforce_rate_limit(request, principal, "summary", int(settings.rate_limit_chat_per_min), 60)
    service = _stack(app)["service"]
    if not service.sessions.check_owner(body.session_id, principal.key_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "This session belongs to another account."},
        )
    history = service.sessions.history(body.session_id)
    # The question is what the *customer* said. The last message in the history is usually the
    # assistant's own answer, and summarising that back to a human agent described the bot's
    # words as the customer's problem - found by driving the endpoint over HTTP, not by a test.
    last_user = next(
        (m["content"] for m in reversed(history) if m.get("role") == "user"),
        "",
    )
    turns = service.sessions.answers(body.session_id)
    latest = turns[-1] if turns else {}
    with_evidence = next((turn for turn in reversed(turns) if turn.get("citations")), latest)
    question = (body.message or last_user or latest.get("question", "")).strip()
    summary = build_summary(
        history=history,
        question=question,
        citations=with_evidence.get("citations") or [],
        confidence=str(latest.get("confidence") or "low") or "low",
        abstain_reason=latest.get("abstain_reason"),
    )
    summary.steps_already_tried = [
        str(entry["event"]) for entry in store_audit(service, principal.key_id, body.session_id)
    ]
    return summary.to_dict()


def store_audit(service: Any, principal: str, session_id: str) -> list[dict[str, object]]:
    """Tool actions already taken in this session - what the human agent should not repeat."""
    try:
        rows = service.store.list_tool_audit(limit=100)
    except Exception:
        return []
    return [
        {"event": f"{row['tool']} {row['phase']}"}
        for row in rows
        if str(row.get("session_id")) == session_id and str(row.get("principal")) == principal
    ]


@app.get("/v1/tickets/{ticket_id}", response_model=TicketOut, tags=["tickets"])
def get_ticket(
    ticket_id: str,
    principal: Annotated[Principal, Depends(require_scope("ticket"))],
) -> TicketOut:
    stack = _stack(app)
    ticket = stack["store"].get_ticket(ticket_id)
    if ticket is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": f"no ticket {ticket_id}"}
        )
    if ticket["customer_id"] != principal.key_id and not principal.has("admin"):
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "this ticket belongs to another account"},
        )
    return TicketOut(**ticket)  # type: ignore[arg-type]


@app.get("/v1/sessions/{session_id}/messages", response_model=SessionMessagesOut, tags=["chat"])
def session_messages(
    session_id: str,
    principal: Annotated[Principal, Depends(require_scope("chat"))],
) -> SessionMessagesOut:
    """Session history for the current process (PRD §17.1, CHAT-02).

    Owner-scoped: a session belongs to the principal that created it, and asking for someone
    else's is a 403 rather than an empty list - the difference between "no history" and "not
    yours" is the difference between a confusing UI and a leak.
    """
    sessions = _stack(app)["sessions"]
    if not sessions.check_owner(session_id, principal.key_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "this session belongs to another account"},
        )
    history = sessions.history(session_id)
    return SessionMessagesOut(
        session_id=session_id, messages=history, count=len(history), durable=False
    )


@app.post("/v1/tickets/{ticket_id}/escalate", response_model=TicketOut, tags=["tickets"])
def escalate_ticket_route(
    request: Request,
    ticket_id: str,
    body: EscalateTicketBody,
    principal: Annotated[Principal, Depends(require_scope("ticket"))],
) -> TicketOut:
    """Escalate a ticket over HTTP (PRD §17.1) - the same handler the chat tool uses.

    No confirmation token here: the caller *is* confirming, in a separate authenticated
    request for one named ticket. The chat path needs the token because a model proposed the
    action; an operator typing the URL is not a model.
    """
    settings = _stack(app)["settings"]
    _enforce_rate_limit(request, principal, "ticket", int(settings.rate_limit_chat_per_min), 60)
    stack = _stack(app)
    outcome = stack["tools"].escalate(
        principal.key_id,
        EscalateArgs(ticket_id=ticket_id, reason=body.reason, urgency=body.urgency),
    )
    if outcome.status != "ok":
        code = outcome.code or "TOOL_ERROR"
        status_code = 404 if code == "NOT_FOUND" else 403 if code == "FORBIDDEN" else 400
        raise HTTPException(
            status_code=status_code, detail={"code": code, "message": outcome.message}
        )
    return TicketOut(**outcome.data)  # type: ignore[arg-type]


@app.post("/v1/admin/reindex", response_model=ReindexOut, tags=["admin"])
def admin_reindex(
    request: Request,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    reset: bool = Query(default=False, description="drop the index before re-ingesting"),
) -> ReindexOut:
    """Deterministic re-index from the fetched corpus (PRD §17.1, KB-07).

    Runs synchronously: it is bounded by the corpus size (~2 min for 662 chunks on 2 vCPU)
    and an admin who asked for a re-index wants the counters, not a job id they have to poll.
    Re-running against an unchanged corpus adds 0 chunks, and the counters say so.
    """
    stack = _stack(app)
    settings = stack["settings"]
    _enforce_rate_limit(request, principal, "admin", 6, 60)
    from app.ingest.pipeline import ingest_corpus

    try:
        report = ingest_corpus(settings, stack["store"], stack["embedder"], reset=reset)
    except FileNotFoundError as exc:
        # A missing corpus is a deployment problem, not a server bug: 503 with the command to
        # fix it, rather than a 500 traceback an operator has to decode.
        raise HTTPException(
            status_code=503,
            detail={
                "code": "DEPENDENCY_UNAVAILABLE",
                "message": f"{exc}. Run: python scripts/fetch/fastapi_docs.py",
            },
        ) from exc
    counts = stack["store"].counts()
    return ReindexOut(
        set_id=report.set_id,
        documents=counts["documents"],
        chunks=counts["chunks"],
        chunks_added=report.chunks_added,
        chunks_unchanged=report.chunks_skipped,
        documents_added=report.docs_indexed,
        documents_unchanged=max(report.docs_seen - report.docs_indexed, 0),
        duration_ms=round(report.duration_ms, 2),
        reset=reset,
    )


@app.get("/v1/tickets", response_model=list[TicketOut], tags=["tickets"])
def list_tickets(
    principal: Annotated[Principal, Depends(require_scope("ticket"))],
) -> list[TicketOut]:
    stack = _stack(app)
    return [TicketOut(**t) for t in stack["store"].list_tickets(principal.key_id)]  # type: ignore[arg-type]
