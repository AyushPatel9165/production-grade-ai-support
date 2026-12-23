# PRD §17.1 endpoint contract — implementation status

The PRD's endpoint table is the API contract. This page records, row by row, whether the service
implements it, and where it deliberately does not, why. `tests/test_prd_endpoints.py` parses this
table and compares it with the running app's OpenAPI schema, so a row cannot drift out of sync
with the code: adding an endpoint without recording it here fails the build, and recording one as
implemented that does not exist fails it too.

| Endpoint | PRD auth | Status | Notes |
|---|---|---|---|
| `GET /healthz` | none | implemented | Process-only liveness; does not touch the store |
| `GET /readyz` | none | implemented | Real dependency probe: asks the store a question, 503 when it cannot answer |
| `POST /v1/chat` | `chat` | implemented | Idempotency-Key supported; confirmation token continues a tool turn |
| `POST /v1/chat/stream` | `chat` | implemented | SSE: `meta` → `citations` → `delta`… → `done` |
| `GET /v1/sessions/{session_id}/messages` | `chat`, owner | implemented | Owner-scoped (403 for another principal); in-process, so `durable: false` |
| `POST /v1/feedback` | `chat` | implemented | `rating` is -1/0/1, attached to a `request_id` |
| `GET /v1/tickets/{ticket_id}` | `ticket`, owner/agent | implemented | Owner or admin scope |
| `POST /v1/tickets/{ticket_id}/escalate` | `ticket`, owner/agent | implemented | Same handler as the chat tool; no token because the caller is the confirmation |
| `GET /v1/retrieval/debug` | `admin` | implemented | Was **unauthenticated** until this audit; now admin-scoped |
| `POST /v1/admin/reindex` | `admin` | implemented | Synchronous and deterministic; returns the counters, 503 (not 500) when the corpus is absent |
| `GET /metrics` | `admin`/internal | implemented | Prometheus text, deliberately outside the OpenAPI schema; deploy it behind the internal network |
| `POST /v1/tools/create_ticket` | `ticket` | **superseded** | Replaced by the confirmation flow inside `POST /v1/chat`: a state-changing tool returns `state: pending_confirmation` plus a single-use token bound to the principal and session, and only a second request with that token acts. A direct "create a ticket" endpoint would be a way *around* the gate the rest of the system is built on |
| `POST /v1/admin/eval/runs` | `admin` | **not implemented** | Evals are launched from CI and `make` (`make eval-chat`, `make eval-gate-v2`, …). They take minutes and need a model key; an HTTP trigger would need a job queue and a worker to be honest about it. A synchronous 10-minute request is worse than a Makefile target, and a fire-and-forget thread in the API process is worse than both |
| `GET /v1/admin/eval/runs/{run_id}` | `admin` | **not implemented** | Follows from the row above: there are no HTTP-triggered runs to report on |
| `GET /v1/openapi.json` | none | implemented | Served by FastAPI as `/openapi.json` (docs at `/docs`); the PRD path prefix reflects an earlier draft |

Two rows are deviations, both recorded rather than hidden. `POST /v1/tools/create_ticket` is
**superseded on purpose and in the safe direction**: the only way to create a ticket is the
confirmed tool turn, which is what stops a model from acting on its own. The eval-run endpoints are
**absent on purpose**: the honest alternative to a job queue is not a fake one.
