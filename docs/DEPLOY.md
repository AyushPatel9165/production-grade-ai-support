# Deploying Production-Grade AI Support

Everything here is designed so that the **same image** runs the API, the ingester and
one-off commands. There is no second Dockerfile and no "works on my machine" step.

> **Honesty note:** the Docker assets are validated by CI (build + boot + `/healthz`
> smoke test) and by `tests/test_deploy_assets.py`, not by a hand-run on a server in
> this repository's history. The compose stack targets a host with Docker; the
> sandbox that produced these commits has no Docker daemon, so nothing here claims a
> verified production deploy.

---

## 0. Before anything else: the key

`APP_ENV=prod` validates `AUTH_API_KEYS` at startup and refuses to boot without it, so
`docker compose up` requires it *before* the first run:

```bash
make keys KEY="$(openssl rand -hex 16)" SCOPES="chat ticket admin"   # prints the hash
echo "AUTH_API_KEYS=chat,ticket,admin:<hash-from-above>" >> .env
make docker-up
```

The compose file now interpolates `AUTH_API_KEYS` with `${AUTH_API_KEYS:?...}`, so a missing
key is a clear compose error instead of a traceback inside a container that keeps restarting.
This was a real bug until `compose-smoke` (CI) ran the documented path end to end.

## 1. The 60-second version

```bash
cp .env.example .env          # set POSTGRES_PASSWORD, keep LLM_PROVIDER=mock to start
make docker-up                # db + redis -> ingest (one-shot) -> api
open http://localhost:8000/docs
make docker-logs              # follow
```

`make docker-up` runs, in order:

1. `db` (pgvector/pg16) and `redis` start and must pass their healthchecks;
2. the `ingest` **one-shot** service fetches nothing (the corpus manifest is baked in)
   but chunks + embeds `data/raw` into Postgres — it reuses the API image;
3. the `app` service starts with `STORE_BACKEND=postgres` and only after `db` is healthy.

Check it:

```bash
curl -s localhost:8000/healthz            # liveness: no store access
curl -s localhost:8000/readyz             # readiness: 200 + status=ready once indexed
curl -sI localhost:8000/ | head -1        # the UI: text/html, no separate frontend container
curl -s localhost:8000/v1/chat -H 'content-type: application/json' \
  -H "x-api-key: $DOCPILOT_KEY" \
  -d '{"message":"How do I allow cross-origin requests from my frontend?"}' | jq
```

## 2. What each piece is for

| Service | Why it exists | Notes |
|---|---|---|
| `app` | the API **and** the UI (`/`, `/chat`, `/explorer` are served by the same process; `/assets` is a static mount) | healthcheck greps `/readyz` **body** for `"status":"ready"` — an empty index answers `200 not_ready`, so checking the status code alone would call an un-ingested container healthy |
| `db` | pgvector **+** Postgres full-text (`ts_rank_cd`) in one instance | one database, not three services — dense and BM25 share the same rows |
| `redis` | provisioned for the multi-replica path | **not used yet**: sessions, confirmation tokens and rate limits are in-process. See §5 |
| `ingest` | builds the index, then exits | `docker compose --profile init run --rm ingest` re-runs it; `RESET_INDEX=true` rebuilds from scratch |

Volumes: `pgdata` (database), `modelcache` (fastembed/HF models, ~90 MB), `rawsrc`
(fetched documents shared read-only with the API).

## 3. Configuration

Everything comes from environment variables, validated at startup by `app/config.py`
(pydantic-settings). The ones that matter in production:

| Variable | Default | Why you would change it |
|---|---|---|
| `APP_ENV` | `prod` in the image | `prod` **refuses to start** with an empty `AUTH_API_KEYS` — that is deliberate |
| `AUTH_API_KEYS` | empty | `scope[,scope]:<sha256>`, entries separated by `;` — the **hash** of the key, never the key itself; generate with `make keys KEY=... SCOPES="chat ticket"` |
| `LLM_PROVIDER` | `mock` | `openai` / `ollama` for real generation (`OPENAI_API_KEY`, `LLM_MODEL`) |
| `EMBEDDING_BACKEND` | `fastembed` | `hash` only for smoke tests — it is not a semantic model |
| `STORE_BACKEND` | `postgres` | `sqlite` for a single-box demo without Postgres |
| `GATE_RELEVANCE_MIN` / `GATE_MARGIN_MIN` | `0.0` / `0.25` | fitted on the dev split; re-fit with `make eval-gate` if you change the corpus |
| `RATE_LIMIT_CHAT_PER_MIN` | `20` | per API key, per process |
| `WEB_CONCURRENCY` | `1` | **keep 1** unless you move state to Redis (§5) |

Secrets: the compose file reads `.env`. On a real host use your platform's secret
store (Systemd `EnvironmentFile=` with `chmod 600`, Fly/Render secrets, or a vault) and
never bake `.env` into the image — `.dockerignore` already excludes it.

## 4. Rebuilding the index

```bash
make docker-ingest                       # incremental: 0 added when nothing changed
RESET_INDEX=true make docker-ingest      # drop and rebuild
```

Ingestion is idempotent: chunks are de-duplicated by content hash, so a re-run of an
unchanged corpus adds **0** chunks (measured: 662 chunks, ≈ 230 ms). `index_meta`
records the embedding model and chunking parameters, so a query embedded with a
different model is refused instead of returning nonsense neighbours.

## 5. Scaling beyond one container

The API keeps three things in process memory. That is correct for one replica and
wrong for two:

| State | Where it lives | What to do before scaling out |
|---|---|---|
| session history | `app/services/sessions.py` | move to Redis (`session:<id>` hash, TTL) |
| confirmation tokens | `app/services/confirmations.py` | Redis with `SETNX` + TTL; the single-use guarantee becomes atomic |
| rate-limit windows | `app/api/security.py` | Redis sliding window (ZSET) or a gateway limiter |

