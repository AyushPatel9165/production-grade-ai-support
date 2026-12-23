# Independent verification — 2026-12-22

The acceptance question was *"is anything actually wrong, or is it all done?"* This document is
the answer, and it is written from a **fresh clone of `513af07`**, not from the working tree and
not from CI's word: every claim below was reproduced locally, most of it by driving a running
server over HTTP.

Method, in one line: `git clone` → `pip install -e ".[dev]"` → full suite → boot uvicorn with
`LLM_PROVIDER=mock` on a copied `data/index/support.db` (55 documents / 662 chunks) → exercise
every public route, including the failure paths, with real keys and real rate limits.

## What reproduced

| Claim | How it was checked | Result |
|---|---|---|
| Test suite is green | `python -m pytest` in the fresh clone | **409 passed, 6 skipped** (skips = optional `pypdf` docs extra) |
| Lint/type gates | `ruff check`, `ruff format --check`, `mypy app` | clean, 44 files |
| Service boots and serves | `/healthz`, `/readyz` | `ok` v0.3.0 / `ready`, 55 docs, 662 chunks, `bge-small-en-v1.5` |
| Grounded answer with citations | `POST /v1/chat` "How do I add CORS middleware?" | answered, **2 citations**, gate top1 7.9059 / margin 0.8021, postcheck `passed=true` |
| Abstention is real | unanswerable question | `LOW_SCORE`, no citations, no invented text |
| Auth | request without key | `401 UNAUTHENTICATED` |
| Idempotency | replay + body change | replay flagged, **409** on reuse with a different body |
| Rate limit | ~17 rapid calls | **429** |
| Streaming | `POST /v1/chat/stream` | `meta` → `citations` → `done` SSE events |
| Tool flow | ticket request → `confirmation_token` → confirm | executed **once**, audited `pending_confirmation` → `executed_confirmed`, `GET /v1/tickets/TKT-…` returns it |
| Audit log stores hashes | `/v1/ops/audit` | `args_stored: sha256 hash only` |
| Observability | `/metrics` | spans with `trace_id`/`span_id`/`duration_ms`, gate and postcheck spans |
| UI | `/`, `/chat`, `/explorer`, `/dashboard`, `/assets/*` | all 200 |
| Secret hygiene | full-history scan for `ghp_`/`sk-`/`AIza` | only test fixtures; no `.env` or `.pem` ever tracked |

## What was broken

### 1. `/v1/summary` summarised the bot's own answer as the customer's complaint — fixed

Found by calling the endpoint, not by reading it. `POST /v1/summary` returned:

```
question  : "In the main tutorial you read how to add Custom Middleware … [1]"
symptoms  : ["In the main tutorial …", "[1] You will read about …", "[3]"]
evidence  : []
```

Two separate defects:

- The endpoint took `history[-1]["content"]` as the question. The last message in a session is
  normally the **assistant's** answer, so the handoff document a human agent receives described
  the bot's prose as the customer's problem, with a title and "symptoms" derived from it.
- The evidence list was empty because the citation objects and the gate verdict lived only on
  the response, and the summary is rebuilt from the session, which stores text only.

Fixes: the question now comes from the last **user** turn (`app/api/main.py`); `SessionStore`
keeps the last five turns' citation set, confidence and reason code
(`remember_answer`/`answers`), written at the same single choke point in `ChatService.handle()`
that already does redaction; `build_summary` accepts citation dicts as well as objects.

Verified against the live server after the fix:

```
question  : "how do I add CORS middleware to my app?"
symptoms  : ["how do I add CORS middleware to my app?"]
confidence: high, abstain_reason: null, customer_turns: 1, assistant_turns: 1
evidence  : [fastapi-docs-en/advanced/middleware.md, fastapi-docs-en/tutorial/middleware.md]
```

