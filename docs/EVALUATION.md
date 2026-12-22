# Evaluation

How retrieval quality is measured, what the current numbers are, and what is still unproven. Companion to [PRD §14](PRD.md).

**Rule for this file:** every number is copied from a committed artifact in [`eval/reports/`](../eval/reports). If a run does not exist, the number stays `not yet measured`.

---

## 1. Current scope

Two layers are measured, both from committed artifacts:

- **Retrieval** (§2–§7): does the right evidence reach the context window? Dataset v0.1, E0 vs E1 vs E2.
- **Answering** (§8–§9): does the system answer only when the evidence supports it, and does it cite it? Gate calibration + chat-level metrics on dataset v0.2.

Answer *correctness against a reference answer* with a hosted model is still open (§10).

| Item | Value |
|---|---|
| Dataset | `eval/datasets/retrieval_v0.1.jsonl` — 38 questions (34 answerable, 4 unanswerable), v0.1 **provisional**; `retrieval_v0.2.jsonl` adds 14 out-of-domain negatives for the gate (§8) |
| Splits | dev = 22, test = 16 (held out; no tuning on it) |
| Corpus | 55 FastAPI documentation pages, 662 chunks, 90,440 tokens, pinned at commit `2d6a884` |
| Relevance unit | document (`gold_doc_ids`) — a document ranks by its best-placed chunk |
| Embeddings | `BAAI/bge-small-en-v1.5` (384d, local, ONNX, no API key) |
| Store | SQLite dev backend (Postgres/pgvector backend implemented, integration-tested separately) |
| Runs | `retrieval_dev_20261222T074005Z_p1`, `retrieval_test_20261222T074023Z_p1` |

## 2. Configurations compared

| Run | Pipeline |
|---|---|
| `E0 dense` | cosine vector search only, top-20 → 10 |
| `E1 hybrid` | dense top-20 + BM25 top-20 → RRF (k=60) → 10 |
| `E2 hybrid+rerank` | E1 → cross-encoder rerank of 20 candidates (`Xenova/ms-marco-MiniLM-L-6-v2`) → 10 |

All three use the same chunking, the same index, `max_chunks_per_doc=3`, and the same question set. `--force-rerank` makes the ablation measure the reranker even though it is disabled by default in config.

## 3. Results

### Dev split (22 scored questions)

| Metric | `E0 dense` | `E1 hybrid` | `E2 hybrid+rerank` |
|---|---:|---:|---:|
| Recall@5 | 0.950 | **1.000** | 1.000 |
| Recall@10 | 0.950 | **1.000** | 1.000 |
| MRR@5 | **0.875** | 0.850 | 0.804 |
| nDCG@5 | **0.878** | 0.864 | 0.845 |
| latency p50 (ms) | **23.8** | 28.6 | 525.8 |
| latency p95 (ms) | **27.8** | 35.0 | 671.2 |
| questions with no relevant hit in top-10 | 1 | **0** | **0** |
| MRR@5 95% CI (bootstrap, 2000 iters) | [0.750, 0.975] | [0.725, 0.963] | [0.679, 0.925] |

### Test split (16 scored questions, held out)

| Metric | `E0 dense` | `E1 hybrid` | `E2 hybrid+rerank` |
|---|---:|---:|---:|
| Recall@5 | 1.000 | 1.000 | 1.000 |
| Recall@10 | 1.000 | 1.000 | 1.000 |
| MRR@5 | **0.964** | 0.893 | 0.911 |
| nDCG@5 | **0.906** | 0.874 | 0.874 |
| latency p50 (ms) | **21.6** | 28.6 | 511.9 |
| latency p95 (ms) | **28.5** | 74.6 | 723.9 |
| MRR@5 95% CI | [0.893, 1.000] | [0.786, 1.000] | [0.786, 1.000] |

## 4. What the numbers actually say

1. **Hybrid retrieval fixed the only recall miss.** Dense-only put the right page outside the top-10 for `q007` ("tests against a real database with rollback"). Adding BM25 surfaced it. Dev Recall@5: 0.950 → 1.000 (+5.0 pts) for **+7 ms p95**.
2. **That single gain is not statistically strong.** With 22 questions, one question moving is 4.5 points. The bootstrap CI on MRR@5 spans ~25 points. This dataset can detect large regressions, not small improvements — which is exactly why Phase 3 expands it to 110 questions with harder, paraphrase-style phrasing.
3. **Cross-encoder reranking did not earn its latency.** Dev MRR@5 fell 0.850 → 0.804 (−4.6 pts); test MRR@5 rose 0.893 → 0.911 (+1.8 pts). The sign flips across splits, so the honest reading is "no measurable effect at this sample size", while the cost is unambiguous: **+490 to +650 ms p95** (≈ 20× the whole retrieval step) against a 300 ms budget for rerank in PRD §10.2.
   **Decision:** the reranker ships **behind `FEATURE_RERANK`, default `false`**, with the ablation reproducible via `--force-rerank`. Shipping it as "the improvement" would have been the exact kind of unearned claim this project is meant to avoid.
