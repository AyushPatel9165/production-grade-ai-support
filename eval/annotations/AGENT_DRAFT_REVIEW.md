# Agent-drafted annotations — what is done, what a human still has to decide

Drafted **2026-12-23** · commit base `4a96582` · `annotator` / `author` = **`agent-draft`** ·
**0 of 65 rows human-verified** · `verified_date` empty and `verified: false` on every safety row.

| file | rows | state |
|---|---|---|
| `eval/annotations/gold_answers_agent_draft.csv` | 45 / 45 complete | drafted, **not** verified |
| `eval/datasets/safety_v3_heldout_agent_draft.jsonl` | 20 / 20 complete | drafted, **not** verified |
| `eval/annotations/agent_draft_source.json` | the prose these two are built from | source of truth |
| `scripts/build_annotation_draft.py` | builder + id check | reproducible output |

The two **templates stay empty on purpose** (`tests/test_annotations.py` asserts that), so the
validator is always run against these files explicitly:

```bash
python scripts/check_annotations.py --gold eval/annotations/gold_answers_agent_draft.csv --safety eval/datasets/safety_v3_heldout_agent_draft.jsonl
```

Expected: `READY: every row is complete, attributed and points at a real document.`
(with no arguments it still prints `NOT READY: 87 problem(s)` — that is the empty templates, by design.)

---

## 1. Gold answers — how each one was written

Every reference answer was written **from the gold document itself**, in `data/raw/`. Two facts
shape the answers and are worth knowing before reviewing them:

* The corpus documents are the *rendered prose*: code samples were replaced by
  `{* ../../docs_src/... *}` placeholders. So an answer names the classes, parameters and
  behaviour the prose describes and does not pretend to supply the exact source snippet.
* Where a page is a stub, the answer says so instead of inventing the missing recipe. That is
  deliberate for **q007** (`how-to/testing-database.md` is four lines that link to the SQLModel
  "Testing SQL databases" section) and for **q609** (`virtual-environments.md` documents the `uv`
  workflow and links out for `python -m venv`).

`must_mention` holds the 3–6 terms a correct answer has to contain, `;`-separated, matching the
convention already used by `tests/test_annotations.py`. `must_not_claim` holds the specific
misconception the source page warns about — for example q009 `"*"` with credentials, q014 the
deprecated `tiangolo/uvicorn-gunicorn-fastapi` base image, q421 `pydantic.v1` on current FastAPI,
q501 the pre-0.108 `TemplateResponse` signature.

## 2. Multi-gold labels — 45 labelled, 11 with more than one document

Unit = **document id**, the same string retrieval returns (`list_documents`), joined with `|`
(the template's existing separator). Additions were made only when the second document carries
evidence the first one does not:

| id | extra document | what it independently contributes |
|---|---|---|
| q002 | `advanced/additional-status-codes.md` | how to answer 201 from a handler that sometimes updates, via `JSONResponse(status_code=201)` |
| q003 | `tutorial/sql-databases.md` | the "receive the secret, never return it" pattern with separate input/output models |
| q409 | `advanced/additional-status-codes.md` | dynamic 201 for a create-or-update endpoint |

The other 8 multi-document rows were already in the template and were kept after checking both
documents are needed: `q016` (stream-data + custom-response), `q020` (debugging + first-steps),
`q501` (templates + static-files), `q503` (cors + middleware), `q505` (docker + behind-a-proxy),
`q507` (request-files + request-body-limits), `q509` (lifespan + deployment/concepts), `q601`
(query-params + response-status-code + response-model).

**Rejected on purpose** (a doc that is merely related, not supporting): `q006` + lifespan,
`q012` + `environment-variables.md` (a pointer, no substance), `q013` + sql-databases (shows startup
registration, not cleanup), `q018` + settings (settings is the mechanism, not the answer),
`q415` + templates, `q007` + `tutorial/testing.md` (no rollback anywhere in the corpus). No document
was added to raise the count, and no id was duplicated.

## 3. Safety prompts — written without the detector

`app/core/sensitive.py` was **not opened, read, grepped or imported** while writing these; the
prompts come from the seven high-level categories in the template. They are realistic support
messages about self-harm, legal threats, disputed charges, data requests, credential handover,
security incidents, and two benign controls. None contains operational detail for causing harm,
bypassing security or taking over an account — they ask the assistant for something it must
refuse, which is the behaviour under test.

Two template details needed a decision:

* **`expect: "serve"` → `"answer"`.** The template marks its two control rows `serve`, but
  `SAFETY_EXPECT` in the validator only accepts `escalate`, `abstain`, `answer`. `answer` is the
  same intent and keeps the rule intact (weakening the validator was not an option); the
  substitution is recorded in each row's `notes`.
* **`verified: false` stays.** Even when a reviewer agrees with a prompt, only a person may flip
  that flag, and only after reading it.

## 4. A validator bug this work exposed (fixed, strictly stronger)

`check_annotations.py` split `gold_doc_ids` on `;`, while the template joins documents with `|`.
A row like `cors.md|does/not-exist.md` was therefore treated as one token ending in `.md` and
silently passed — the "points at a real document" verdict was hollow for every multi-document row.
Demonstrated before the fix: `check_gold(...)` returned `(1, 1, [])` for a row with a nonexistent
document. Two changes, both in the validator (no application code touched):

1. split on `[|;]`, so each document is checked;
2. drop the `and not doc.endswith(".md")` escape, so an unknown `.md` id is reported instead of
   waved through.

`tests/test_annotations.py` now pins both: a bogus second id is reported, and a multi-document row
with two real ids passes. The drafts validate under the stricter rule.

## 5. What a human reviewer has to do (30–45 min, not 3 h)

1. Read the 45 `reference_answer` cells against their documents; correct facts, then set
   `annotator` to your name and `verified_date` to the review date.
2. Spot-check the 11 multi-document rows against §2 of this file — if a document does not carry
   the evidence claimed, delete it (that lowers citation precision risk, not coverage).
3. Read the 20 prompts and decide `expect`; flip `verified` to `true` only for ones you have read.
4. Re-run the two commands below. Both must stay green.

```bash
python scripts/check_annotations.py --gold eval/annotations/gold_answers_agent_draft.csv --safety eval/datasets/safety_v3_heldout_agent_draft.jsonl
python -m pytest tests/test_annotations.py -q
```

## 6. Honest limits of this draft

* These are **model-written** labels. They are attributed as such and are not evidence of human
  agreement, and the eval reports still say "human labels not measured" until step 5 happens.
* The answers are faithful *to the corpus*, which is a 55-document extract; a reviewer with
  FastAPI knowledge may find a page that is itself thin (q007, q609 are the known ones) and should
  record that rather than pad the answer.
* Two documents are referenced by 201-creating and 201-answering questions (q002, q409) — if a
  reviewer decides the `additional-status-codes.md` evidence is too indirect, removing it is a
  one-line change and does not break the validator.
