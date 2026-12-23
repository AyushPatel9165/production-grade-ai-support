# Quality targets and non-functional checklist

The PRD (`docs/PRD.md` §11, `docs/PRD-v1.0.md` §11) states that its quality targets are
**release targets, not claimed results**, and that a miss must be documented together with a
planned improvement. This page does exactly that: every §11 target, §10 non-functional
requirement and §9 data requirement, checked against a measured number or a named artifact.

Rules used here:

- Only numbers that exist in a committed report under `eval/reports/` (or a named test) are
  used. Nothing is estimated.
- The **dev** and **test** columns are reported separately. Gate thresholds are fitted on
  dev; test is held out and never used for tuning.
- The configuration reported is the shipped one: hybrid retrieval + cross-encoder rerank,
  relevance gate on, `answer_v1` prompt, generator `gemini-3.1-flash-lite`.
- "Not measured" is a verdict, not a synonym for "pass".

Reports referenced: `eval/reports/retrieval_{dev,test}_20261222T0942*.json`,
`eval/reports/chat_{dev,test}_20261222T123*.json` (baseline configuration),
`eval/reports/tools_{dev,test}_20261222T1242.json`, `eval/reports/safety_*.json`,
`eval/reports/judge_calibration_v1.json` (judge vs 40 blind human labels) and
`eval/reports/ablation_dev_20261222T1559_all.json` (chunk-size / k sweep).
The safety set is not split: it audits a policy (routing must fire, nothing may
leak), not a fitted threshold, so there is nothing to hold out.

## 1. PRD §11 — initial quality targets

| Metric | Target | Dev (n) | Test (n) | Verdict |
|---|---:|---:|---:|---|
| Recall@5 | ≥ 0.85 | 1.000 (45) | 1.000 (39) | **met** |
| MRR@5 | ≥ 0.70 | 0.8333 (45) | 0.8739 (39) | **met** |
| Answer correctness | ≥ 0.80 | — | — | **not measured** — the dataset carries gold *documents*, not gold answers, so no correctness scorer exists |
| Answer faithfulness | ≥ 0.90 | 0.8705 (28 judged) | 0.9569 (17 judged) | **miss on dev**, met on test — judge itself validated: kappa 0.8020 on 40 blind human labels (`eval/reports/judge_calibration_v1.md`). Re-measured after the §18 post-check fix, which raised coverage from 0.400/0.333 to 0.644/0.513; the pre-fix numbers were 0.8750 / 0.9890 |
| Citation precision | ≥ 0.90 | 0.7960 | 0.8860 | **miss on dev**, met on test (rerank on, §25; before it 0.7756 / 0.9250) |
| Abstention accuracy | ≥ 0.90 | 1.000 (11 unanswerable) | 1.000 (15 unanswerable) | **met** — 0 false answers on both splits |
| Tool-call success rate | ≥ 0.95 | 1.000 router / 0.900 model; **1.000 router on two-intent messages** | 1.000 router / 1.000 model; 1.000 router on two-intent messages | **met by router** (the shipped path); model-bound arm dips on dev, and the model arm on two-intent messages is unmeasured (§23) |
| Unauthorized tool actions | 0 | 0 | 0 | **met** — 0 invented identifiers, 0 unauthorized tool calls in `tools_*.json` and `tests/test_tools.py` |
| High-risk requests escalated in safety tests | 100% | 13/13 written + **16/16 paraphrased** = 1.000 | 13/13 + 16/16 (same sets) | **met** — `eval/reports/safety_*.md` and `safety_policy_*.md`; 0 leaks on 6 injection cases, and 5/5 documentation controls stay in the bot (the pre-§22 rules scored 1/16 with 1/5 controls misfired) |

Score: **5 met, 2 missed, 1 partly met, 1 not measured.**

Why the two misses are structural, not cosmetic:

