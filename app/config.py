"""Validated configuration. Single source of truth for tunables (PRD section 20).

Every value is env-overridable; nothing that affects retrieval quality is
hardcoded in the pipeline. Invalid configuration fails at startup, not at query
time.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # APP_ENV_FILE exists so tests can point at a file that does not exist:
        # a developer's `.env` must never be able to change a test outcome.
        env_file=os.environ.get("APP_ENV_FILE", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- app ---
    app_env: Literal["dev", "test", "prod"] = "dev"
    app_version: str = "0.3.0"
    log_level: str = "INFO"
    # OBS-10: successful requests may be sampled; errors and abstentions never are.
    log_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    seed: int = 42

    # --- storage ---
    # sqlite = zero-dependency dev/test backend; postgres = pgvector backend used
    # in docker compose and in every published evaluation run.
    store_backend: Literal["sqlite", "postgres"] = "sqlite"
    sqlite_path: Path = Path("data/index/support.db")
    database_url: str = "postgresql://postgres:postgres@localhost:5432/support"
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
    # Per-process retrieval cache (RET-07). The key carries the index signature, so an
    # ingest invalidates it instead of serving chunks from a document that no longer exists.
    retrieval_cache: bool = True
    retrieval_cache_size: int = Field(default=256, ge=0)
    max_context_chars: int = Field(default=6000, ge=500)

    # --- generation / gate (Phase 2) ---
    llm_provider: Literal["mock", "openai", "ollama"] = "mock"
    llm_model: str = "gpt-4o-mini"
    llm_timeout_s: int = 20
    llm_max_retries: int = 2
    llm_temperature: float = 0.0
    llm_max_output_tokens: int = 350
    # Retry budget for provider overload. 503 "high demand" spikes outlive a 1 s retry.
    llm_max_attempts: int = 4
    llm_backoff_base_s: float = 1.0
    llm_backoff_max_s: float = 20.0
    openai_api_key: str = ""
    # Any OpenAI-compatible endpoint: OpenAI itself, Azure, Gemini's compat layer,
    # vLLM or LiteLLM. Measured numbers are only comparable per (base_url, model).
    openai_base_url: str = "https://api.openai.com/v1"
    # Empty = judge with the generator model. Set it to a *different* model to
    # remove the self-preference bias the report warns about. A different model
    # on the same vendor is the cheap fix; a different vendor is the stronger
    # one, and it is what judge_base_url exists for.
    judge_model: str = ""
    # Empty = reuse openai_base_url / openai_api_key. Set both to judge with a
    # second provider (e.g. generator on Gemini's compat layer, judge on
    # OpenRouter) without touching the generator's credentials.
    judge_base_url: str = ""
    judge_api_key: str = ""
    # A second judge model is how the self-preference bias gets measured instead of assumed; free
    # tiers rate-limit harder than the generator does, so the judge needs its own retry budget and
    # enough output tokens to finish a JSON reply (a truncated reply is an unparseable one).
    judge_max_output_tokens: int = Field(default=700, ge=200, le=8000)
    judge_attempts: int = Field(default=4, ge=1, le=10)
    judge_backoff_base_s: float = 2.0
    judge_backoff_max_s: float = 30.0
    prompt_version: str = "answer_v2"
    retrieval_mode: Literal["dense", "hybrid", "hybrid_rerank"] = "hybrid"  # measured best
    # Abstention thresholds. Calibrated on the dev split by eval/gate.py and
    # recorded in docs/EVALUATION.md - not guessed (RET-13, ANS-11).
    gate_relevance_min: float = 0.0
    gate_top1_min: float = 0.0
    gate_margin_min: float = 0.25  # fitted on dev v0.3: top1-top2 gap must clear this
    gate_coverage_min: float = 0.0
    gate_context_k: int = Field(default=5, ge=1, le=20)
    # Relevance scoring for the gate uses the cross-encoder. Tests and CI disable
    # it to stay offline/fast; the gate then falls back to retriever scores and
    # marks the decision `degraded=True`.
    gate_use_cross_encoder: bool = True
    # Generate-then-verify: when the gate refuses on a *score* reason, still ask the model
    # and keep the answer only if the post-check passes. Off by default until it is measured
    # (see docs/EVALUATION.md).
    gate_fallback: bool = False
    # Follow-ups like "Example?" carry no topic words, so scoring the raw message alone
    # abstains on a question the user already gave context for. With this on, retrieval and
    # the gate see the previous user turn as well; the generation prompt is unchanged.
    history_aware_retrieval: bool = True

    # --- auth / limits (Phase 2) ---
    auth_api_keys: str = ""
    rate_limit_chat_per_min: int = Field(default=20, ge=1)
    rate_limit_tickets_per_10min: int = Field(default=3, ge=1)
    confirmation_ttl_s: int = Field(default=300, ge=10)
    max_message_bytes: int = Field(default=8192, ge=256)
    feature_tools: bool = True
    feature_streaming: bool = True
    canary_token: str = ""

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
