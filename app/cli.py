"""Command line entry points: `python -m app.cli <command>` or `docpilot <command>`."""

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docpilot", description="DocPilot CLI")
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

    p_serve = sub.add_parser("serve", help="run the API")
    p_serve.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container preview
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