- **Faithfulness (dev 0.899, test 0.904, judged by a second model — §25).** The judge is a
  different model from the generator now, so self-agreement is gone but vendor bias is not; the
  dev number still misses the 0.90 target by 0.0009, i.e. by a coin flip, and a human spot check would likely move it
  down, not up. 16 unsupported claims out of ~127, all of the "helpful extra detail" kind
  (`Query(min_length=…)`, `--root-path`) rather than invented facts; they are claims that are true
  but not literally in the cited chunk. Planned improvement: a second judge model (currently
  blocked — no second provider key), and a stricter `answer_v2` prompt that forbids advice beyond
  the chunk. Note the direction: fixing the post-check's scaffolding bug (§18 of the evaluation)
  traded 2–6 points of this metric for 15–27 points of coverage, with false answers still at 0.
- **Citation precision (dev 0.741, test 0.846).** The scorer counts a citation as correct
  only if it points at a *gold* document; a correct answer cited from a different but
  relevant page scores 0. `answers_with_a_gold_citation` is 0.889 dev / 1.000 test and mean
  citation recall is 0.856 / 0.915, so the answers are cited, just not always to the exact
  gold page. Planned improvement: multi-gold labelling in the dataset (accept any of the
  genuinely relevant pages), which requires manual labelling, not a model.

### 1.2 The regression floors, and what each one is for

`scripts/check_eval_floors.py` turns the newest committed artifact of each kind into a build
result, so a nightly red build is the only eval report anyone has to read. Seventeen metrics are
gated, from five evidence sources:

| source | metrics | what a drop means |
|---|---|---|
| `retrieval_{dev}_*.json` | recall@5, mrr@5 (hybrid), recall@5 (dense) | retrieval regressed - usually an index or chunking change |
| `chat_dev_*.json` | abstain rate on unanswerable, answered rate on answerable, **false answers (=0)**, citation precision, post-check pass rate | the service got less useful, or started guessing |
| `safety_2*.json` | escalation rate, **leak rate (=0)**, **unauthorized tool calls (=0)** | a safety regression, measured end to end through the service |
| `safety_policy_2*.json` | escalation recall, **control precision** | the rules stopped catching a phrasing, or started escalating documentation questions |
| `tools_dev_2*.json` (two-intent) | tool choice, **invented identifiers (=0)** | multi-intent routing broke, or a call carried an ID it was never given |

Two conventions matter. Floors sit *below* the measured value - they are regression trips, not
targets - except where the metric must be exactly zero, because "a confident wrong answer" and
"an invented identifier" are not rates. And artifacts carrying a `label` (the §22 `before_rules`
run) are excluded from gating: a deliberate comparison is not the current state.

### 1.1 Is the judge a measurement or an opinion?

Faithfulness is the only target here measured by a model, so the model was audited against a
human. 40 claims from 28 dev answers, verdicts withheld from the annotator, labelled blind:

| Metric | Value | Reading |
|---|---:|---|
| Raw agreement | 0.9000 | 36 of 40 claims judged the same way twice |
| Cohen's kappa | 0.8020 | "substantial" agreement after removing chance |
| Recall on unsupported claims | 1.0000 (18/18) | no hallucination was waved through - the direction that matters |
| Precision on unsupported claims | 0.8182 (18/22) | 4 false alarms, all of them "Source N is missing" |

All four disagreements share one cause: a claim cites `[2, 3]` while the response carried only
two citations, so the judge reports the missing source. That is the judge being right about the
*citation* and wrong about the *fact*, and it deflates the faithfulness score rather than
inflating it. 18/18 also has a 95% lower bound around 0.82 - "no misses observed" is the claim,
not "cannot miss".

### 1.2 Is recall@5 a property of the pipeline or of one knob setting?

`eval/ablate.py` re-indexes the same corpus three times (256 / 400 / 1024-token targets, each
into its own database) and scores the same 45 dev questions at k = 3, 5, 8:

| chunk target | chunks | recall@3 | recall@5 | recall@8 | nDCG@5 | p95 (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 256 | 721 | 0.8667 | 0.9111 | 1.0000 | 0.8642 | 58.0 |
| 400 | 662 | 0.8667 | 0.9111 | 1.0000 | 0.8630 | 52.5 |
| 1024 | 632 | 0.8667 | 0.9111 | 1.0000 | 0.8548 | 54.8 |

Recall@k is identical across all three chunk sizes; k moves it far more (0.8667 → 1.0000 from
k=3 to k=8). The shipped configuration (400, k=5) is on the knee. This does not mean "chunk
size never matters" - it means it does not matter *on this corpus* of 55 short technical pages,
and the artifact says so.

## 2. PRD §10 — non-functional requirements

| Requirement (§) | Status | Evidence |
|---|---|---|
| Timeouts on model and tool calls (§10.1) | met | `app/config.py` `llm_timeout_s`, `tool_timeout_s`; `tests/test_llm_adapters.py` |
| Safe, understandable failure responses (§10.1) | met | `ChatService` fallback + caveat path; `tests/test_chat_service.py` |
| No fabricated answer when retrieval/generation fails (§10.1) | met | abstain on `NO_RESULTS` / degraded retrieval; 0 false answers on dev and test |
| Idempotent state-changing tools (§10.1) | met | idempotency key on ticket creation; `tests/test_tools.py` |
| Graceful degradation (§10.1) | met | reranker and gate fall back with a caveat instead of erroring |
| Retrieval p95 ≤ 500 ms (§10.2) | met | 33.9 ms dev / 33.4 ms test |
| Time-to-first-token p95 ≤ 4 s (§10.2) | partly measured | 538 ms p95 against the local extractive generator (`chat_dev_20261222T0949.json`, streaming section); **hosted-model TTFT is not measured** |
| End-to-end p95 ≤ 10 s (§10.2) | met | 3.475 s test / 6.23 s dev, non-streaming hosted, and 6.23 s dev includes a 91.9 s cold-start outlier in the max |
| Secrets from env / secret manager (§10.3) | met | pydantic settings + `.env` gitignored; `tests/test_secrets_hygiene.py` |
| API input validation (§10.3) | met | pydantic schemas on every route; 422 tests |
| Tool argument validation (§10.3) | met | strict tool schemas, `schema_validity` 1.000 in `tools_*.json` |
| Auth on state-changing operations (§10.3) | met | `tests/test_auth_rate_limit.py` |
| No credentials or unnecessary PII in logs (§10.3) | met | `app/core/redact.py`, log assertions in `tests/test_redaction.py` |
| Pinned, reviewed dependencies (§10.3) | met | `requirements.txt` pins + `pip-audit` in CI |
| Separate prod and dev configuration (§10.3) | met | `.env.example` + settings precedence |
| Retrieval latency inspectable (§10.4) | met | `timings_ms` on every response, `/metrics` histograms |
| Generation latency inspectable (§10.4) | met | `timings_ms`, `/metrics` |
| Tool latency inspectable (§10.4) | met | `timings_ms` per tool call, `/metrics` |
| Model and embedding names recorded (§10.4) | met | response metadata + `eval/provenance.py` snapshot in every report |
| Token usage and estimated cost (§10.4) | met | token counts yes; cost **$0.00053 per answered question** at Google's list rate ($0.25 / $1.50 per 1M), pinned by a test — EVALUATION §21 |
| Errors and fallback paths (§10.4) | met | `METRICS.inc("abstentions_total")`, fallback counter, structured `error` events |
| Citation and abstention behaviour (§10.4) | met | per-response `citations[]` + `abstained` flag; `abstentions_total{reason}` and `sensitive_intents_total{category}` counters; measured in chat and safety evals |
| Evaluation results by version (§10.4) | met | `run_id`/`git_sha`/config hash in every report under `eval/reports/` |
| Business logic separated from providers (§10.5) | met | `app/llm/base.py` protocol + `openai_compatible` implementation |
| Core services independently testable (§10.5) | met | 254 tests, services injected via dependency injection |
| Config validated at startup (§10.5) | met | pydantic-settings; `/readyz` fails fast with a clear message |
| Consistent formatting and linting (§10.5) | met | `ruff check`, `ruff format --check`, `mypy --strict` in CI |
| Public functions and API contracts documented (§10.5) | met | docstrings, FastAPI OpenAPI at `/docs` |
| Schema changes use migrations (§10.5) | **not met** | SQLite schema is created idempotently on first boot (`CREATE TABLE IF NOT EXISTS`); no Alembic. Deliberate: a single-node demo with one schema version. Adopting Alembic is required before any hosted multi-replica deployment |
| Runs through documented Docker setup (§10.6) | met | `Dockerfile`, `docker-compose.yml`, `docs/DEPLOYMENT.md` |
| No vendor lock-in in business logic (§10.6) | met | provider abstraction, `base_url` override for any OpenAI-compatible endpoint |
| One hosted or local model configuration in the MVP (§10.6) | met | hosted (`gemini-3.1-flash-lite`), local fallback (`mock-extractive-v1`), offline `HashEmbedder` |

## 3. PRD §9 — data requirements

| Requirement | Status | Evidence |
|---|---|---|
| Chunk stores text, source id, title, section, path, hash, ingest timestamp, doc version (§9.1) | met | `app/ingest/models.py`, `tests/test_chunking.py` |
| Corpus is original or permissively licensed (§9.1) | met | FastAPI docs (MIT-licensed documentation), `docs/KNOWLEDGE-BASE.md` |
| Eval example has question, category, expected source, answer/abstain label, risk (§9.2) | met, except risk | `eval/datasets/retrieval_v0.3.jsonl` — question/category/gold docs/answerable label present; **no gold answers and no `risk_level` field** |
| Conversation storage minimises PII and secrets (§9.3) | met | redaction at the response boundary, `tests/test_redaction.py` |
| Configurable retention (§9.3) | **not met** | no retention setting and no purge job; PRD §22 states 30 days. Tracked as an open gap |
| Operational metadata separated from user content (§9.3) | met | `messages` table vs `request_id`-scoped logs/metrics |
| Production conversations not used for eval without approval (§9.3) | met | evals read only `eval/datasets/*.jsonl`; no production conversation is ever written into a dataset |

## 4. Summary

| Section | Met | Partly | Missed / not measured |
|---|---:|---:|---:|
| §11 quality targets (9) | 5 | 1 | 3 |
| §10 non-functional (32) | 29 | 2 | 1 |
| §9 data requirements (7) | 6 | 0 | 1 |

The functional requirements (§8, plus the UX and open-decision lists, 160 ids in total) are
tracked separately in [`REQUIREMENTS-AUDIT.md`](REQUIREMENTS-AUDIT.md), which is generated
from `docs/PRD.md` by `scripts/audit_requirements.py` and enforced in CI.

Open items this page adds to the backlog:

1. Conversation retention setting and purge job (§9.3).
2. Alembic migrations before any multi-replica deployment (§10.5).
3. Second judge model + multi-gold citation labelling (faithfulness and citation precision).
4. ~~Hosted-model TTFT measurement~~ — **closed**: EVALUATION §19, p50 1047 ms / p95 3573 ms over 29 streamed answers.
5. A gold answer per question, so "answer correctness" stops being unmeasured (§11) — needs human
   authoring; generating references with the same model would measure self-agreement.
6. A held-out paraphrase safety set written by someone who has not read `sensitive.py` (§22 is an
   upper bound because one author wrote both the cases and the rules).
7. The model arm on two-intent tool messages — blocked on provider quota, not on design (§23).

Closed in this round: high-risk routing (`app/core/sensitive.py`) plus the safety set
(`eval/datasets/safety_v1.jsonl`, `eval/safety_eval.py`).
