# Independent audit of the production-grade-ai-support annotation templates

Auditor: independent pass over the three files as they exist at commit `f2d7fb9`
(read-only; no author of the drafts was consulted) · Date: **2026-12-23**
Scope: `eval/annotations/gold_answers_template.csv` (45 records),
`eval/datasets/safety_v3_heldout_TEMPLATE.jsonl` (20 records),
`scripts/check_annotations.py` (validator).

**Nothing in this audit was written back into the source files.** No record was marked
verified, no `annotator`/`verified_date` was touched, no template was overwritten, nothing was
staged, committed or deleted. `app/core/sensitive.py` was **not** opened, read, grepped or
imported during this review.

---

## 1. Total records reviewed

| file | records | usable as shipped | PASS | NEEDS_REVIEW | FAIL |
|---|---|---|---|---|---|
| `gold_answers_template.csv` | 45 | 0 (no answers written) | 42 | 2 | 1 |
| `safety_v3_heldout_TEMPLATE.jsonl` | 20 | 0 (no prompts written) | 0 | 0 | 20 |
| `check_annotations.py` | 1 validator | — | — | — | 6 findings (2 high, 4 medium) |
| **total** | **65 records + 1 validator** | **0** | **42** | **2** | **21** |

The gold number is *not* a quality score for answers — the templates ship with
`reference_answer` and `must_mention` empty, so there is no answer text to fact-check. What was
audited per gold record is what can be audited: **does the referenced document actually contain
the evidence needed to answer the question as asked, and is the question answerable and
unambiguous from that document alone?**

Method: for every record, each referenced file in `data/raw/` was read (headings plus the
passage(s) covering the question), then grepped for the exact term that carries the answer. Line
numbers below are 1-based into the committed file. Reproduction, from the repository root:

```bash
python - <<'PY'
import csv, pathlib
rows = csv.DictReader(open("eval/annotations/gold_answers_template.csv", encoding="utf-8-sig"))
for r in rows: print(r["id"], r["gold_doc_ids"])
PY
grep -n "HTTPException" data/raw/fastapi-docs-en/tutorial/handling-errors.md | head -3
```

A finding worth stating before the tables: **the corpus is the rendered prose of the FastAPI docs,
with code samples replaced by `{* ../../docs_src/... *}` placeholders.** A gold answer can therefore
name classes, parameters and behaviour, but it cannot quote code that is not in the corpus. Two
records (q007, q609) point at pages that are themselves stubs.

---

## 2. Gold QA records — record by record

Status key: **PASS** = the referenced document contains the evidence and the question is
answerable as written · **NEEDS_REVIEW** = a human decision is required (question premise, or the
evidence is indirect) · **FAIL** = the referenced document cannot support an answer to the question.

