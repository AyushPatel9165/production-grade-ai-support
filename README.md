# production-grade-ai-support

> **DocPilot** — an AI support copilot that answers from an approved knowledge base, cites its sources, escalates when it is not sure, and refuses to guess.

A production-style RAG service: hybrid retrieval (dense + BM25 + RRF), cross-encoder reranking, citation-grounded generation with an explicit abstention policy, controlled tool calling (ticket create / status / escalate), and a versioned evaluation harness that compares a baseline against the improved pipeline.

**Status:** Phase 1 complete — ingestion + hybrid retrieval + evaluation harness are working and measured (retrieval only). Grounded chat, citations, tools and abstention arrive in Phase 2. No metric is published here without a committed artifact behind it.

- 📄 [Product requirements](docs/PRD.md) — scope, requirement IDs, acceptance criteria
- 🏗 [Architecture](docs/ARCHITECTURE.md) — components, data flow, ADRs
- 📚 [Corpus sources](data/SOURCES.md) — what is indexed, licences, how to fetch

---

## Why this is not another chatbot wrapper

| Typical demo | This project |
|---|---|
| Vector search only | Dense + BM25 + reciprocal rank fusion + cross-encoder rerank, each step measured |
| Answers anything confidently | Grounding gate + post-generation claim/citation checks → abstains with a reason code |
| "It works" | Versioned eval set (110 questions, dev/held-out test split), Recall@5 / MRR / faithfulness / citation precision / abstention / p95 / cost |
| No safety story | Prompt-injection suite, canary-token leak detection, tool allowlist, confirmation flow, server-assigned IDs |
| Runs on the author's laptop | Docker Compose, CI, health/readiness, structured logs, traces, rate limits |

## Architecture

```mermaid
flowchart LR
    U[User / Streamlit UI] -->|question| API[FastAPI /v1/chat]
    API --> RL[Auth + rate limit]
    RL --> QE[Query embedding]
    QE --> D[(pgvector<br/>dense top-20)]
    RL --> B[(Postgres FTS<br/>BM25 top-20)]
    D --> F[RRF fusion k=60]
    B --> F
    F --> RR[Cross-encoder rerank]
    RR --> G{Grounding gate}
    G -->|insufficient evidence| AB[Abstain + reason code<br/>offer ticket / escalation]
    G -->|sufficient| GEN[LLM grounded generation]
    GEN --> PC[Post-checks: citations, claims, canary]
    PC --> T{Tool call?}
    T -->|needs confirmation| CF[Confirmation card]
    T -->|read-only| TOOLS[Mock ticket tools]
    CF --> TOOLS
    TOOLS --> RESP[Answer + citations + usage]
    AB --> RESP
    PC --> RESP
    RESP --> U
    API -.-> OBS[Structured logs · traces · metrics]
```

Full detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Evaluation results

Filled **only** from committed artifacts in `eval/reports/`. Until a run exists, values stay `not yet measured` — estimates are not published.

| Metric | Baseline (dense only) | Final (hybrid + rerank + gate) |
|---|---:|---:|
| Recall@5 (dev, n=22) | 0.950 | **1.000** |
| MRR@5 (dev, n=22) | **0.875** | 0.850 |
| nDCG@5 (dev, n=22) | **0.878** | 0.864 |
| Retieval p95 (dev) | **27.8 ms** | 35.0 ms |
| Faithfulness | not yet measured | not yet measured |
| Citation precision | not yet measured | not yet measured |
| Abstention accuracy | not yet measured | not yet measured |
| Cost per query | $0 (local embeddings) | $0 |

Held-out test split (n=16): Recall@5 1.000 for both; MRR@5 0.964 dense vs 0.893 hybrid — within the bootstrap CI, i.e. **no significant difference**.