Until then, scale **reads** by adding containers **with sticky sessions**, or accept
that a confirmation may land on a replica that never issued the token (it will return
`CONFIRMATION_EXPIRED` — safe, but annoying). `docker-compose.yml` intentionally sets
`WEB_CONCURRENCY=1` so `--workers 4` cannot silently break the confirmation flow.

## 6. Deploy targets

**Any VPS with Docker** (smallest moving parts):

```bash
git clone <repo> && cd production-grade-ai-support
cp .env.example .env && vim .env          # POSTGRES_PASSWORD, AUTH_API_KEYS, LLM_PROVIDER
make docker-up
```

Put a reverse proxy in front and keep the streaming endpoint unbuffered:

```nginx
location /v1/chat/stream {
    proxy_pass http://127.0.0.1:8000;
    proxy_buffering off;              # or TTFT becomes total latency
    proxy_read_timeout 300s;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

**Managed platforms** (Fly.io / Render / Railway): deploy the image, attach a Postgres
with pgvector, run `ingest` once as a release command, and set `AUTH_API_KEYS`,
`DATABASE_URL`, `LLM_PROVIDER`. The image already binds `0.0.0.0` and honours `PORT`.

## 7. Operating it

| Symptom | First check | Likely cause |
|---|---|---|
| `/readyz` → `200 not_ready` | `documents` / `chunks` counts | index never built — run the ingest job (`documents: 0` confirms it) |
| `/readyz` → 503 | `docker compose logs app` | database unreachable or wrong `DATABASE_URL` |
| container marked unhealthy although the API answers | healthcheck grep | `/readyz` says `not_ready`: ingestion has not run yet |
| chat returns `UPSTREAM_FAILURE` | `LLM_PROVIDER`, provider key, `docker compose logs app` | the model call failed; the service abstained instead of guessing |
| chat returns `LOW_SCORE` for known-good questions | `GATE_RELEVANCE_MIN`, `GATE_MARGIN_MIN` | corpus changed and the gate was never re-fitted |
| all callers get `429` | `RATE_LIMIT_CHAT_PER_MIN` | one key is being shared, or a loop |
| `/` returns JSON instead of the home page | image tag | old image: the UI ships as package data (`app/api/static`) since v0.3 |
| `CONFIRMATION_EXPIRED` | replica count | tokens are in-process (§5) |

Logs are one JSON object per line with `request_id`, route, status and latency per request,
and every pipeline stage opens a span (`trace_id`, `span_id`, `parent_id`, `duration_ms`) in
the `app.spans` logger - enough to follow one turn across retrieve → gate → generate →
post-check without a tracing backend.

### 7.1 Customer data retention on a public demo

If the demo accepts tickets, it collects strangers' half-written problem descriptions. Two
commands exist for that, and one cron job should call the second:

| what | how |
|---|---|
| inspect what would be deleted | `production-grade-ai-support reset-demo --dry-run` |
| delete tickets/audit/idempotency, keep the index | `production-grade-ai-support reset-demo` (or `scripts/nightly_reset.py`) |

```cron
# /etc/cron.d/production-grade-ai-support-demo
17 3 * * *  cd /srv/production-grade-ai-support && production-grade-ai-support reset-demo >> /var/log/production-grade-ai-support-reset.log 2>&1
```

The command prints the index counts before and after and exits non-zero if the chunk count
changed - a reset that breaks the demo is worse than no reset. `--keep-days` is deliberately
unimplemented: it exits 2 rather than guessing at retention SQL for a backend it cannot see.

### 7.2 Operator endpoints added with the last pass

| endpoint | scope | what it is for |
|---|---|---|
| `GET /v1/ops/audit?limit=` | admin | every tool invocation with its phase, outcome and a sha256 of the arguments (never the text) |
| `POST /v1/summary` | chat | deterministic handoff summary: symptoms, steps already tried, evidence, suggested P0/P1/P2 |
| `GET /v1/admin/documents` | admin | what is actually indexed, including retired pages |
| `POST /v1/admin/documents` | admin | write one Markdown page into the corpus and index it (path-checked against the corpus root) |
| `POST /v1/admin/documents/{id}/retire` · `/restore` | admin | soft-delete and un-delete without destroying anything |
| `POST /v1/chat` + `Idempotency-Key` | chat | retries return the first answer (`idempotent_replay: true`) instead of a second ticket; a different body under the same key is a `409 IDEMPOTENCY_CONFLICT` |

Quality is a scheduled job, not a memory: `.github/workflows/eval-nightly.yml` runs the
retrieval, safety and chat evals nightly and `scripts/check_eval_floors.py` fails the build if
any of ten gated metrics drops below its floor.

## 8. What is deliberately not here

- **No Kubernetes manifests.** One compose file is the honest scope for this project;
  inventing a Helm chart nobody runs would be decoration.
- **No TLS termination.** Use Caddy/nginx/the platform; the app speaks plain HTTP
  behind a proxy and trusts `X-Forwarded-*`.
- **No auto-migrations.** The schema is created idempotently on startup; a real
  product would move to Alembic (PRD §9.4).
- **No blue/green.** The ingest job is idempotent and additive, so a rolling restart
  is enough at this stage.

## PDF ingestion in the image

PDF support needs `pypdf` (the `docs` extra). The Dockerfile installs it (`pip install
".[docs]"`), and the same two commands index a PDF corpus:

```bash
cp manual.pdf data/fastapi-docs-en/           # any directory under your corpus set
make ingest                                   # pages become `## Page N` sections
```

Without the parser, ingestion stops with one line naming the file and the fix
(`pip install '.[docs]'`) - it does not half-index a corpus.
