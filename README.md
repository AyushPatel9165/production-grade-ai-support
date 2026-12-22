# production-grade-ai-support

> **Production-Grade AI Support** — an AI support copilot that answers from an approved knowledge base, cites its sources, escalates when it is not sure, and refuses to guess.

A production-style RAG service: hybrid retrieval (dense + BM25 + RRF), cross-encoder reranking, citation-grounded generation with an explicit abstention policy, controlled tool calling (ticket create / status / escalate), and a versioned evaluation harness that compares a baseline against the improved pipeline.

**Status:** Phase 4 (evaluation complete) — the service answers with inline citations, abstains with a reason code when the evidence is weak, streams tokens over SSE, acts through three confirmation-gated mock tools, and now ships a **three-page UI** (`/`, `/chat`, `/explorer`) from the same process. Auth, rate limits, Docker, CI and 215 tests ship with it. Every headline number now comes from a hosted generator run judged claim by claim and spot-checked by hand; no metric is published here without a committed artifact behind it.

| Phase | Scope | State |
|---|---|---|
| 1 | ingestion · hybrid retrieval · retrieval eval harness | ✅ measured (§Evaluation) |
| 2 | grounded answers · citations · abstention gate · tools · auth · rate limits | ✅ measured (§Evaluation) |
| 3 | streaming (SSE) ✅ · 110-question dataset ✅ · UI ✅ · Docker + deploy ✅ · LLM-judge faithfulness | ⏳ one item left |

- 📄 [Product requirements](docs/PRD.md) — scope, requirement IDs, acceptance criteria
- 🏗 [Architecture](docs/ARCHITECTURE.md) — components, data flow, ADRs
- 📚 [Corpus sources](data/SOURCES.md) — what is indexed, licences, how to fetch

---

## What it looks like

Three pages, served by the API itself — no separate frontend build, no CDN, no npm.
Everything is `app/api/static/{index,chat,explorer}.html` + one stylesheet + one script.

| `/` — overview | `/chat` — console |
|---|---|
| ![home page](docs/screens/home.png) | ![chat console](docs/screens/chat.png) |

| `/explorer` — retrieval lab | confirmation → ticket |
|---|---|
| ![retrieval lab](docs/screens/explorer.png) | ![ticket created](docs/screens/tickets.png) |

The console is not a mock-up: it calls the same `POST /v1/chat/stream` the API exposes,
renders the gate's own numbers under every turn (`top1`, `margin`, `coverage`, `ttft`),
shows `LOW_SCORE` / `LOW_MARGIN` as an abstention card instead of a fabricated answer,
and turns a pending tool call into a **Confirm & run** card that posts the single-use
token — nothing is written before that click. `/explorer` exposes per-retriever ranks,
which is how a miss gets explained instead of guessed at.

> Screenshots were captured from a dev server running against the 55-document index with
> the mock generator; they are rendered from the real HTML/CSS with recorded API
> responses. With a real provider the answers differ, the layout does not.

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

Dataset **v0.3: 110 questions** (84 answerable / 26 unanswerable), dev 56 / test 54 held out.

| Metric | Baseline (`E0` dense) | Final (`E1` hybrid + gate) |
|---|---:|---:|
| Recall@5 (dev, n=45) | 0.933 | **1.000** |
| Recall@5 (test, n=39) | 0.949 | **1.000** |
| MRR@5 (dev) | **0.838** | 0.833 |
| nDCG@5 (dev) | 0.842 | **0.863** |
| Retrieval p95 (dev) | **28.9 ms** | 33.9 ms |
| Abstention recall (test, n=15 unanswerable) | — | **1.000** |
| False answers on unanswerable (test) | — | **0** |
| Answer recall (test, n=39 answerable) | — | 0.590 |
| Citation precision (test) | — | 0.804 |
| Answers with ≥ 1 gold citation (test) | — | 0.913 |
| End-to-end p95 incl. gate + post-check (test) | — | **543 ms** (mock generator) |
| Streaming TTFT p95 (test) | — | 624 ms |
| **Faithfulness, real model (dev / test)** | — | **0.875 / 0.989** (`gemini-3.1-flash-lite`, LLM judge) |
| Answers fully faithful (dev / test) | — | 0.778 / 0.923 |
| False answers on unanswerable, real model (dev / test) | — | **0 / 0** |
| Cited gold doc on held-out, real model | — | **1.000** |
| End-to-end p50 / p95, real model (test) | — | 441 / 3475 ms (free tier) |
| **Tool-choice accuracy**, router / model (dev) | — | **1.000 / 0.900** |
| Tool-choice accuracy, router / model (test) | — | **1.000 / 1.000** (5 of 6 calls scored) |
| Invented ticket IDs, model arm | — | **0 / 15 calls** |
| Cost per query | $0 (local embeddings) | local $0; hosted **unpriced** (`cost_priced: false`) |
| Coverage with `GATE_FALLBACK=true` (dev / test) | — | **0.467 / 0.436** (strict: 0.400 / 0.333), still 0 false answers |
| Cost of that coverage | — | 2.1× model calls, 2.9× p95 latency — so it ships **off** |