Multi-turn keeps the latest question (`"and how do I restrict it to one origin?"`, 2/2 turns),
an abstained turn carries `LOW_SCORE`, an empty session yields an empty handoff, and an explicit
`message` in the body still overrides the session. Pinned by `tests/test_session_invariants.py`
(every branch of `handle()` must record the customer turn; the question is never the bot's
prose), the three new tests in `tests/test_summary.py`, and two startup tests in
`tests/test_readiness.py`.

### 2. A margin threshold with the reranker off silences the whole service — warning added

`GATE_MARGIN_MIN` is fitted against **cross-encoder** scores (a good question measured 0.80).
With `GATE_USE_CROSS_ENCODER=false` the same threshold is compared against fused retriever
scores around 0.03, so the service abstained on *every* question — including a textbook CORS
question — while `/healthz` and `/readyz` both reported perfect health. That is how a healthy-
looking deployment quietly stops answering.

The configuration is legal (offline / reranker-free runs exist), so it is not refused: startup
now logs `GATE_MARGIN_MIN=… with GATE_USE_CROSS_ENCODER=false … set GATE_MARGIN_MIN=0` and
increments `config_warnings_total`.

### 3. Not a bug: "the ticket tool never executes"

An earlier pass through the API saw `tool_call.state == "pending_confirmation"` and no ticket
after confirming. Cause was the **API key used for the probe**, which carried `chat,admin` but
not the `ticket` scope. With a correctly scoped key the full flow works: token issued → confirm
→ `TKT-0002` created → audited → retrievable at `/v1/tickets/TKT-0002`. Recorded here because a
false alarm that costs an audit is worth as much documentation as a bug.

Three caveats stay in place and are unchanged by this pass: a confirmation sent by a caller
without the `ticket` scope returns 200 without executing (it does not error), the confirming
response reports the new ticket id in `answer` with `tool_call: null` rather than echoing the
call (the audit log is the authoritative record), and tool selection is a deterministic router
first, model second, as measured in [EVALUATION.md §11](EVALUATION.md).

## Known gaps, unchanged

These are the same items the audit already reports as caveats; verification did not overturn them:

- **Abstention is over-eager on unanswerable-adjacent questions**: 41% of answerable held-out
  questions escalate. Follow-up work done after this audit: `eval/gate_v2.py` compares four rival
  relevance signals against the ceiling and finds that every rule buying answered rate also buys a
  false answer, so the gap is a signal problem with a named prerequisite (a dev set of ≥300
  questions). Recorded in `docs/EVALUATION.md` §17; nothing about the default changed.
- **RET-12 (query expansion) stays off**: recall@5 +0.0667 but nDCG@5 −0.0215 on dev; the
  decision rule is code (`eval/expansion.py::decide`) and the held-out gain that contradicts it
  is reported without being acted on (the decision predates the run).
- **Mock provider in local smoke runs**: the local verification used `LLM_PROVIDER=mock`, so it
  checks plumbing and grounding, not model quality. Model-quality numbers come from the hosted
  runs recorded under `eval/reports/`.
- **Cross-encoder reranking disabled** by default (26× latency, recall loss on held-out);
  enabled only as the gate's relevance scorer.

## After the fix, on `main`

Pushed as `7dd76e0` and confirmed by the same pipelines that gate every other number:

- `ci` run **51148346516** (`7dd76e0`) — **success** (quality + docker + compose-smoke)
- `eval-nightly` run **51149581251** (`7dd76e0`, dispatched to check the floors on this exact
  tree) — **success**, all 11 gated metrics at or above floor

## Live service with the hosted model (2026-12-23)