**Cross-encoder reranking was measured and is currently disabled by default**: dev MRR@5 −4.6 pts, test +1.8 pts, at +0.5–0.65 s p95. The ablation is reproducible (`make eval`) and explained in [docs/EVALUATION.md](docs/EVALUATION.md#4-what-the-numbers-actually-say). Shipping it as "the improvement" would have been an unearned claim.

| Metric | Baseline `E0` dense | `E1` hybrid | `E2` hybrid + rerank |
|---|---:|---:|---:|
| Recall@5 (dev) | 0.950 | 1.000 | 1.000 |
| MRR@5 (dev) | 0.875 | 0.850 | 0.804 |
| rerank latency p95 | — | — | 671 ms |

## Quickstart

Works without Docker, without an API key and without a GPU — the default config uses a local embedding model and the SQLite dev backend.

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
make install                                        # package + dev tools + fastembed
cp .env.example .env                                # defaults are fine
make fetch                                          # 55 pinned docs -> data/raw/
make ingest                                         # 662 chunks, ~2 min on 2 vCPU, $0
make eval                                           # E0 vs E1 vs E2 retrieval metrics
make serve                                          # API on :8000
```

```bash
curl "localhost:8000/readyz"
curl "localhost:8000/v1/retrieval/debug?q=how+do+I+rotate+an+API+key&mode=hybrid&debug=true"
```

Production-shaped storage: `make up` starts Postgres+pgvector and Redis via Docker Compose, then `STORE_BACKEND=postgres make ingest`. Both backends implement the same [`Store`](app/store/base.py) protocol.

## What works today

- Heading-aware ingestion with content-hash dedupe; re-running it adds **0** chunks and takes ~0.2 s (deterministic re-index, `KB-07`)
- Dense (pgvector/numpy) + BM25 + RRF hybrid retrieval, per-retriever debug output
- Cross-encoder reranking, measured and off by default (see above)
- Versioned evaluation harness with bootstrap confidence intervals
- `/healthz`, `/readyz`, `/v1/retrieval/debug`; 47 tests; ruff + mypy + CI

**Not built yet (Phase 2+):** answer generation, citations, abstention gate, ticket tools, `/v1/chat`. They are absent rather than stubbed, so nothing can return an ungrounded answer.

## Repository layout

```
app/
  api/          HTTP layer: routes, auth, rate limiting, error envelope
  core/         domain: chunking, retrieval, fusion, gate, prompts, post-checks
  adapters/     Postgres/pgvector, LLM providers, reranker, cache, tools
  services/     orchestration (pipeline state machine), tickets, feedback
  config.py     validated settings, feature flags
data/
  SOURCES.md    corpus provenance + licences
  raw/          fetched documents (git-ignored)
eval/
  datasets/     versioned questions (dev / test split)
  reports/      committed run artifacts (JSON + Markdown)
docs/           PRD, architecture, API, evaluation, security, runbook
tests/          unit · integration · contract · e2e · safety
```

## Known limitations

Written down as they are found, not after the fact (PRD §26, §28).

- English-first corpus; non-English questions are answered with an explicit coverage note or abstained (`I18N-02`), not silently degraded.
- Evaluation labels are currently single-annotator; judge agreement will be reported next to every judge-based metric (PRD §14.3).
- The retrieval dataset is provisional (38 questions, v0.1) and too easy to detect small improvements — expansion to 110 harder questions is a Phase 3 deliverable.
- Reranking is implemented but unproven: on the current dev/test splits it does not beat plain hybrid, and it is 20× slower than the entire retrieval step.
- Ticket tools are mocks against a local table — no real helpdesk integration (PRD §3.3).
- Nothing is published about quality, latency or cost until Phase 3 measurements exist.

## Documentation

[PRD](docs/PRD.md) · [Architecture](docs/ARCHITECTURE.md) · [Sources](data/SOURCES.md) — API reference, evaluation methodology, security model, runbook and demo script land with the phases that produce them (PRD §23).

## Licence

MIT — see [LICENSE](LICENSE). The indexed corpus carries its own licences; see [data/SOURCES.md](data/SOURCES.md).
