# Architecture

Companion to [docs/PRD.md](PRD.md). Requirement IDs referenced here are defined there; section numbers follow the PRD (v1.1).

**Status:** Phase 0 — components and decisions are fixed, implementations land phase by phase. Anything not yet built is marked *(planned)*.

---

## 1. Goals that shape the design

1. **Grounded or silent** — no answer without retrieved evidence; abstention is a first-class outcome, not an exception (`ANS-03`, `ANS-11`).
2. **Every step observable** — retrieval, rerank, generation and tool calls each emit a span with latency and metadata, so failures can be diagnosed instead of guessed (`OBS-03`).
3. **Every claim measurable** — the pipeline is configurable end to end, so baseline and improved configurations can be evaluated by the same harness (`EVAL-10`, `EVAL-13`).
4. **Provider-agnostic core** — domain code never imports a provider SDK; swapping OpenAI → Ollama → mock changes one adapter (`§10.5`, `§10.6`).
5. **Boring, inspectable infrastructure** — one Postgres (pgvector + FTS) instead of three services; SQL you can read (`D1`, `D2`).

## 2. Component map

| Layer | Component | Responsibility | Requirement |
|---|---|---|---|
| Transport | `app/api/` | routes, request/response schemas, auth, rate limit, SSE, error envelope | `API-01…14`, §17 |
| Orchestration | `app/services/pipeline.py` | turn state machine: retrieve → gate → generate → tool → post-check → respond | §7.2 |
| Domain | `app/core/chunking.py` | heading-aware chunking, hashing, metadata | `KB-04`, `KB-09…12` |
| Domain | `app/core/retrieval/` | dense, bm25, RRF fusion, rerank wrapper | `RET-01…13` |
| Domain | `app/core/gate.py` | grounding gate: score / margin / coverage → answer or abstain + reason code | `ANS-11`, §8.3.1 |
| Domain | `app/core/postcheck.py` | citation validity, unsupported-claim scan, canary/secret scan | `ANS-09`, `ANS-10`, `SEC-10` |
| Domain | `app/core/prompts/` | versioned prompt templates (`answer_v3.md`, `judge_v1.md`) | §19 |
| Domain | `app/core/tools/` | tool schemas + allowlist + argument validation | `ACT-04`, `ACT-06` |
| Adapters | `app/adapters/db/` | SQLAlchemy models, repositories, migrations | §9.4 |
| Adapters | `app/adapters/llm/` | `LLMClient` protocol + `openai`, `ollama`, `mock` | `§10.6`, D7 |
| Adapters | `app/adapters/rerank/` | cross-encoder (local) | D4 |
| Adapters | `app/adapters/cache/` | Redis + in-process LRU fallback | `RET-07`, §10.1 |
| Adapters | `app/adapters/observability/` | structlog, OpenTelemetry, Langfuse (optional) | `OBS-01…10` |
| Jobs | `app/jobs/ingest.py` | fetch → clean → chunk → dedupe → embed → upsert, emits report | `KB-14` |
| Eval | `eval/` | dataset loader, metrics, judge, runner, report writer, CI gate | §14 |

Dependency rule: `api → services → core → (interfaces)` and `adapters` implement those interfaces. `core/` must not import `adapters/` or any provider SDK.

## 3. Request lifecycle

Non-streaming answer (matches PRD §7.2):

```
POST /v1/chat
 ├─ auth (API key scope "chat") · rate limit · payload validation      API-04, API-07, API-08
 ├─ session load (owner check)                                          CHAT-09
 ├─ embed(query)                          [span retrieve.embed]         RET-…
 ├─ dense top-20  ┐
 │  bm25  top-20  ┴─ RRF(k=60) ─ top-20 ─ cross-encoder rerank ─ top-5  RET-03, RET-04, RET-08
 ├─ grounding gate ───────────────────────┬─ insufficient → suspend generation, choose reason code
 │                                        │      NO_RESULTS / LOW_SCORE / LOW_MARGIN / LOW_COVERAGE
 │                                        └─ sufficient ↓                                        ANS-11
 ├─ LLM generate(prompt vN, tool schemas, temperature=0 in eval profile)
 │      ├─ tool intent → validate → pending_action + confirmation_token          ACT-11
 │      └─ plain answer ↓
 ├─ post-checks: citation resolves? claim supported? canary absent? ticket id invented?  ANS-09/10, SEC-10, ACT-09
 ├─ persist message + usage + citation payload; emit span + metrics      OBS-03/04, OBS-08
 └─ 200 {answer, citations[], abstained, abstain_reason, confidence, usage, latency_ms}
```

Failure paths never produce a fabricated answer: model/reranker/DB failures resolve to a degraded or error response per PRD §10.1, and the response always says which happened (`degraded`, `abstain_reason`, error code).

## 4. Retrieval design

