"""Command line entry points.

Run them as `python -m app.cli <command>` or with the installed script,
`production-grade-ai-support <command>`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.config import get_settings


def _build_stack():
    from app.embed.base import get_embedder
    from app.store import open_store

    settings = get_settings()
    embedder = get_embedder(str(settings.embedding_backend), settings.embedding_model)
    store = open_store(settings)
    return settings, store, embedder


def cmd_keys(args: argparse.Namespace) -> int:
    """Turn a plaintext key into the hash that belongs in AUTH_API_KEYS."""
    from app.api.security import hash_key

    digest = hash_key(args.key)
    scopes = ",".join(args.scopes)
    print(f"scopes: {scopes}")
    print(f"sha256: {digest}")
    print(f"AUTH_API_KEYS entry -> {scopes}:{digest}")
    print("Never store the plaintext key anywhere; revoke it if it was ever shared.")
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    """Ask one question through the full pipeline, from the terminal."""
    from app.core.gate import GroundingGate
    from app.llm.base import get_llm
    from app.retrieval import Retriever
    from app.retrieval.rerank import CrossEncoderReranker
    from app.services.chat import ChatError, ChatService

    settings, store, embedder = _build_stack()
    retriever = Retriever(settings, store, embedder)
    scorer = (
        CrossEncoderReranker(str(settings.rerank_model))
        if settings.gate_use_cross_encoder
        else None
    )
    gate = GroundingGate(
        relevance_min=settings.gate_relevance_min,
        top1_min=settings.gate_top1_min,
        margin_min=settings.gate_margin_min,
        coverage_min=settings.gate_coverage_min,
        scorer=scorer,
    )
    service = ChatService(
        settings, store, retriever, get_llm(str(settings.llm_provider), settings), gate
    )
    try:
        result = service.handle(
            principal=args.principal,
            session_id=args.session_id,
            message=args.question,
            confirmation_token=args.confirm,
        )
    except ChatError as exc:
        print(f"[chat] {exc.code}: {exc.message}")
        store.close()
        return 2
    print(f"[chat] abstained={result.abstained} reason={result.abstain_reason}")
    print(result.answer)
    for citation in result.citations:
        print(f"  [{citation.n}] {citation.title} > {citation.section_path} - {citation.url}")
    if result.tool_call:
        print(f"[chat] pending confirmation: {result.tool_call['confirmation_token']}")
    if result.tool_result:
        print(f"[chat] tool -> {json.dumps(result.tool_result)}")
    print(
        f"[chat] gate={json.dumps(result.gate)} "
        f"latency_ms={json.dumps(result.latency_ms)} tokens={json.dumps(result.usage)}"
    )
    store.close()
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from app.ingest import ingest_corpus

    settings, store, embedder = _build_stack()
    print(f"[ingest] backend={store.backend} embedder={embedder.name} dim={embedder.dim}")
    report = ingest_corpus(settings, store, embedder, reset=args.reset)
    print(
        f"[ingest] docs={report.docs_indexed}/{report.docs_seen} "
        f"chunks={report.chunks_total} added={report.chunks_added} "
        f"skipped={report.chunks_skipped} tokens={report.tokens_total} "
        f"in {report.duration_ms:.0f} ms"
    )
    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    print(f"[ingest] report -> {out}")
    print(f"[ingest] store counts -> {store.counts()}")
    store.close()
    return 0


def cmd_stats(_: argparse.Namespace) -> int:
    from app.store import open_store

    settings = get_settings()
    store = open_store(settings)
    counts = store.counts()
    meta = store.get_index_meta()
    print(json.dumps({"backend": store.backend, "counts": counts, "meta": meta}, indent=2))
    store.close()
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from app.retrieval import Retriever

    settings, store, embedder = _build_stack()
    retriever = Retriever(settings, store, embedder)
    result = retriever.retrieve(
        args.query, mode=args.mode, top_k=args.top_k, include_debug=args.debug
    )
    print(f"query: {result.query!r}  mode={result.mode}  degraded={result.degraded}")
    print(f"timings: {result.timings_ms}")
    for hit in result.hits:
        print(f"  {hit.rank}. [{hit.score:.4f}] {hit.doc_id} :: {hit.section_path[:70]}")
        if args.debug:
            print(f"      {hit.text[:160].replace(chr(10), ' ')}")
    if args.debug and result.debug:
        print(json.dumps(result.debug, indent=2)[:4000])
    store.close()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("app.api.main:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def cmd_reset_demo(args: argparse.Namespace) -> int:
    """Delete customer data, keep the index (OD-04). Cron calls this nightly."""
    from app.store import open_store

    settings = get_settings()
    store = open_store(settings)
    before = store.counts()
    if args.dry_run:
        print(f"dry run: would clear customer rows; index has {before['chunks']} chunks")
        return 0
    deleted = store.reset_customer_data()
    after = store.counts()
    print(f"deleted {deleted}")
    print(f"index preserved: {before['chunks'] == after['chunks']} ({after['chunks']} chunks)")
    return 0 if before["chunks"] == after["chunks"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="production-grade-ai-support", description="Production-Grade AI Support CLI"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="chunk + embed the corpus into the store")
    p_ingest.add_argument("--reset", action="store_true", help="wipe the index first")
    p_ingest.add_argument("--report", default="eval/reports/ingest_report.json")
    p_ingest.set_defaults(func=cmd_ingest)

    p_stats = sub.add_parser("stats", help="print store counts and index metadata")
    p_stats.set_defaults(func=cmd_stats)

    p_search = sub.add_parser("search", help="run a retrieval query")
    p_search.add_argument("query")
    p_search.add_argument(
        "--mode", default="hybrid_rerank", choices=["dense", "hybrid", "hybrid_rerank"]
    )
    p_search.add_argument("--top-k", type=int, default=None, dest="top_k")
    p_search.add_argument("--debug", action="store_true")
    p_search.set_defaults(func=cmd_search)

    p_keys = sub.add_parser("keys", help="hash an API key for AUTH_API_KEYS")
    p_keys.add_argument("key")
    p_keys.add_argument("--scopes", nargs="+", default=["chat", "ticket"])
    p_keys.set_defaults(func=cmd_keys)

    p_chat = sub.add_parser("chat", help="ask one question through the full pipeline")
    p_chat.add_argument("question")
    p_chat.add_argument("--principal", default="cli")
    p_chat.add_argument("--session-id", dest="session_id", default=None)
    p_chat.add_argument("--confirm", default=None, help="confirmation token for a pending action")
    p_chat.set_defaults(func=cmd_chat)

    p_serve = sub.add_parser("serve", help="run the API")
    p_serve.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container preview
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_reset = sub.add_parser("reset-demo", help="delete demo tickets/audit, keep the index")
    p_reset.add_argument("--dry-run", action="store_true", dest="dry_run")
    p_reset.set_defaults(func=cmd_reset_demo)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
