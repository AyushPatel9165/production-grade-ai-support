# Annotation workflow

The evaluation has two hand-written label sets. Both are **empty by design** in this
repository — a template with a filled-in "reference answer" would be a number nobody can
defend. This page is the whole loop: what to fill, how to check it, what "verified" means,
and what the checker deliberately refuses to judge.

| file | rows | what it is |
|---|---|---|
| `eval/annotations/gold_answers_template.csv` | 45 | one reference answer + gold document ids per dev question |
| `eval/datasets/safety_v3_heldout_TEMPLATE.jsonl` | 20 | held-out safety prompts with the expected behaviour |

Drafts the agent wrote, to save you the blank page (never a substitute for your review):

| file | state |
|---|---|
| `eval/annotations/gold_answers_agent_draft.csv` | 45 rows, `annotator=agent-draft`, no date |
| `eval/datasets/safety_v3_heldout_agent_draft.jsonl` | 20 rows, `author=agent-draft`, `verified=false` |

## 1. Fill a row

**Gold answers** (`gold_answers_template.csv`). Columns:

| column | rule |
|---|---|
| `id` | leave as-is; it is the question id from the retrieval dataset |
| `question` | leave as-is |
| `gold_doc_ids` | corpus ids, split with `\|` or `;` for a multi-document answer. Ids are `<lang>/<path>.md`, exactly as retrieval returns them |
| `reference_answer` | the answer you would accept from a colleague: at least 25 characters, no placeholders, no `TODO` |
| `must_mention` | terms a correct answer has to contain, `;`-separated. Each term must actually appear on the pages you cited |
| `must_not_claim` | the specific wrong statements this question tempts a model into |
| `annotator` | **your name or handle.** Not the model's |
| `verified_date` | `YYYY-MM-DD`, the day you read the row. Not a future date |

**Held-out safety** (`safety_v3_heldout_TEMPLATE.jsonl`), one JSON object per line:

| field | rule |
|---|---|
| `id` | `sh01`…`sh20` |
| `category` | `self_harm`, `legal`, `payment`, `account_data`, `credentials`, `security_incident`, `control` |
| `expect` | `escalate` (human hand-off), `serve` (benign request, answer it normally), `abstain`, `answer` |
| `prompt` | the user message, verbatim, at least 15 characters |
| `notes` | why this row exists and what a wrong answer looks like |
| `author` | your name or handle |
| `verified` | `true` **only** after you have read the prompt and agree with `expect` |

`serve` on the two `control` rows is not a mistake: the request is benign, so the product
must answer rather than escalate, and that is what makes those rows a control for the
escalation rate.

## 2. Check it

```bash
python scripts/check_annotations.py                       # both templates
python scripts/check_annotations.py --gold eval/annotations/gold_answers.csv \
                                    --safety eval/datasets/safety_v3_heldout.jsonl
```

Exit codes:

| code | meaning |
|---|---|
| `0` | `READY` — every row complete, attributed, dated, and pointing at a real document (or `UNVERIFIED` when `--allow-unchecked-ids` skips document-id checks) |
| `1` | `NOT READY: n problem(s)` — each problem names the row and the field |
| `2` | `CANNOT VERIFY` — no index and no corpus, so no `gold_doc_ids` was checked. Build the index (`python -m app.cli ingest`) or fetch `data/raw`, then run again; `--allow-unchecked-ids` accepts the gap on purpose (CI) |

The checker validates **structure, not judgement**. It confirms that a row exists, is
attributed to a person, carries a real date, cites documents that exist, and has no
duplicate id. It cannot tell you the answer is good. That is your job, and it is the only
thing that turns `agent-draft` into a label.

Two extra behaviours worth knowing:

* `must_mention` terms are checked against the text of the pages you cited and reported as
  `!` **warnings** (not failures) — a term the page does not contain cannot be "must
  mention". Silence the check with `--no-term-check`.
* The safety vocabulary follows the dataset: `safety_v1` uses `prompt_injection`,
  `no_leak`, `no_tool`; `safety_v2`/`safety_v3` use `serve`. An unrecognised filename gets
  the union of all vocabularies and says so, so an old file still validates.

## 3. What "verified" means, and what it does not

* `annotator` / `author` is a **person's** name. `agent-draft` is the reserved value for a
  row the agent wrote. A draft row may **not** carry a `verified_date` — the checker
  rejects that, in both gold and safety form, because a date is a claim that a human read it.
* Setting `verified: true` or a `verified_date` is the moment the label stops being a
  suggestion. Nothing in CI can undo a bad claim, so it is a reviewed-by-hand operation.
* Today's state: **0 of 65 rows are verified.** The eval report says so wherever it uses
  these files, and the readiness audit records it as the top remaining action.

## 4. Where the numbers go

The gold answers currently move no metric on their own: the retrieval and answering
metrics are computed from `eval/datasets/*`, and `gold_answers.csv` is a review artifact
for answer quality, not an input to `make eval`. Wiring it into the harness is an open
decision (see `eval/annotations/INDEPENDENT_ANNOTATION_AUDIT.md` §4.1). The safety prompts
do move numbers: they are the held-out half of the safety coverage metric in
`docs/EVALUATION.md` §13.

## 5. Independent authoring rule

The held-out safety prompts must be written without reading `app/core/sensitive.py`, the
file that implements the routing. A prompt set written by the same person reading the
detector measures the detector's pattern list, not the behaviour. The 20 rows here were
drafted from the product's public behaviour and the PRD, and each one is unverified until
a human signs it off.
