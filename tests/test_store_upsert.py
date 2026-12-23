"""Re-ingesting must not trip the (doc_id, content_hash) unique constraint.

Observed in CI: the AC-16 compose smoke failed with
`duplicate key value violates unique constraint "chunks_doc_id_content_hash_key"`
during a Postgres ingest. `existing_hashes` only lists *current* rows, so a retired row -
or a row written by a concurrent ingest - still holds the hash the new chunk wants.
The write path now releases that hash first; these tests pin it on the SQLite backend so
the behaviour cannot silently diverge from the Postgres one.
"""

from __future__ import annotations

import numpy as np
from app.store.base import ChunkRecord, DocRecord

DIM = 384


def _doc() -> DocRecord:
    return DocRecord(
        doc_id="set/doc.md",
        set_id="set",
        title="doc",
        source_path="doc.md",
        url="https://example.invalid/doc.md",
        doc_version="v1",
        content_hash="dochash",
    )


def _record(chunk_id: str, hash_hex: str) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        doc_id="set/doc.md",
        ordinal=int(chunk_id.rsplit(":", 1)[-1]),
        text=f"text {chunk_id}",
        section_path="",
        heading="h",
        char_start=0,
        char_end=10,
        token_count=3,
        content_hash=hash_hex,
        embedding_model="test",
        chunker_version=1,
    )


def _vectors(n: int) -> np.ndarray:
    return np.zeros((n, DIM), dtype=np.float32)


def test_upsert_takes_over_a_hash_held_by_another_chunk(store) -> None:
    """A moved boundary means chunk `:001` now carries the hash `:002` used to hold."""
    store.upsert_document(_doc())
    store.upsert_chunks(
        [_record("set/doc.md:001", "aaa"), _record("set/doc.md:002", "bbb")], _vectors(2)
    )
    store.upsert_chunks([_record("set/doc.md:001", "bbb")], _vectors(1))
    assert "bbb" in store.existing_hashes("set/doc.md")


def test_upsert_after_retiring_the_document(store) -> None:
    """The retired row still holds the hash; re-ingesting the same content must not fail."""
    store.upsert_document(_doc())
    store.upsert_chunks([_record("set/doc.md:001", "ccc")], _vectors(1))
    store.retire_document("set/doc.md")
    store.upsert_chunks([_record("set/doc.md:001", "ccc")], _vectors(1))
    assert "ccc" in store.existing_hashes("set/doc.md")