| Stage | Implementation | Default | Why this default |
|---|---|---|---|
| Dense | pgvector HNSW, cosine | `top_k=20` | Recall headroom before reranking; HNSW keeps p95 low at demo-corpus scale |
| Lexical | Postgres FTS (`tsvector`, `ts_rank_cd`) with BM25-style weighting | `top_k=20` | Catches exact tokens (error codes, `API_KEY`, flag names) that embeddings blur |
| Fusion | Reciprocal Rank Fusion | `k=60` | Rank-based → no score-scale calibration between the two retrievers |
| Rerank | Local cross-encoder | 20 → 5 pairs | Joint query-doc scoring fixes most ordering errors; 20 keeps latency bounded |
| Diversity | `max_chunks_per_doc=3` | 3 | Stops one long document from occupying the whole context (`RET-11`) |
| Gate | `top1 ≥ T_low`, `margin ≥ M`, coverage heuristic | TBD-P1 | Thresholds are *measured* on the dev split and stored in config, never hardcoded (`RET-13`, §19.3) |

Chunking: heading-aware first, then token budget (~400 tokens, ~15 % overlap, hard caps), code blocks and tables never split, dedupe by content hash per document (`KB-09…12`).

## 5. Data model

See PRD §9.4 for the full column list. Shape:

```
documents 1─n chunks (embedding vector(1536|384), tsv, content_hash unique per doc)
documents/sources → index_runs (chunker_version, embedding_model, params, cost)
sessions 1─n messages (citations jsonb, abstained, abstain_reason, usage, latency)
tickets 1─n ticket_events        messages 1─1 feedback
eval_datasets 1─n eval_runs 1─n eval_results
```

Key invariants: `chunks.embedding_model` must equal the configured model at query time (mixed-index queries are refused); `tickets.idempotency_key` is unique; `tickets.customer_id` comes from the authenticated principal only (`ACT-10`).

## 6. Deployment topology

```
docker compose                     managed (Render/Railway/Fly)
├─ app     (FastAPI, uvicorn)      ├─ web service (same image, env-driven config)
├─ postgres (pgvector/pgvector)    ├─ managed Postgres + pgvector
├─ redis   (optional)              └─ optional managed Redis
└─ langfuse (optional profile)
```

Startup: validate config → run migrations → assert index present (`/readyz` fails fast with a clear message if not) → serve. Rollback = previous image tag + env-only config changes (PRD §22).

## 7. Architecture decisions

Full table with rejected alternatives: PRD §7.4. Summary:

| # | Decision | One-line reason |
|---|---|---|
| D1 | Postgres + pgvector for vectors and metadata | one datastore, transactional, inspectable SQL |
| D2 | Postgres FTS for lexical search | no extra service for the MVP; deterministic |
| D3 | RRF over weighted score sums | no per-query score normalisation |
| D4 | Local cross-encoder reranker | free, reproducible, offline eval |
| D5 | Heading-aware ~400-token chunks | section-level citations, better precision than whole-doc |
| D6 | Plain Python state machine, no agent framework | debuggable, every step measurable, interview-defensible |
| D7 | `LLMClient` protocol + mock adapter | offline tests/eval, no vendor lock-in |
| D8 | Pre-generation gate **and** post-generation checks | two independent chances to avoid hallucination |
| D9 | Deterministic metrics + calibrated LLM judge | reproducible numbers, judge bias made visible |
| D10 | Hashed API keys with scopes | real access control without building an IdP |
| D11 | SSE for streaming | proxy-friendly, no WebSocket complexity |

## 8. Observability contract

- One structured JSON log line per request + per span; fixed field schema in PRD §15.2.
- Spans: `chat.turn` → `retrieve.embed`, `retrieve.dense`, `retrieve.bm25`, `fuse.rrf`, `rerank`, `gate`, `llm.generate`, `tool.execute`, `postcheck`.
- Attributes always recorded: `request_id`, `tokens_in/out`, `cost_usd`, `top1_rerank_score`, `abstain_reason`, `degraded`, `retry_count`, `git_sha`, `prompt_version`.
- Impossible to log secrets: redaction runs before any body logging; canary token scan on output (`SEC-10`, `SEC-11`).

## 9. Phase plan (exit criteria in PRD §24)

| Phase | Delivers |
|---|---|
| **P0 (now)** | repo skeleton, PRD v1.1, architecture, corpus plan, config contract, CI skeleton |
| **P1** | ingestion + chunking + embeddings + pgvector + BM25 + RRF + retrieval API + debug endpoint; `E0`/`E1` eval runs |
| **P2** | grounded generation, citations, reranker, gate/abstention, three tools with confirmation, `/v1/chat` |
| **P3** | 110-question dataset, full metric suite, judge calibration, safety suite, failure analysis, fixes |
| **P4** | Docker, deploy, dashboards, CI/CD, README numbers, screenshots, 2-minute demo |
