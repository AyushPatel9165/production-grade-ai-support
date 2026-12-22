"""Ingestion: load -> clean -> chunk -> dedupe -> embed -> upsert (KB-01..15)."""

from app.ingest.pipeline import IngestReport, ingest_corpus

__all__ = ["IngestReport", "ingest_corpus"]