With 110 questions the retrieval comparison has teeth: hybrid **fixes dense's recall miss on both splits** (dev 0.933 → 1.000, test 0.949 → 1.000) at +5 ms p95. On the answering side the gate is deliberately conservative — **zero false answers on 26 unanswerable questions**, at the cost of escalating **41%** of answerable held-out questions. That trade-off is the open problem, and it is measured rather than hidden: see [docs/EVALUATION.md §8–§9](docs/EVALUATION.md).

The two rows that used to carry `not measured` are now both filled in, and one of them argues **against** the model: on tool selection the deterministic regex router matches or beats the hosted model (dev 1.000 vs 0.900) at 0.1 ms instead of 1.6 s, so the router stays the first pass and the model is used only where the router has no opinion — [docs/EVALUATION.md §11](docs/EVALUATION.md). Neither arm ever invented a ticket ID across 15 model-driven calls.

The faithfulness row is the one that used to say `not yet measured`. It is measured now: a hosted generator (`gemini-3.1-flash-lite`) answers, and an LLM judge splits each answer into atomic claims and checks every claim against the chunk it cites — **0.875 on dev, 0.989 on held out**, with the judge error rate recorded (0/31) and three flagged claims audited by hand (all three were *judge* mistakes, so the number is a lower bound). What changed when the generator became real: the answered rate dropped from 0.689/0.590 to **0.400/0.333** and *the entire drop was the post-check retracting ungrounded answers* (`UNSUPPORTED_CLAIMS` 13 dev / 10 test). The mock never produced an ungrounded sentence, so that failure mode was invisible before. Full breakdown and the four bugs this run caught: [docs/EVALUATION.md §10](docs/EVALUATION.md).