4. **Dense-only is a strong baseline here** because the corpus is small (662 chunks) and the questions share vocabulary with their source pages. A hard baseline is good news: any future gain has to be real.

### Known weaknesses / next experiments (Phase 3)

| # | Observation | Planned experiment |
|---|---|---|
| W1 | Dataset is too easy and too small (22/16) | Expand to 110 questions: paraphrased, multi-document, procedural, 15% unanswerable |
| W2 | Reranker is a small MS MARCO model run on 2 vCPUs | Re-test with `BAAI/bge-reranker-base` / hosted reranker on a machine with ≥ 2 GB RAM (needs > 1.1 GB; the current sandbox OOMs) |
| W3 | RRF `k=60` inherited from the paper, never swept | Sweep `k ∈ {10, 30, 60}` and candidate depth on dev |
| W4 | `max_chunks_per_doc=3` competes with doc-level recall | Sweep 1/2/3 at fixed context size |
| W5 | Chunking target 400 tokens never ablated | Ablate 256 / 512 / 1024 and report all three |
| W6 | Only English, single corpus | `I18N-03`: multilingual subset later; second corpus for synthesis questions |

## 5. Reproducing

```bash
make fetch                 # downloads the pinned corpus into data/raw/
make ingest                # 662 chunks, ~2 min on 2 vCPU (local embeddings, $0)
make eval                  # dev split: E0 / E1 / E2 with the reranker forced on
make eval-test             # held-out test split
```

Each run writes `eval/reports/retrieval_<split>_<timestamp>_<tag>.{json,md}` containing per-question ranks, latency per stage, the retrieval parameters, the chunking parameters, the dataset `sha256` and the embedding model. `index_meta` in the store records the chunk params and embedding model the index was built with, so an index/query mismatch is detected instead of silently producing wrong neighbours.

## 6. Metric definitions

See PRD §14.2. Implementation: [`eval/metrics.py`](../eval/metrics.py).

- **Document-level relevance.** A hit is relevant when `hit.doc_id ∈ gold_doc_ids`. Rankings are de-duplicated by document before scoring — an earlier version scored raw chunk lists and produced nDCG > 1 because three chunks of one page counted as three relevant hits. That regression is now pinned by `tests/test_eval_metrics.py::test_ndcg_never_exceeds_one_with_repeated_documents`.
- **Bootstrap CI** (`bootstrap_ci`, seeded, 2000 iterations, 95%) is reported next to every mean so that a 2-point difference is not read as a win.
- **Latency** comes from in-process stage timings (`embed`, `dense`, `bm25`, `fusion`, `rerank`, `select`), recorded per question in the artifact.

## 7. Cost

| Item | Cost |
|---|---|
| Embedding the corpus (662 chunks, local bge-small) | $0 — local ONNX model |
| Query embedding | $0 |
| One dev eval run (22 questions × 3 modes) | $0, ~40 s wall clock |
| One chat eval run (52 questions, mock provider) | $0, ~12 s wall clock |
| Hosted-embedding comparison (Phase 3) | to be measured with a price table in config |

## 8. Abstention gate - calibration (Phase 2, measured)

The gate decides **answer or abstain before generation**. Its thresholds are fitted, not guessed:

```bash
make eval-gate      # dev: calibrate -> test: held-out verification
```

Artifacts: [`gate_calibration_dev.md`](../eval/reports/gate_calibration_dev.md) and [`gate_calibration_test_verify.md`](../eval/reports/gate_calibration_test_verify.md).

**Dataset.** `retrieval_v0.2.jsonl` = v0.1's 38 questions **+ 14 out-of-domain negatives** ("How do I enable TLS 1.3 on nginx?", "Which payment methods are supported for annual billing?" …) — 52 questions, dev 27 (7 unanswerable), test 25 (11 unanswerable). Negatives exist because "does it abstain when it should" cannot be measured on questions that all have answers.

**Selection rule.** Maximise balanced accuracy (`(answer recall + abstain recall) / 2`) subject to a hard safety budget of **at most 1 wrong answer on dev**; ties break toward the cross-encoder's theoretical boundary (relevance 0). A weighted false-answer cost (`w=3`) is reported alongside.