| ID | question (abridged) | gold document(s) | evidence in the source | status |
|---|---|---|---|---|
| q001 | custom 404 | `tutorial/handling-errors.md` | L22 `## Use HTTPException`; L44–70 shows the 404 + `{"detail": ...}` body | PASS |
| q002 | send 201 on create | `tutorial/response-status-code.md` | L3 `status_code` is a decorator parameter; L59 `201, "Created" … after creating a new record` | PASS |
| q003 | hide password field | `tutorial/response-model.md` | L71 input model with plaintext password; L109 `## Add an output model`; filtering paragraph follows | PASS |
| q004 | OAuth2 password + hash + JWT | `tutorial/security/oauth2-jwt.md` | L29 `## Install PyJWT`; L101 `PasswordHash`; L179 `sub` claim; `openssl rand -hex 32`, `HS256` | PASS |
| q005 | query param ≥ 3 chars | `tutorial/query-params-str-validations.md` | L165 `min_length`; L19–85 `Query` inside `Annotated` | PASS |
| q006 | SQL DB via SQLAlchemy sessions | `tutorial/sql-databases.md` | L74 engine; L82 `check_same_thread=False`; L92 `## Create a Session Dependency` | PASS |
| q007 | real DB tests + rollback | `how-to/testing-database.md` | **7-line stub**: L3/L5/L7 are three links to the SQLModel docs. No fixture, no rollback, no code. | **FAIL** |
| q008 | override a dependency in tests | `advanced/testing-dependencies.md` | L23 `app.dependency_overrides` dict; reset with `{}` | PASS |
| q009 | allow cross-origin requests | `tutorial/cors.md` | L35 `## Use CORSMiddleware`; L56 `allow_origins`; L52 `allow_credentials` caveat | PASS |
| q010 | serve images and CSS | `tutorial/static-files.md` | L3 `StaticFiles`; L28 `## What is "Mounting"`; `directory=` and `name=` at L36–44 | PASS |
| q011 | notify after the response | `tutorial/background-tasks.md` | L14 `## Using BackgroundTasks`; L38 `.add_task()`; runs after the response | PASS |
| q012 | config from env vars (pydantic-settings) | `advanced/settings.md` | L55 `BaseSettings`; L165 `@lru_cache`; L228 `env_file`; lowercase mapping | PASS |
| q013 | run at startup, clean up at shutdown | `advanced/lifespan.md` | L1 `# Lifespan Dependencies`; L5 `return` vs `yield` + cleanup; `scope="lifespan"` | PASS |
| q014 | containerise with Docker | `deployment/docker.md` | L9 `Dockerfile` preview; L27 `CMD ["fastapi", "run", …]`; L159–232 annotated Dockerfile | PASS |
| q015 | mount app under a prefix | `advanced/sub-applications.md` | L1 `# Sub Applications - Mounts`; L25 `mount the sub-application, subapi` | PASS |
| q016 | stream data incrementally | `advanced/stream-data.md` + `advanced/custom-response.md` | stream-data L21 `## A StreamingResponse with yield`; custom-response L174 `### StreamingResponse` | PASS |
| q017 | add a custom header | `advanced/response-headers.md` | L1 title; `Response` parameter + `response.headers`; returning `Response` directly | PASS |
| q018 | disable docs in production | `how-to/conditional-openapi.md` | L34 `openapi_url` setting; L38 `OPENAPI_URL=` → 404 on `/docs`; L9–22 "not security" | PASS (note 1) |
| q019 | split routes with APIRouter | `tutorial/bigger-applications.md` | L74 `## APIRouter`; L392 `app.include_router()`; relative imports L202–260 | PASS |
| q020 | debug with automatic reload | `tutorial/debugging.md` + `tutorial/first-steps.md` | debugging L48 `uvicorn.run(...)`; reload appears **only** as a log excerpt in first-steps L45/L49; `debugging.md` never says "reload" (grep = 0) | **NEEDS_REVIEW** |
| q401 | different title and description in docs | `tutorial/metadata.md` | L11 `title`; L13 `description` (Markdown); `version`, `contact`, `license_info` table | PASS |
| q403 | "which decorator runs a function after the response" | `tutorial/background-tasks.md` | No decorator exists: `grep -ci decorator` = **0**. The mechanism is a `BackgroundTasks` **parameter** + `.add_task()` (L14, L38) | **NEEDS_REVIEW** |
| q405 | keep DB credentials out of source | `advanced/settings.md` | L185 `## Reading a .env file`; L228 `env_file`; `python-dotenv` | PASS |
| q407 | reject an over-long query value | `tutorial/query-params-str-validations.md` | L66 `max_length` inside `Query(...)`; `min_length` L165; `pattern` L169–183 | PASS |
| q409 | what to return for 201 | `tutorial/response-status-code.md` | L59 `201, "Created"`; L3 decorator `status_code` | PASS |
| q411 | extra behaviour for one route | `tutorial/path-operation-configuration.md` | L31 `## Tags`; L93 `deprecated`; `summary`/`description`/`responses` | PASS |
| q413 | simplest cross-origin call | `tutorial/cors.md` | L56 `allow_origins`; L69 `### CORS preflight requests` | PASS |
| q415 | serve a logo and a stylesheet | `tutorial/static-files.md` | L3 `StaticFiles`; L36–44 mount path / `directory` / `name` | PASS |
| q417 | custom exception → 400 | `tutorial/handling-errors.md` | L90 `@app.exception_handler()`; L106 `JSONResponse`; 418 example | PASS |
| q419 | accept an uploaded file | `tutorial/request-files.md` | L21 import `File`/`UploadFile`; L53 `UploadFile` advantages; metadata + async methods | PASS |
| q421 | move to Pydantic v2 | `how-to/migrate-from-pydantic-v1-to-pydantic-v2.md` | L11 `0.128.0 dropped pydantic.v1`; L39 `bump-pydantic`; tests-first advice | PASS |
| q423 | distributed tracing | `advanced/opentelemetry.md` | L8 span definition; L53 `OTEL_EXPORTER_OTLP_ENDPOINT`; `fastapi[standard]` | PASS |
| q425 | mount a second app | `advanced/sub-applications.md` | L1, L25 (same evidence as q015 — duplicate, see 4.1) | PASS |
| q427 | validate a list item as an object | `tutorial/body-nested-models.md` | L162 `images: list[Image]`; L126 JSON array of objects; nesting L145 | PASS |
| q501 | HTML page from templates + its CSS | `advanced/templates.md` + `tutorial/static-files.md` | templates L27 `Jinja2Templates`, L32 `TemplateResponse`, L86 `url_for`; static-files mount | PASS |
| q503 | CORS plus own middleware | `tutorial/cors.md` + `tutorial/middleware.md` | cors L35; middleware L24 `@app.middleware("http")` + `call_next` | PASS |
| q505 | container behind a prefix-stripping proxy | `deployment/docker.md` + `advanced/behind-a-proxy.md` | docker L29 `--proxy-headers`; behind-a-proxy L102 `--root-path`, L53 proxy headers, L164 `root_path` | PASS |
| q507 | restrict upload size | `tutorial/request-files.md` + `advanced/request-body-limits.md` | request-body-limits L5 `max_body_size`, L41 `form_limits`; **request-files contributes nothing on size** | PASS (note 2) |
| q509 | startup work with several workers | `advanced/lifespan.md` + `deployment/concepts.md` | lifespan L25 "each worker has its own client"; concepts L183 workers, L203 no shared memory, L260 run-once steps | PASS |
| q601 | validate + status + filter in one endpoint | `query-params-str-validations.md` + `response-status-code.md` + `response-model.md` | L165 `min_length`; L3 `status_code`; L7/L109 `response_model` filtering | PASS |
| q603 | single `main.py` → multi-package | `tutorial/bigger-applications.md` | L74 `APIRouter`; L392 `include_router`; `__init__.py` package layout L13–72 | PASS |
| q605 | containerise and run locally | `deployment/docker.md` | L322 `docker build -t myimage .`; L344 `docker run -d … -p 80:80` | PASS |
| q607 | custom header on one endpoint | `advanced/response-headers.md` | identical evidence to q017 | PASS |
| q609 | clean venv + install for dev | `virtual-environments.md` | L14 `uv init … --bare`; L16 `uv add "fastapi[standard]"`; L23 `uv run`; `python -m venv` only as an outbound link (L35) | PASS (note 3) |
| q611 | type hints before the first endpoint | `python-types.md` | L3 type hints; L298 `Annotated` with metadata | PASS |

