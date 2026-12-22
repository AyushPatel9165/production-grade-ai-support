"""PDF ingestion (KB-02, KB-05, KB-07).

The PDFs here are assembled byte by byte instead of checked in as fixtures: a binary blob
in the repo is unreadable in review, and a generated file makes the test's claim explicit -
"any PDF with these pages indexes, with page numbers kept".

`pypdf` is an optional extra, so the suite also asserts the *failure* path: a missing
parser must raise one actionable message naming the file, not a bare ModuleNotFoundError.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from app.ingest import ingest_corpus
from app.ingest.pdf import PdfSupportMissing, available, extract_pages, pdf_to_markdown

pytestmark = pytest.mark.skipif(not available(), reason="pypdf not installed (docs extra)")


def _make_pdf(path: Path, pages: list[list[str]]) -> Path:
    """Write a minimal, valid, uncompressed PDF with one text line per given string."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    content_ids: list[int] = []
    for lines in pages:
        stream = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({line}) Tj T*" for line in lines)
        stream += " ET"
        body = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
        content_ids.append(add(body.encode()))

    pages_id = len(objects) + len(pages) + 1
    for content_id in content_ids:
        page_ids.append(
            add(
                (
                    f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode()
            )
        )
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    add(f"<< /Type /Pages /Count {len(page_ids)} /Kids [{kids}] >>".encode())
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()
    path.write_bytes(bytes(out))
    return path


def test_extracts_text_with_page_numbers(tmp_path: Path) -> None:
    pdf = _make_pdf(
        tmp_path / "manual.pdf",
        [["Rotating an API key"], ["Rate limits and 429 responses"], ["Invoices"]],
    )
    pages = extract_pages(pdf)
    assert [page.number for page in pages] == [1, 2, 3]
    assert "Rotating an API key" in pages[0].text
    assert "Invoices" in pages[2].text


def test_markdown_keeps_one_section_per_page(tmp_path: Path) -> None:
    pdf = _make_pdf(tmp_path / "guide.pdf", [["First page body"], ["Second page body"]])
    text = pdf_to_markdown(pdf)
    assert text.startswith("# guide")
    assert "## Page 1" in text and "## Page 2" in text
    assert text.index("## Page 1") < text.index("First page body")


def test_blank_pages_are_dropped(tmp_path: Path) -> None:
    """A blank page would still be a retrieval candidate, and an empty citation is worse."""
    pdf = _make_pdf(tmp_path / "sparse.pdf", [["Real content"], [""]])
    text = pdf_to_markdown(pdf)
    assert "## Page 1" in text
    assert "## Page 2" not in text


def _pdf_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.config import Settings

    set_dir = tmp_path / "pdf-set"
    set_dir.mkdir(parents=True)
    (set_dir / "getting-started.md").write_text(
        "# Getting started\n\n"
        + "This page explains how to install the package and run the service locally. " * 6,
        encoding="utf-8",
    )
    _make_pdf(
        set_dir / "manual.pdf",
        [
            [
                "Deploy the service with Docker by building the image from the repository root.",
                "The container reads every setting from environment variables at startup.",
                "Mount the data directory so the index survives a container restart.",
            ],
            [
                "Use env variables to point the service at a hosted model provider.",
                "Secrets are read from the environment and are never written into the image.",
            ],
        ],
    )

    from app.store.sqlite_store import SqliteStore

    settings = Settings(
        app_env="test",
        store_backend="sqlite",
        sqlite_path=tmp_path / "index" / "pdf.db",
        data_dir=tmp_path,
        corpus_set_id="pdf-set",
        embedding_backend="hash",
        embedding_model="hash-384",
        embedding_dim=384,
    )
    return settings, SqliteStore(settings.sqlite_path)


def test_pdf_is_indexed_with_page_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.embed.base import HashEmbedder

    monkeypatch.chdir(tmp_path)  # corpus.yaml lookup is relative
    settings, store = _pdf_settings(tmp_path, monkeypatch)
    report = ingest_corpus(settings, store, HashEmbedder(settings.embedding_dim), reset=True)
    assert report.docs_seen == 2, [d.doc_id for d in report.per_doc]

    pdf_doc = next(d for d in report.per_doc if d.doc_id.endswith("manual.pdf"))
    assert pdf_doc.chunks >= 1

    counts = store.counts()
    assert counts["chunks"] > 0

    # The end-to-end claim: the PDF is retrievable, and the citation carries the page.
    from app.retrieval import Retriever

    retriever = Retriever(settings, store, HashEmbedder(settings.embedding_dim))
    result = retriever.retrieve("Deploy the service with Docker", mode="hybrid", top_k=3)
    hits = [hit for hit in result.hits if hit.doc_id == pdf_doc.doc_id]
    assert hits, [hit.doc_id for hit in result.hits]
    assert any("Page" in (hit.section_path or "") for hit in hits), hits[0].section_path
    store.close()


def test_pdf_ingestion_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.embed.base import HashEmbedder

    monkeypatch.chdir(tmp_path)
    settings, store = _pdf_settings(tmp_path, monkeypatch)
    embedder = HashEmbedder(settings.embedding_dim)
    first = ingest_corpus(settings, store, embedder, reset=True)
    second = ingest_corpus(settings, store, embedder)
    assert first.chunks_added > 0
    assert second.chunks_added == 0, "a second run over an unchanged PDF added chunks"
    assert second.chunks_skipped == first.chunks_total
    store.close()


def test_missing_parser_names_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without pypdf the operator must get one line they can act on, naming the file."""
    from app.embed.base import HashEmbedder

    monkeypatch.chdir(tmp_path)
    settings, store = _pdf_settings(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "pypdf", None)  # makes `import pypdf` raise ImportError

    with pytest.raises(PdfSupportMissing) as excinfo:
        ingest_corpus(settings, store, HashEmbedder(settings.embedding_dim), reset=True)
    message = str(excinfo.value)
    assert "manual.pdf" in message
    assert ".[docs]" in message
    store.close()
