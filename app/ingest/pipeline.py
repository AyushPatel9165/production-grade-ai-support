"""Deterministic, idempotent ingestion (KB-02, KB-07, KB-14, KB-15).

Contract: running ingestion twice over an unchanged corpus must add zero chunks
the second time, and must produce byte-identical chunk ids and hashes. That is
the property the re-index test asserts, because without it no evaluation number
is reproducible.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from app.core.chunking import ChunkParams, chunk_document
from app.core.text import doc_title, strip_markdown_scaffolding
from app.embed.base import Embedder
from app.ingest.pdf import PdfSupportMissing, pdf_to_markdown
from app.store.base import ChunkRecord, DocRecord, Store

_EMBED_BATCH = 32
_SKIP_FILES = {"manifest.json", "LICENSE"}
# Markdown is the default corpus; PDF arrives through the optional `docs` extra (KB-02).
_SUFFIXES = {".md", ".pdf"}


@dataclass
class DocReport:
    doc_id: str
    chunks: int
    added: int
    skipped: int
    retired: int
    tokens: int


@dataclass
class IngestReport:
    set_id: str
    docs_seen: int = 0
    docs_indexed: int = 0
    chunks_total: int = 0
    chunks_added: int = 0
    chunks_skipped: int = 0
    chunks_retired: int = 0
    docs_retired: int = 0
    tokens_total: int = 0
    duration_ms: float = 0.0
    embed_model: str = ""
    chunker_version: int = 1
    params: dict[str, object] = field(default_factory=dict)
    per_doc: list[DocReport] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _doc_id(set_id: str, rel: str) -> str:
    return f"{set_id}/{rel}"


def _doc_url(base_url: str, rel: str) -> str:
    stem = Path(rel).with_suffix("").as_posix() if Path(rel).suffix else rel
    if stem.endswith("/index"):
        stem = stem[: -len("/index")]
    if stem == "index":
        stem = ""
    return base_url.rstrip("/") + "/" + stem.strip("/") + ("/" if stem else "")


def discover_documents(data_dir: Path, set_id: str) -> list[Path]:
    root = data_dir / set_id
    if not root.exists():
        raise FileNotFoundError(
            f"corpus not found at {root}. Run: python scripts/fetch/fastapi_docs.py"
        )
    return sorted(
        p
        for p in root.rglob("*")
        if p.suffix.lower() in _SUFFIXES and p.name not in _SKIP_FILES and p.is_file()
    )


def _ingest_one(
    *,
    path: Path,
    set_id: str,
    data_dir: Path,
    base_url: str,
    params: ChunkParams,
    store: Store,
    embedder: Embedder,
) -> DocReport:
    """Index one file. Shared by the corpus run and the admin upload endpoint (KB-08)."""
    rel = path.relative_to(data_dir / set_id).as_posix()
    doc_id = _doc_id(set_id, rel)
    if path.suffix.lower() == ".pdf":
        # PDFs are converted to Markdown first, so everything downstream (chunking, hashing,
        # citation building) sees one text format and page numbers survive as `## Page N`
        # sections (KB-05).
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        try:
            cleaned = pdf_to_markdown(path)
        except PdfSupportMissing as exc:
            # Name the offending file: in a 200-document corpus "install pypdf" alone does
            # not tell an operator which PDF triggered it.
            raise PdfSupportMissing(f"{path}: {exc}") from exc
        title = doc_title(cleaned, path.stem.replace("_", " ").replace("-", " "))
    else:
        raw = path.read_text(encoding="utf-8")
        file_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        cleaned = strip_markdown_scaffolding(raw)
        title = doc_title(raw, path.stem)

    store.upsert_document(
        DocRecord(
            doc_id=doc_id,
            set_id=set_id,
            title=title,
            source_path=rel,
            url=_doc_url(base_url, rel),
            doc_version=file_hash,
            content_hash=hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
        )
    )

    drafts = chunk_document(doc_id, cleaned, params)
    known = store.existing_hashes(doc_id)
    fresh = [d for d in drafts if d.content_hash not in known]

    added = 0
    for batch_start in range(0, len(fresh), _EMBED_BATCH):
        batch = fresh[batch_start : batch_start + _EMBED_BATCH]
        vectors = embedder.embed([d.embed_input for d in batch])
        records = [
            ChunkRecord(
                chunk_id=d.chunk_id,
                doc_id=d.doc_id,
                ordinal=d.ordinal,
                text=d.text,
                section_path=d.section_path,
                heading=d.heading,
                char_start=d.char_start,
                char_end=d.char_end,
                token_count=d.token_count,
                content_hash=d.content_hash,
                embedding_model=embedder.name,
                chunker_version=params.chunker_version,
            )
            for d in batch
        ]
        added += store.upsert_chunks(records, vectors)

    # KB-15: a document that shrank leaves chunks behind, and a retired chunk that stays
    # retrievable is a citation to a paragraph that no longer exists.
    retired = store.retire_stale_chunks(doc_id, {d.content_hash for d in drafts})
    return DocReport(
        doc_id=doc_id,
        chunks=len(drafts),
        added=added,
        skipped=len(drafts) - added,
        retired=retired,
        tokens=sum(d.token_count for d in drafts),
    )


def ingest_document(settings: object, store: Store, embedder: Embedder, rel: str) -> DocReport:
    """Index exactly one file of the corpus (used by the admin upload endpoint, KB-08)."""
    set_id = str(settings.corpus_set_id)  # type: ignore[attr-defined]
    data_dir = Path(settings.data_dir)  # type: ignore[attr-defined]
    root = (data_dir / set_id).resolve()
    path = (root / rel).resolve()
    if root not in path.parents and path != root:
        raise ValueError(f"{rel!r} is outside the corpus directory")
    if not path.is_file():
        raise FileNotFoundError(f"{rel!r} is not a file in the corpus")
    base_url = ""
    corpus_file = Path("data/corpus.yaml")
    if corpus_file.is_file():
        base_url = str(yaml.safe_load(corpus_file.read_text(encoding="utf-8")).get("base_url", ""))
    params = ChunkParams.from_settings(settings)
    return _ingest_one(
        path=path,
        set_id=set_id,
        data_dir=data_dir,
        base_url=base_url,
        params=params,
        store=store,
        embedder=embedder,
    )


def ingest_corpus(
    settings,
    store: Store,
    embedder: Embedder,
    reset: bool = False,
) -> IngestReport:
    started = time.perf_counter()
    params = ChunkParams.from_settings(settings)
    set_id = str(settings.corpus_set_id)
    data_dir = Path(settings.data_dir)
    base_url = ""
    corpus_file = Path("data/corpus.yaml")
    if corpus_file.is_file():
        base_url = str(yaml.safe_load(corpus_file.read_text(encoding="utf-8")).get("base_url", ""))

    with store.ingest_lock():
        return _ingest_locked(
            settings, store, embedder, reset, started, params, set_id, data_dir, base_url
        )


def _ingest_locked(settings, store, embedder, reset, started, params, set_id, data_dir, base_url):
    if reset:
        store.reset()

    report = IngestReport(
        set_id=set_id,
        embed_model=embedder.name,
        chunker_version=params.chunker_version,
        params=asdict(params),
    )

    paths = discover_documents(data_dir, set_id)
    report.docs_seen = len(paths)

    for path in paths:
        doc_report = _ingest_one(
            path=path,
            set_id=set_id,
            data_dir=data_dir,
            base_url=base_url,
            params=params,
            store=store,
            embedder=embedder,
        )
        report.docs_indexed += 1
        report.chunks_total += doc_report.chunks
        report.chunks_added += doc_report.added
        report.chunks_skipped += doc_report.skipped
        report.chunks_retired += doc_report.retired
        report.tokens_total += doc_report.tokens
        report.per_doc.append(doc_report)

    # KB-15: files deleted from the corpus are retired, not ignored - otherwise a question
    # keeps being "answered" from a page an operator already removed. `reset=True` wipes the
    # store first, so nothing can be orphaned on that path.
    if not reset:
        retired_docs = store.reconcile_documents(set_id, {d.doc_id for d in report.per_doc})
        report.docs_retired = len(retired_docs)
        report.chunks_retired += sum(retired_docs.values())
    store.set_index_meta(
        {
            "set_id": set_id,
            "chunk_params": asdict(params),
            "embedding_model": embedder.name,
            "embedding_dim": embedder.dim,
            "store_backend": store.backend,
            "index_version": int(settings.index_version),
        }
    )
    report.duration_ms = round((time.perf_counter() - started) * 1000, 3)
    return report
