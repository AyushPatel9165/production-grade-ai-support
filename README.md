# production-grade-ai-support

> **DocPilot** — an AI support copilot that answers from an approved knowledge base, cites its sources, escalates when it is not sure, and refuses to guess.

A production-style RAG service: hybrid retrieval (dense + BM25 + RRF), cross-encoder reranking, citation-grounded generation with an explicit abstention policy, controlled tool calling (ticket create / status / escalate), and a versioned evaluation harness that compares a baseline against the improved pipeline.

**Status:** early development — Phase 0 (foundation). No quality metrics are published yet, and none will be until they come from a committed evaluation artifact.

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
| Recall@5 | not yet measured | not yet measured |
| MRR@5 | not yet measured | not yet measured |
| Faithfulness | not yet measured | not yet measured |
| Citation precision | not yet measured | not yet measured |
| Abstention accuracy | not yet measured | not yet measured |
| p95 latency | not yet measured | not yet measured |
| Cost per query | not yet measured | not yet measured |

## Quickstart

Requires Docker. Phase 1 adds the API and ingestion commands referenced below.

```bash
cp .env.example .env          # then fill in keys (or keep LLM_PROVIDER=mock)
make up                       # postgres (pgvector) + redis
make install                  # python deps into .venv
make migrate                  # create schema
make ingest                   # chunk + embed the corpus
make dev                      # run the API on :8000
```

`LLM_PROVIDER=mock` runs the whole pipeline, the test suite and the eval harness **without any API key** — retrieval metrics are real, generation is scripted and labelled as such.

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
- Evaluation labels are currently single-annotator; judge agreement is reported next to every judge-based metric (PRD §14.3).
- Ticket tools are mocks against a local table — no real helpdesk integration (PRD §3.3).
- Nothing is published about quality, latency or cost until Phase 3 measurements exist.

## Documentation

[PRD](docs/PRD.md) · [Architecture](docs/ARCHITECTURE.md) · [Sources](data/SOURCES.md) — API reference, evaluation methodology, security model, runbook and demo script land with the phases that produce them (PRD §23).

## Licence

MIT — see [LICENSE](LICENSE). The indexed corpus carries its own licences; see [data/SOURCES.md](data/SOURCES.md).
