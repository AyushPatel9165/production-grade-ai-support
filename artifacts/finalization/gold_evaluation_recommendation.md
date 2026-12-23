# Gold Answer Evaluation — Technical Analysis & Recommendation

- **Date:** 2026-12-23
- **Status:** **PROPOSAL PENDING HUMAN APPROVAL** (no official evaluation metric or baseline modified)

## 1. Current Usage
`rg gold_answers app/ eval/ scripts/ tests/` confirms **zero consumers** in the evaluation or application runtime. Only `scripts/check_annotations.py`, `scripts/build_annotation_draft.py`, and `tests/test_annotations.py` read the gold answer CSVs.

## 2. Dataset Overlap & Leakage Check
- **Total rows in `gold_answers_agent_draft.csv`:** 45
- **Overlap with `eval/datasets/retrieval_v0.3.jsonl`:** **45 / 45 IDs** match `retrieval_v0.3.jsonl`
- **Split breakdown:** **45 / 45 are in `dev`** (`0` in `test`)
  - Question types: `answerable_single_doc` (20), `paraphrase` (14), `procedural` (6), `multi_doc` (5)
- **Leakage assessment:**
  - **No `test`-split leakage** exists today because all 45 rows live in `dev`.
  - **However, `dev`-tuning leakage risk IS high** if the same 45 rows are used simultaneously to tune prompts/thresholds *and* reported as an "answer correctness" headline number.
  - **Model-origin bias:** all 45 current answers are `agent-draft` (model-written). Using model-written references to grade the same/similar model family inflates scores via stylistic agreement — not human truth.

## 3. Which Metrics Could Benefit
| Metric | Current State | Potential Benefit from Human-Verified Gold Answers |
|---|---|---|
| Reference-based answer correctness | Not built (deliberately deferred in `README.md`) | Could measure semantic equivalence / key-fact recall against human references (`must_mention` + `must_not_claim`) |
| `must_not_claim` trap detection | Unchecked | Directly catches known FastAPI traps (e.g., CORS `"*"` with credentials, JWT signed-not-encrypted, pre-0.108 `TemplateResponse`) |
| Judge calibration (`eval/judge_calibration.py`) | Calibrated on `judge_labels_v1.csv` | Provides an independent secondary check once human-verified |
| Retrieval metrics (Recall@k, MRR, nDCG) | Already measured on `retrieval_v0.3.jsonl` | No gain unless multi-gold additions (`q002`, `q003`, `q409`, `q425`) are explicitly approved and versioned as `v0.4` |

## 4. Impact on Baseline vs Improved Comparisons
- **Do NOT retroactively alter `v0.3` baselines or `eval/reports/*`.**
- Adding a new `must_mention` / `must_not_claim` scorer should run as an **isolated, versioned evaluation script** (e.g., `eval/gold_answer_eval.py`) producing separate report artifacts, keeping all 17 existing gated metrics in `scripts/check_eval_floors.py` unchanged.

## 5. Recommendation
**KEEP gold answers as a human review artifact today; integrate ONLY after human sign-off (Option B — phased, isolated integration):**
1. **Before integration (prerequisite):** Human verifies all 45 rows, fixes `q501` (`TemplateResponse` signature contradiction), `q012` (unsupported circular-import note), and `q507` (weak `request-files.md` link), and decides on the 8 near-duplicate replacements.
2. **Once verified:** Build an isolated `eval/gold_answer_eval.py` that reports:
   - `must_mention` recall (deterministic, zero LLM cost)
   - `must_not_claim` violation count (deterministic / judge-assisted)
   - Label provenance banner: `human_verified: N/45` — refusing to report a headline "gold correctness" score while `verified < 45`.
3. **Split hygiene:** Author a smaller held-out `test`-split gold set (15–20 rows) before using reference-based correctness for release gating.
