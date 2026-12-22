"""Ingestion: load -> clean -> chunk -> dedupe -> embed -> upsert (KB-01..15)."""

from app.ingest.pipeline import DocReport, IngestReport, ingest_corpus, ingest_document

__all__ = ["DocReport", "IngestReport", "ingest_corpus", "ingest_document"]