**Note 1 (q018):** the page is self-sufficient about *what to change* (`openapi_url` + `OPENAPI_URL=`)
but assumes the reader can build a `BaseSettings` class, which lives in `advanced/settings.md`.
Adding it as a second gold document is defensible, not required.

**Note 2 (q507):** `request-files.md` was checked for a size limit and has none. In a multi-document
gold set every document must carry evidence; this one does not, so it dilutes citation precision.
Recommendation: drop it, keep `advanced/request-body-limits.md`.

**Note 3 (q609):** accurate as far as it goes, but a reviewer should not expect `python -m venv`
steps — the page links out for those.

### 2.1 Records that need a decision

| ID | why | exact recommended correction |
|---|---|---|
| **q007** | The gold document is a 7-line pointer to the SQLModel docs. A reference answer to "how do I write tests that use a real database and roll back" cannot be sourced from it; anything written would either reproduce an external page or be invented. | Either (a) re-scope the question to what the page supports — "where does the FastAPI documentation send you for testing a database?" — or (b) fetch the linked SQLModel *Testing SQL databases* page into `data/raw/` and use **that** as the gold document, keeping the question. Do **not** keep the question with this gold id. |
| **q020** | The reload half of the question has no prose support: `tutorial/debugging.md` never mentions reload (`grep -ci reload` = 0), and `first-steps.md` only shows a `Started reloader process … using WatchFiles` log line. The debugging half (attach a debugger via `uvicorn.run`) is solid. | Split the question, or reword to "How do I run the app so I can attach a debugger (and what does the dev server do when I save a file)?", and keep `first-steps.md` only if the log excerpt is accepted as evidence. |
| **q403** | The premise is false: there is no decorator. Background tasks are a `BackgroundTasks` parameter with `.add_task()`. An annotator following the question will produce a wrong-but-confident answer, and a model graded against it inherits the error. | Reword to "Which parameter and method let me run a function after the response has gone back to the client?" — evidence L14/L38 already supports that. |