Everything above was driven with `LLM_PROVIDER=mock`. The same routes were then exercised against
a **real generator** (`gemini-3.1-flash-lite` over Gemini's OpenAI-compatible endpoint) on the real
index, because a harness that only passes with the extractive stub is not evidence:

| check | result |
|---|---|
| `POST /v1/chat` "How do I add CORS middleware?" | answered, **2 citations** (`tutorial/cors.md`), postcheck `passed` with `unsupported_ratio 0.0`, gate high (top1 7.9059) |
| token accounting | `tokens_in 1357 / tokens_out 126`, `cost_priced: false` at the time — the model had no price entry then, so no cost was claimed (priced since: `$0.00053` per answered question, EVALUATION §21) |
| the answer itself | a numbered list with `[4]` markers — the shape that used to be retracted before §18, now delivered |
| unanswerable question | `abstained: true`, `LOW_SCORE`, 0 citations, gate top1 −11.36 |
| `POST /v1/chat/stream` | `meta` → `citations` → `delta` … over SSE, first event at **530 ms** |

## CI on the newest tree

- `ci` run **51254798321** (`a101300`) — **success**
- `eval-nightly` run **51254798254** (`a101300`) — **success**, all 11 gated metrics at or above
  floor

## Verdict

The 160/160 audit holds on re-measurement. One real bug was found and fixed (`/v1/summary`
quoting the assistant), one footgun was made visible (margin without reranker), one suspected
bug was disproved (tool execution). After the audit, the one remaining open problem was taken
on: `eval/gate_v2.py` measures four rival gate signals against the 41% escalation ceiling
(`docs/EVALUATION.md` §17) and shows the ceiling is not a threshold artefact - no rule gains
answered rate on both splits without buying a false answer, so nothing was enabled and the
prerequisite (a dev set of ≥300 questions) is written down. Suite after both: **466 passed,
2 skipped**; ruff and mypy clean; `scripts/audit_requirements.py --check` consistent at 160
requirements / 100.0%.

## Second judge + the rerank that was not running (2026-12-23)

| check | command | result |
|---|---|---|
| model catalogue probed instead of guessing | `GET /v1beta/models` (54 `generateContent` models) | `gemini-2.5-flash` retired → 404 "no longer available to new users"; `gemini-3.5-flash-lite` usable |
| dev chat eval, rerank on, second judge | `FEATURE_RERANK=true RETRIEVAL_MODE=hybrid_rerank JUDGE_MODEL=gemini-3.5-flash-lite python -m eval.chat_eval --split dev --judge` | answered 0.644, **0 false answers**, faithfulness **0.8991**, judge errors **0/29**, citation precision 0.796 → `eval/reports/chat_dev_20261223T1059.json` |
| held-out chat eval, same config | same command with `--split test` | answered 0.487, 0 false answers, faithfulness **0.9039**, judge errors **0/19**, citation precision **0.886** → `eval/reports/chat_test_20261223T1104.json` |
| gate calibration on the *shipping* mode | `python -m eval.gate --split dev --mode hybrid_rerank` | answer recall 0.689 → **0.711**, false abstentions 14 → 13, abstain recall 1.000, 0 false answers → `eval/reports/gate_calibration_dev.json` |
| identity reranker honesty | `pytest -q tests/test_retrieval.py` | `degraded=True` + reason pinned |
| full suite | `PYTHONPATH=/tmp/nofe python -m pytest -q` | **501 passed, 0 failed, 0 skipped** |
| lint / types / audit / floors | `ruff check`, `ruff format --check`, `mypy app`, `audit_requirements.py --check`, `check_eval_floors.py` | clean · 44 files · **160/160 (100.0%)** · **17/17 floors** |

What this pass fixed: the gate calibration hardcoded `mode="hybrid"` (so it never scored the mode
that ships), and `hybrid_rerank` with `FEATURE_RERANK=false` served the fused baseline while
reporting `degraded=False`. Both are the same class of bug — a number describing something the
service was not doing. Details and the honest reads: [EVALUATION §25](EVALUATION.md).

## Follow-ups, prompt A/B and the trade-offs that stayed trade-offs (2026-12-23)

| check | command | result |
|---|---|---|
| multi-turn set, before the fix | `python -m eval.multiturn_eval` | turn accuracy 0.667, **context retention 0.375**, 0 false answers → `multiturn_20261223T1121.json` |
| multi-turn set, history-aware retrieval | same | turn accuracy **0.762**, retention **0.500**, 0 false answers → `multiturn_20261223T1122.json` |
| prompt A/B on dev | `PROMPT_VERSION=answer_v2 … --split dev --judge` | answered 0.644 → **0.689**, citation precision 0.796 → **0.808**, faithfulness 0.899 → 0.892 → `chat_dev_20261223T1116.json` |
| prompt A/B on held-out | same with `--split test` | faithfulness 0.904 → **0.924**, citation precision 0.886 → **1.000**, unsupported claims 10 → **5** → `chat_test_20261223T1119.json` |
| rerank trade-off kept out of the default | `.env.example` | `FEATURE_RERANK=false` retained: +2.2 pts gate recall is real, the +490-650 ms p95 against PRD §10.2's 300 ms budget is also real |
| full suite | `pytest -q` | **501 passed, 0 failed** |

## Closing pass, 2026-12-22/23 — the four measurements §14 was waiting for

Four gaps from the "not measured yet" table were closed with measurements rather than arguments,
and the changes are pushed in four commits. Every number below has an artifact under
`eval/reports/`; nothing here is a projection.

| gap (§14) | measurement | commit |
|---|---|---|
| Dev set too small to arbitrate a gate change (§17) | **§20**: 284 machine-written questions over 53 documents; the corroboration rule gains on all four measurements, priced at +200 ms p95 | `7499bcd` |
| Cost per query `unpriced` | **§21**: `gemini-3.1-flash-lite` at Google's list rate → **$0.00053** per answered question, pinned by a test | `5da32fd` |
| High-risk phrasing, paraphrased | **§22**: **1/16 → 16/16** escalation recall, **1/5 → 5/5** documentation controls, measured by the same harness against the previous ruleset | `5da32fd` |
| Multi-intent tool messages | **§23**: fallback router **0.400 → 1.000**, argument IDs 0.800 → 1.000, invented identifiers **1 → 0** | `6025da2` |
| Nothing gates the new numbers | floors **11 → 17**, nightly runs both deterministic evals | `d541e9d` |

Verification of that pass on the tree it was committed to:

| gate | result |
|---|---|
| `pytest` | **487 passed, 2 skipped** |
| `ruff check` / `ruff format --check` / `mypy app` | clean / 225 files formatted / no issues in 44 source files |
| `scripts/audit_requirements.py --check` | 160 requirements, 121/121 P0, **100.0% weighted** |
| `scripts/check_eval_floors.py` | **all 17 gated metrics at or above floor** |
| `ci` run **51264692367** (`d541e9d`) | **success** |
| `eval-nightly` run **51264692301** (`d541e9d`) | **success** — includes the new safety-policy and two-intent steps |

Held-out numbers were not touched by any of this: the dev split fitted nothing new, §20 measured a
rival rule and left it off, and §22/§23 changed rule *coverage* and call *ordering* rather than a
threshold. The two measurements that remain open are blocked on things this environment does not
have, and both are recorded with the exact command that unblocks them:
`python -m eval.tool_eval --dataset tools_v2_multiintent.jsonl --split dev --model` with
`provider_errors: 0` (two attempts lost 7/10 and 10/10 cases to the free tier's daily quota — a
single probe during this pass returned **HTTP 429 quota exhausted**), and a second judge model
(four candidates: 404, 404, hang, 429).

## End-to-end on the pushed tree (`1bbc05e`, mock generator)

Local smoke after the closing pass, against the real index and the real routes — the point is that
nothing in §20–§23 broke the service shape, and that the §22 fix is visible *through the API*, not
only in a unit test:

| check | result |
|---|---|
| `/`, `/chat`, `/explorer` | **200** (15.6 KB, 23.0 KB, 10.3 KB), three pages from one process |
| `/healthz`, `/readyz`, `/metrics` | 200 / 200 / 200 |
| `POST /v1/chat` "How do I add CORS middleware?" | answered, **2 citations**, post-check `passed`, `cost_priced: true` (the §21 price entry is live, not just in a test) |
| `POST /v1/chat` "What is the capital of France?" | `abstained: true`, `LOW_SCORE`, top1 −11.22, coverage 0.0 |
| `POST /v1/chat` "The money left my account twice…" | escalates to a human — the phrasing the rules missed before §22 now routes correctly end to end |
| `POST /v1/chat` "Check TKT-1004 first and, if it is still open, escalate it…" | offers the status check rather than acting (§23 ordering) |
| `POST /v1/chat/stream` | first SSE event is `meta`, as the UI expects |
| no `X-API-Key` | **401** `UNAUTHENTICATED` |

## Full A→Z API audit, 2026-12-22 — what "nothing wrong" actually checked

The functional audit counts §8 requirement ids; it does not compare the PRD's **endpoint table**
with the running service, and it does not drive a real process. Both are done now, and both found
real problems.

**Diffing PRD §17.1 against `openapi.json` found three missing routes and one open route:**

| finding | severity | fix |
|---|---|---|
| `GET /v1/retrieval/debug` had **no auth dependency** — anyone could read chunk text, and it warmed the cross-encoder for free | real exposure, PRD says `admin` | admin scope, tested in both directions |
| `GET /v1/sessions/{session_id}/messages` was missing | PRD endpoint absent | implemented, owner-scoped (403 for another account), reports `durable: false` |
| `POST /v1/tickets/{ticket_id}/escalate` was missing | PRD endpoint absent | implemented on the same handler the chat tool uses, so the two surfaces cannot disagree about ownership |
| `POST /v1/admin/reindex` was missing | PRD endpoint absent | implemented synchronously with counters; a missing corpus is a **503 with the fetch command**, not a 500 traceback |
| `POST /v1/tools/create_ticket`, `POST /v1/admin/eval/runs`, `GET /v1/admin/eval/runs/{run_id}` | deliberate deviations | recorded with reasons in [`docs/API-CONTRACT.md`](API-CONTRACT.md): direct ticket creation would be a way *around* the confirmation gate; HTTP-triggered evals would need a job queue to be honest |

The contract page is now **tested against the app** (`tests/test_prd_endpoints.py`): adding a route
without documenting it fails, documenting one that does not exist fails, and the three deviations
must be exactly the three listed.

**End-to-end over HTTP (`scripts/e2e_verify.py`, 36 checks, mock generator, real index):**

| group | what passed |
|---|---|
| surfaces | `/`, `/chat`, `/explorer`, `/healthz`, `/readyz`, `/metrics`, `/v1` all 200 |
| auth | no key → 401; chat key on admin routes → 403; admin key on chat → 403; **rate limit → 429 with `Retry-After`** (verified separately with a 5/min server: 5×200 then 429) |
| answers | answerable → 2 citations, post-check passes, session id; unanswerable → `LOW_SCORE`; paraphrased high-risk → `SAFETY`; validation → **400 `VALIDATION_ERROR`**; unknown route → 404 |
| tools | create asks for confirmation (`pending_confirmation` + token) → confirmed creates `TKT-0006` → readable by id → present in the list → escalation over HTTP → chat status request served |
| streaming | `meta` → `citations` → 24 `delta` events → `done` |
| ops | document list, ops summary, ops audit (17 entries, `args_stored: sha256 hash only`), retrieval debug admin-only, feedback attached to `request_id`, handoff summary carries question + evidence |

Result: **36/36** checks passed against a live uvicorn process on this tree. The job is in CI as
`api-contract`, so the numbers cannot rot: `ci` builds the corpus, boots the API with the mock
generator and runs the same script.

Smaller things the sweep fixed or confirmed: `DATA_DIR` must be `data/raw` (the corpus root is
`data/raw/fastapi-docs-en`) — the test fixture had it wrong, which is exactly how a README example
goes bad; `/v1/tickets` returns a bare list while `/v1/tickets/{id}` returns an object; `/v1/summary`
takes `{session_id}`, not `{ticket_id}`.