**Cross-encoder reranking was measured and is disabled by default**: on 110 questions it costs recall on the test split (0.974 vs 1.000) and 15–20 points of MRR, for **26× the latency**. The ablation is reproducible (`make eval`) and explained in [docs/EVALUATION.md](docs/EVALUATION.md#3-results). It is still used where it earns its keep: as the *relevance scorer* inside the grounding gate.

| Metric | Baseline `E0` dense | `E1` hybrid | `E2` hybrid + rerank |
|---|---:|---:|---:|
| Recall@5 (dev) | 0.933 | 1.000 | 1.000 |
| Recall@5 (test) | 0.949 | 1.000 | 0.974 |
| MRR@5 (dev) | 0.838 | 0.833 | 0.765 |
| rerank latency p95 (dev) | — | 34 ms | 685 ms |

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
curl "localhost:8000/v1/retrieval/debug?q=how+do+I+add+CORS&mode=hybrid&debug=true"

# grounded answer with citations
curl -s localhost:8000/v1/chat -H 'content-type: application/json' \
  -d '{"message":"How do I allow cross-origin requests from my frontend?"}' | jq

# abstention: out-of-domain question, structured reason code, no guessing
curl -s localhost:8000/v1/chat -H 'content-type: application/json' \
  -d '{"message":"How do I rotate my Stripe API key?"}' | jq '.abstained, .abstain_reason'
```

No shell needed either:

```bash
make chat Q="How do I send a 201 status code when a new resource is created?"
```

### Chat contract

```jsonc
{
  "answer": "…allow_methods… [1] … [2]",      // inline [n] markers, 1 = best evidence
  "citations": [{"n": 1, "title": "...", "section_path": "...", "url": "...", "quote": "..."}],
  "abstained": false,
  "abstain_reason": null,                      // NO_RESULTS | LOW_SCORE | LOW_MARGIN |
                                               // LOW_COVERAGE | UNSUPPORTED_CLAIMS |
                                               // SAFETY | UPSTREAM_FAILURE
  "confidence": {"level": "high", "top1_relevance": 6.51, "margin": 1.83, "coverage": 1.0},
  "tool_call": {"state": "pending_confirmation", "tool": "create_support_ticket",
                "confirmation_token": "cfm_…", "expires_in": 300},
  "postcheck": {"passed": true, "citation_recall": 1.0, "unsupported_ratio": 0.0},
  "degraded": false, "usage": {"tokens_in": 1120, "tokens_out": 89, "cost_usd": 0.0}
}
```

### Streaming

```bash
curl -N localhost:8000/v1/chat/stream -H 'content-type: application/json' \
  -d '{"message":"How do I allow cross-origin requests from my frontend?"}'
```

```
event: meta        {"request_id":"req_…","session_id":"sess_…","retrieval_ms":69.0}
event: citations   {"citations":[{"n":1,"url":"https://fastapi.tiangolo.com/tutorial/cors/",…}]}
event: delta       {"text":"* `allow_methods` - A list of HTTP methods"}
…
event: done        {"answer":"…","abstained":false,"retracted":false,"latency_ms":{"ttft":363.0,"total":364.0}}
```

Three rules make streaming honest rather than cosmetic:

1. **The gate runs before the first token** — weak evidence produces `meta → abstain → done`, no text at all.
2. **The first ~50 characters are buffered** — a model that opens with "I don't know" becomes a structured abstention instead of text you have to un-render.
3. **`done.answer` is authoritative, `done.retracted` is explicit.** Tokens cannot be unsent: if a post-check fails mid-stream, the stream says so and carries the safe text.

Measured TTFT (retrieval + gate, mock generator): **p50 360 ms / p95 568 ms** — see [docs/EVALUATION.md](docs/EVALUATION.md#9-grounded-answers---chat-level-results-phase-2-measured).

State-changing tools never run on the model's word alone: the response carries a single-use
`confirmation_token` bound to the caller + session, and the ticket is created only when the
client posts it back (`{"confirmation_token": "cfm_…"}`). `customer_id` is taken from the API key,
never from the model, and a ticket belonging to another key is refused with `FORBIDDEN`.

Production-shaped storage: `make up` starts Postgres+pgvector and Redis via Docker Compose, then `STORE_BACKEND=postgres make ingest`. Both backends implement the same [`Store`](app/store/base.py) protocol.

Ships as a container: `make docker-build && make docker-up` builds one multi-stage image that runs
as uid 10001 and reuses it for the API *and* the ingester (`docker/entrypoint.sh`), with
healthcheck-gated `depends_on` in [`docker-compose.yml`](docker-compose.yml). CI builds the image with
`WITH_EXTRAS=0` and boots it; `make docker-smoke` performs the same boot check locally (`/healthz`,
the three UI pages, a 401 without a key, an answered chat with one). The CI job that automates that
check is committed but **not pushed yet** — it edits a workflow file, which needs a token with the
`workflow` scope (`pending-ci-docker-job.patch` in the working tree). `tests/test_deploy_assets.py`
pins non-root, the healthcheck body, healthcheck-gated dependencies and the absence of baked secrets. Runbook and known limits:
[docs/DEPLOY.md](docs/DEPLOY.md).

## What works today

- Heading-aware ingestion with content-hash dedupe; re-running it adds **0** chunks and takes ~0.2 s (deterministic re-index, `KB-07`)
- Dense (pgvector/numpy) + BM25 + RRF hybrid retrieval, per-retriever debug output
- Cross-encoder reranking, measured and off by default (see above)
- Versioned evaluation harness with bootstrap confidence intervals
- **`POST /v1/chat`**: grounded answers with inline citations, abstention with reason codes, per-turn gate/confidence/postcheck telemetry
- **Prompt-injection defence** in depth: delimited untrusted context, a canary token the model must never repeat, post-checks that drop unresolved citations, flag invented ticket IDs and secret-like strings
- **Three mock tools** (`create_support_ticket`, `get_ticket_status`, `escalate_ticket`) behind a strict allowlist, pydantic schemas with `extra="forbid"`, server-assigned IDs, idempotency keys and a single-use confirmation token (TTL 300 s)
- **Auth + limits**: hashed API keys with scopes (`chat`, `ticket`, `admin`), sliding-window rate limits (20 chat/min, 429 + `Retry-After`), uniform error envelope with request IDs
- **`POST /v1/chat/stream`**: real SSE with prefix-buffered safety, TTFT measured, retraction contract documented
- **Deploy**: one image for API + ingester, non-root, `/readyz`-gated compose stack, runbook;
- `/healthz`, `/readyz`, `/v1/retrieval/debug`, `/v1/tickets/{id}`; **215 tests**; ruff + ruff format + mypy + CI

**Not built yet:** LLM-judge faithfulness and correctness (needs `OPENAI_API_KEY`), tool-call accuracy against a hosted model, a UI.

## Repository layout

```
app/
  api/          HTTP layer: routes, API-key auth + scopes, rate limits, error envelope
  api/static/   the UI (package data): index.html · chat.html · explorer.html · base.css · app.js
                no build step, no CDN — served by the same process at /, /chat, /explorer
  core/         domain: chunking, retrieval, fusion, gate, citations, post-check, prompts, tools
  llm/          provider adapters (mock | openai | ollama) behind one Protocol
  embed/        embedding adapters (local ONNX | hash for tests)
  retrieval/    dense + BM25 + RRF + reranker + pipeline
  store/        Store protocol: SQLite (dev/CI) and Postgres+pgvector (prod)
  services/     orchestration: sessions, confirmations, ChatService (retrieve→gate→generate→tool→post-check)
  config.py     validated settings, feature flags
data/
  SOURCES.md    corpus provenance + licences
  raw/          fetched documents (git-ignored)
eval/
  datasets/     versioned questions: v0.3 = 110 (dev/test split, 26 unanswerable)
  reports/      committed run artifacts (JSON + Markdown): retrieval, gate, chat
docs/           PRD, architecture, evaluation, deploy runbook, architect one-pager, screens/
tests/          215 tests: unit · API contract · auth/limits · safety · tools · deploy assets · UI
```

## Secrets & configuration

Configuration is environment-only (12-factor): `app/config.py` reads validated settings from
env vars, `.env` is a local convenience, `.env.example` documents every variable with **empty**
values. Nothing sensitive is ever in the repo, and that is enforced rather than hoped for:

| Control | Where | What it stops |
|---|---|---|
| `.gitignore` (`**.env` family, `*.pem`, `*.key`, `id_rsa*`, `credentials.json`, `.netrc`, `*.db`, `data/raw`, `data/index`) | repo root | a key, a dump or a fetched corpus being committed |
| `.dockerignore` (same secret patterns) | repo root | a secret baked into an image layer, where `rm` no longer helps |
| `tests/test_secrets_hygiene.py` (**23 tests**) | CI | a `.gitignore` line quietly disappearing, a provider-shaped string in the tree, a non-empty value in `.env.example`, a key appearing in startup logs, and any `.env` that was ever added to history |
| `.pre-commit-config.yaml` | local | the same mistakes before they become commits (`detect-private-key`, `detect-aws-credentials`, `block-dotenv`) |
| gitleaks | CI | provider-shaped credentials anywhere in the diff |
| `pip-audit` | CI | known CVEs in the dependency set |

```bash
cp .env.example .env          # fill in locally; .env is git-ignored
make keys KEY=<random> SCOPES="chat ticket"   # prints the hash for AUTH_API_KEYS
make secrets                  # run the hygiene suite on its own
```

`AUTH_API_KEYS` stores **sha256 hashes**, never keys — a database or log leak does not hand anyone
a working credential. `APP_ENV=prod` refuses to start with an empty key table, so "no auth" cannot
be a production default.

> If a key has ever been pasted into a chat, an issue or a commit, rotate it. Deleting the commit
> is not a fix — forks, clones and CI caches keep it alive.

## Known limitations

Written down as they are found, not after the fact (PRD §26, §28).

- English-first corpus; non-English questions are answered with an explicit coverage note or abstained (`I18N-02`), not silently degraded.
- Evaluation labels are currently single-annotator; judge agreement will be reported next to every judge-based metric (PRD §14.3).
- The gate is conservative: on held-out data it escalates **41%** of answerable questions. Zero wrong answers is the right failure mode for support, but the deflection loss is real — a better relevance signal is the next experiment (EVALUATION W7–W9), not a lower threshold.
- Reranking is implemented but unproven: on the current dev/test splits it does not beat plain hybrid, and it is 20× slower than the entire retrieval step.
- Ticket tools are mocks against a local table — no real helpdesk integration (PRD §3.3).
- Faithfulness **is** measured with a hosted model (§10 of the evaluation doc), but judge and generator are the same model: a second judge model would remove that self-preference bias, and this key's free tier 429s every `*-pro` model. Answer *correctness* against a reference answer is still unmeasured - the dataset carries gold documents, not gold answers.
- Confirmation tokens, rate limits and sessions are **in-process**: correct for one instance, and the first thing to move to Redis before running more than one replica.
- Streaming has no tool calls by design (a tool call only exists when the stream ends), so ticket requests are routed deterministically in that mode — same behaviour for every provider, but a hosted model cannot choose a tool mid-stream.
- SSE is a single-process endpoint: no resume, no backpressure handling beyond uvicorn's, and no fan-out to multiple replicas.
- Sessions are capped at 10 turns with no summarisation, so long conversations lose early context.

## Documentation

[PRD](docs/PRD.md) · [Architecture](docs/ARCHITECTURE.md) · [Sources](data/SOURCES.md) — API reference, evaluation methodology, security model, runbook and demo script land with the phases that produce them (PRD §23).

## Licence

MIT — see [LICENSE](LICENSE). The indexed corpus carries its own licences; see [data/SOURCES.md](data/SOURCES.md).