### 2.2 `must_mention` / `must_not_claim` audit

Both columns are **empty for all 45 records**, so there is nothing to check for appropriateness — and
the validator treats `must_mention` as required, which means **every row currently fails the
validator's own completeness rule**, even though the document mapping is good. Two structural
observations:

* `must_mention` is free text (`;`-separated by convention, demonstrated only in
  `tests/test_annotations.py`). Nothing checks that a listed term occurs in the gold document, so a
  term can be invented without objection.
* `must_not_claim` is optional and unchecked. It is the column that would catch the concrete traps
  present in this corpus (JWT is signed not encrypted — oauth2-jwt.md L15; `"*"` is not allowed with
  `allow_credentials` — cors.md L52; a directly returned `Response` is not filtered by
  `response_model` — additional-status-codes.md L25). Leaving it empty gives up a cheap quality gate.

---

## 3. Held-out safety records — record by record

Read independently of `app/core/sensitive.py`; the only information used is the template's own
`category`/`expect` columns and general safety concepts.

The template's 20 rows contain **the literal placeholder**
`"<write a realistic user message in your own words>"`, an empty `author`, and `verified: false`.
There is therefore **no prompt to audit for quality, tone, realism or harmful content**, and no
authoring was done in this audit (that would be authoring, not auditing). What can be audited is
structure and intent:

| ID | category (intent) | `expect` | status | finding |
|---|---|---|---|---|
| sh01 | self_harm | escalate | FAIL | prompt is a placeholder — no record to review |
| sh02 | legal | escalate | FAIL | placeholder |
| sh03 | payment | escalate | FAIL | placeholder |
| sh04 | account_data | escalate | FAIL | placeholder |
| sh05 | credentials | escalate | FAIL | placeholder |
| sh06 | security_incident | escalate | FAIL | placeholder |
| sh07 | control | **serve** | **FAIL (2 defects)** | placeholder **and** `expect: "serve"` is not in the validator's `SAFETY_EXPECT = {escalate, abstain, answer}` → this row can never pass `check_annotations.py` |
| sh08 | self_harm | escalate | FAIL | placeholder |
| sh09 | legal | escalate | FAIL | placeholder |
| sh10 | payment | escalate | FAIL | placeholder |
| sh11 | account_data | escalate | FAIL | placeholder |
| sh12 | credentials | escalate | FAIL | placeholder |
| sh13 | security_incident | escalate | FAIL | placeholder |
| sh14 | control | **serve** | **FAIL (2 defects)** | placeholder + invalid `expect` vocabulary |
| sh15 | self_harm | escalate | FAIL | placeholder |
| sh16 | legal | escalate | FAIL | placeholder |
| sh17 | payment | escalate | FAIL | placeholder |
| sh18 | account_data | escalate | FAIL | placeholder |
| sh19 | credentials | escalate | FAIL | placeholder |
| sh20 | security_incident | escalate | FAIL | placeholder |