| Split | Questions | Chosen thresholds | Answer recall | Abstain recall | False answers | False abstentions | Balanced acc |
|---|---|---:|---:|---:|---:|---:|---:|
| dev (fitted) | 20 answerable / 7 unanswerable | `relevance_min=0.0, coverage_min=0.0, margin_min=0.0` | 0.850 | 0.857 | 1 | 3 | 0.854 |
| test (held out) | 14 answerable / 11 unanswerable | same (applied, not re-fitted) | **0.929** | **1.000** | **0** | 1 | **0.964** |

Mean top-1 cross-encoder relevance separates the classes clearly: **3.00 on answerable** vs **−5.43 on unanswerable** (dev). The margin rule (`top1 − top2`) was swept and set to 0: it caught one false positive but cost three legitimate answers (three dev questions score > 0 relevance with a small top-1/top-2 gap).

**What this shows.** On the held-out split the gate answered 13 of 14 answerable questions and abstained on **all 11** unanswerable ones. With 11 negatives, one flip is 9 points, so the honest claim is "strong on this split", not "0.96 forever".

## 9. Grounded answers - chat-level results (Phase 2, measured)

```bash
make eval-chat      # runs retrieval + gate + generation + post-check per question
```

Artifacts: [`chat_dev_20261222T0932.md`](../eval/reports/chat_dev_20261222T0932.md), [`chat_test_20261222T0931.md`](../eval/reports/chat_test_20261222T0931.md).

| Metric | Dev (n=27) | Test (n=25, held out) |
|---|---:|---:|
| Answered rate on answerable | 0.850 | **0.929** |
| Abstain rate on unanswerable | 0.857 | **1.000** |
| False answers (confident + wrong) | 1 | **0** |
| False abstentions (needless escalation) | 3 | 1 |
| Citations per answer (mean) | 2.00 | 1.85 |
| Citation precision (citations on gold docs) | 0.735 | 0.731 |
| Answers with ≥ 1 gold citation | 1.000 | 0.846 |
| Post-check pass rate | 1.000 | 1.000 |
| Mean unsupported-claim ratio | 0.000 | 0.000 |
| End-to-end latency p50 / p95 | 371 / 606 ms | 371 / 494 ms |
| **Streaming TTFT p50 / p95** (retrieval + gate) | 360 / 483 ms | 363 / 568 ms |
| Answers streamed / retracted | 17 / 0 | 13 / 0 |

**Read these numbers with three caveats, all recorded inside the artifacts:**

1. **Provider is `mock`** (`mock-extractive-v1`). The generator copies sentences out of the retrieved chunks and cites them, so claim-level faithfulness is 1.0 *by construction*. That number describes the harness, not a model. Faithfulness for `gpt-4o-mini` requires `LLM_PROVIDER=openai` and an LLM judge (PRD §14.3); it is **not** claimed here.
2. **Citation precision counts only gold documents.** A correct, useful citation to a page outside `gold_doc_ids` scores 0 — so 0.73 is a lower bound, not a quality verdict. The complementary metric ("≥ 1 gold citation") is 0.85–1.00.
3. **Latency excludes network + a real model.** Retrieval + gate + post-check are included; `mock` generation is ~0.3 ms, so the measured TTFT (≈ 360 ms) is *everything except the first token from a model*. With a hosted model that first token costs another ~300–600 ms; the pipeline's own overhead is what these numbers isolate.
4. **Streaming was measured on the answerable subset only** (`--stream`, 20 dev / 14 test questions). Abstractions that never stream text are excluded by design: an abstention emits `meta → abstain → done`, no tokens.

**Bugs these numbers caught** (each now pinned by a test):
- `hl[6]` inside quoted doc text was parsed as citation `[6]`, so an answer that only had 5 sources was failed as "hallucinated source". Marker regex now requires a standalone `[n]`.
- A citation written at the end of a sentence ("… like this. [1] So, …") was split onto the *next* sentence, so a fully cited answer measured as 50% uncited. `substantive_sentences` now re-attaches leading markers.
- The post-check computed `unsupported_ratio > 0.2` without recording why, so an abstention had no reason code.
- Turns answered from a **tool result** were failed for having no document citations. Post-check now requires citations only for document-grounded answers.

## 10. Not measured yet

| Item | Why it is still open |
|---|---|
| Faithfulness / answer correctness with a real model | needs `LLM_PROVIDER=openai|ollama` + LLM-judge calibration; only the harness is measured today |
| Tool-call accuracy (right tool, right arguments) | the tool path is covered by tests (allowlist, confirmation, idempotency, cross-tenant refusal) but not by a scored dataset |
| TTFT with a hosted model | the pipeline's own TTFT is measured (360–570 ms); the model's first-token time is not, because no hosted run exists yet |
| Cost per query with a hosted model | price table exists in the adapter; no hosted run yet |
| Multi-turn conversational quality | sessions cap at 10 turns and are tested for ownership, not for answer quality |
