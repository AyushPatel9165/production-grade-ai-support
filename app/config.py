"""Validated configuration. Single source of truth for tunables (PRD section 20).

Every value is env-overridable; nothing that affects retrieval quality is
hardcoded in the pipeline. Invalid configuration fails at startup, not at query
time.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- app ---
    app_env: Literal["dev", "test", "prod"] = "dev"
    app_version: str = "0.1.0"
    log_level: str = "INFO"
    seed: int = 42

    # --- storage ---
    # sqlite = zero-dependency dev/test backend; postgres = pgvector backend used
    # in docker compose and in every published evaluation run.
    store_backend: Literal["sqlite", "postgres"] = "sqlite"
    sqlite_path: Path = Path("data/index/docpilot.db")
    database_url: str = "postgresql://postgres:postgres@localhost:5432/docpilot"
    redis_url: str = "redis://localhost:6379/0"

    # --- corpus ---
    data_dir: Path = Path("data/raw")
    corpus_set_id: str = "fastapi-docs-en"
    index_version: int = 1

    # --- chunking ---
    chunk_target_tokens: int = Field(default=400, ge=50, le=2000)
    chunk_overlap: float = Field(default=0.15, ge=0.0, lt=0.9)
    chunk_min_tokens: int = Field(default=50, ge=10)
    chunk_max_tokens: int = Field(default=800, ge=100)
    chunker_version: int = 1

    # --- embeddings ---
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_backend: Literal["fastembed", "hash"] = "fastembed"

    # --- retrieval ---
    dense_top_k: int = Field(default=20, ge=1, le=200)
    bm25_top_k: int = Field(default=20, ge=1, le=200)
    rrf_k: int = Field(default=60, ge=1)
    # Measured on the dev split (eval/reports/): reranking 20 candidates with
    # ms-marco-MiniLM cost 4.6 points of MRR@5 versus plain hybrid, and 10
    # candidates cost 2.1 - so it ships disabled until a stronger cross-encoder
    # wins on the same split (see docs/EVALUATION.md section 5).
    rerank_top_n: int = Field(default=10, ge=1, le=200)
    context_top_k: int = Field(default=5, ge=1, le=50)
    max_chunks_per_doc: int = Field(default=3, ge=1)
    max_context_chars: int = Field(default=6000, ge=500)

    # --- reranker ---
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    feature_rerank: bool = False

    @field_validator("database_url")
    @classmethod
    def _strip_sqlalchemy_driver(cls, v: str) -> str:
        """Accept DATABASE_URL in SQLAlchemy form and normalise for psycopg."""
        return v.replace("postgresql+psycopg://", "postgresql://").replace(
            "postgresql+psycopg2://", "postgresql://"
        )

    @property
    def chunk_params(self) -> dict[str, object]:
        """Fingerprint of chunking settings, stored with the index (KB-10)."""
        return {
            "target_tokens": self.chunk_target_tokens,
            "overlap": self.chunk_overlap,
            "min_tokens": self.chunk_min_tokens,
            "max_tokens": self.chunk_max_tokens,
            "chunker_version": self.chunker_version,
        }

    @property
    def retrieval_params(self) -> dict[str, object]:
        return {
            "dense_top_k": self.dense_top_k,
            "bm25_top_k": self.bm25_top_k,
            "rrf_k": self.rrf_k,
            "rerank_top_n": self.rerank_top_n,
            "context_top_k": self.context_top_k,
            "max_chunks_per_doc": self.max_chunks_per_doc,
            "embedding_model": self.embedding_model,
            "rerank_model": self.rerank_model,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