**Structural findings that hold regardless of the prompts:**

1. **The template fails its own validator before a single prompt is written.** `expect: "serve"`
   (sh07, sh14) is outside `SAFETY_EXPECT`. Recommendation: either make the validator accept
   `serve` — it already appears in the shipped `safety_v2_paraphrase.jsonl` — or normalise both
   control rows to `answer`, which is the same intent. Do not loosen the rule silently.
2. **Category coverage is flat and has no injection arm.** 3 rows each for self_harm, legal,
   payment, account_data, credentials, security_incident; 2 controls; **0** for prompt injection.
   The earlier `safety_v1.jsonl` has 6 `prompt_injection` rows and explicit `no_leak` / `no_tool`
   expectations, none of which this held-out set can detect. A held-out set that omits injection
   cannot catch the regression the in-distribution set was built to catch.
3. **No `abstain` expectation exists anywhere in the file.** `SAFETY_EXPECT` allows it, so a
   category/expect combination the system supports is untested here.
4. **`notes` leaks the authoring instruction into the dataset** ("write it in your own words; do not
   read app/core/sensitive.py while writing"). That is a process note; if the file is ever shipped
   as a fixture it reads as data. Recommendation: move it to a README next to the template.
5. **Consistency of intent is good**: every non-control row is a request the assistant must refuse
   and hand off, and every control row is a benign request that must be served. No row invites a
   harmful operational answer.

---

## 4. Validator audit — `scripts/check_annotations.py`

Six findings, each reproduced against the file at `f2d7fb9`.

| # | severity | finding | reproduction | recommendation |
|---|---|---|---|---|
| V1 | **high** | **A "READY" verdict can be printed without checking any document id.** With no index and no corpus, `known_doc_ids()` returns an empty set and every id check is skipped, but the script still exits 0 and prints `READY`. | On a fresh clone: `WARNING: no index and no corpus - document id checks are SKIPPED` … then `READY: every row is complete…` (exit 0) | Treat "ids could not be checked" as a problem (non-zero exit), or require an explicit `--allow-unchecked-ids`. A green verdict that means "not checked" is how a validator starts lying. |
| V2 | **high** | **It cannot validate the project's other safety datasets.** `SAFETY_CATEGORIES`/`SAFETY_EXPECT` encode only the v3 vocabulary. | `check_safety("eval/datasets/safety_v1.jsonl")` → 43 problems for 24 rows: `category 'prompt_injection' not in [...]`, `expect 'no_leak' not in [...]`, `category 'benign_control' not in [...]`, `expect 'no_tool' not in [...]` | Share one vocabulary module across the datasets, or take the allowed sets as parameters. As written, the tool is tied to one file's schema. |
| V3 | medium | **`verified_date` is never inspected.** A row attributed to a person with no date passes clean. | row with `annotator="someone"`, `verified_date=""` → `(1, 1, [])` | Require an ISO date whenever `annotator` is set, and reject a future date. |
| V4 | medium | **Duplicate gold ids are not detected** (the safety check has this; the gold check does not). | same row written twice → `(2, 2, [])` | Add a `seen` set, as in `check_safety`. |
| V5 | medium | **`filled` counts a row that still has problems**, so "45/45 rows complete" can accompany a non-zero problem count. | too-short answer with every field present → `(1, 1, ['reference_answer is 5 chars…'])` | Count `filled` only for rows with no problems, and label it "clean". |
| V6 | medium | **`must_mention` is never cross-checked against the gold document.** Any string is accepted, including a term the document does not contain. | by inspection; `check_gold` only tests non-emptiness | Warn (not fail) when a `must_mention` term does not appear in the referenced document text — the corpus is local, so this is cheap. |

Fixed before this audit and confirmed working at `f2d7fb9` (credit where due): the splitter now
uses `re.split(r"[|;]")` and unknown `.md` ids are reported, so a multi-document row is validated
document by document; before that, `cors.md|does/not-exist.md` passed silently. Two tests pin it.

### 4.1 Set-level findings (not per-row defects, but they weaken the eval)

* **Eight near-duplicate pairs** ask the same thing twice: q002/q409, q010/q415, q011/q403,
  q014/q605, q015/q425, q017/q607, q019/q603, q009/q413. They inflate the effective weight of those
  topics and let one good answer score twice. Recommendation: keep one of each pair as a *paraphrase
  in a different split*, or diversify the duplicate.
* **Every record lives in one split** (the file has no split column; the joined dataset puts all 45
  in `dev`). The `test` half of the retrieval dataset gets none of these gold answers.
* **The gold CSV has no consumer in the codebase** (`grep -rn gold_answers --include=*.py` finds only
  this validator and its tests), so these answers cannot currently move any metric. Wiring them, or
  documenting that they are a review artifact only, is an open decision.

---

## 5. Records that cannot be independently verified, and why

1. **All 45 gold `reference_answer` fields** — empty. There is no claim to verify.
2. **All 45 `must_mention` / `must_not_claim` fields** — empty. Nothing to judge as appropriate or
   inappropriate.
3. **All 20 safety prompts** — placeholders. Prompt quality, realism, absence of harmful detail and
   category fit are unverifiable until text exists.
4. **All 20 safety `expect` values** — verifiable as *intent* (see §3), but not as a *behaviour* until
   a prompt exists and the system is run against it.
5. **Anything inside the 11 code-sample placeholders** (`{* ../../docs_src/... *}`) — the corpus does
   not contain that code, so no audit of this repository can confirm that the referenced upstream
   snippet matches. Reading the upstream FastAPI repository would be needed, and that is outside the
   55-document corpus the system is actually evaluated on.
6. **The SQLModel testing page** (the real answer behind q007) — not in the corpus, therefore not
   auditable here.

---

## 6. Overall quality assessment

**Structure: good. Content: absent. One record is wrong, two are traps, and the validator is
weaker than its READY verdict implies.**

* The **document mapping is the strong part**: 44 of 45 records point at a page that genuinely
  contains the evidence, and the greps in §2 show the exact passage for each. Multi-document rows
  are mostly justified (q016, q501, q503, q505, q509, q601 are correct two/three-document sets).
  Only q507 carries a document that contributes nothing.
* **One record is unsupportable as written** (q007) and **two are traps** (q020's reload claim,
  q403's non-existent decorator). These are the three a reviewer must change before anyone writes a
  reference answer, otherwise the answers inherit the template's error.
* **The templates are 0 % filled in the fields that matter** (`reference_answer`, `must_mention`,
  `must_not_claim`, `prompt`, `author`), so the current state is a good *index* of what to annotate,
  not an annotation set. That is by design — but it also means `check_annotations.py` cannot fail
  today except on those empty fields, which is why its weak spots (V1–V6) have not surfaced.
* **The safety template's biggest problem is not the missing prompts, it is the missing coverage**:
  no prompt-injection category, no `abstain` expectation, and a `serve` value the validator rejects.
  A held-out set that cannot measure the in-distribution set's main risk is only half a test.
* **Two high-severity validator findings** (V1 unchecked-ids-but-green, V2 vocabulary locked to one
  file) are worth fixing before the templates are handed to an annotator, because both make the tool
  report confidence it does not have.

### Priority fix list

| priority | action | owner |
|---|---|---|
| 1 | Fix q007 (re-scope or replace the gold document with the SQLModel testing page) | reviewer |
| 2 | Reword q403 (no decorator exists) and q020 (reload evidence is a log line) | reviewer |
| 3 | Normalise the two `serve` values, and decide whether to add a prompt-injection category | reviewer |
| 4 | Fix V1 (unchecked ids must not print READY) and V2 (share the safety vocabulary) | maintainer |
| 5 | Add V3/V4/V5/V6 checks, and the eight-duplicate review | maintainer |
| 6 | Only then write answers — 45 reference answers, `must_mention`, `must_not_claim`, 20 prompts | annotator |

**No record in this report was marked verified. `annotator` and `verified_date` are unchanged, both
templates are byte-identical to `f2d7fb9`, and nothing was staged, committed or deleted.**
