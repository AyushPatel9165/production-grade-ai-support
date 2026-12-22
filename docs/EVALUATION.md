# Evaluation

How retrieval quality is measured, what the current numbers are, and what is still unproven. Companion to [PRD §14](PRD.md).

**Rule for this file:** every number is copied from a committed artifact in [`eval/reports/`](../eval/reports). If a run does not exist, the number stays `not yet measured`.

---

## 1. Current scope

Phase 1 evaluates **retrieval only** — the part of the pipeline that decides whether the right evidence is even available to answer from. Answer quality (faithfulness, citations, abstention) needs the generation path and is measured in Phase 2/3.

| Item | Value |
|---|---|
| Dataset | `eval/datasets/retrieval_v0.1.jsonl` — 38 questions (34 answerable, 4 unanswerable), v0.1 **provisional** |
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
| Hosted-embedding comparison (Phase 3) | to be measured with a price table in config |

## 8. Not measured yet

Answer correctness, faithfulness, citation precision/recall, abstention accuracy, tool-call accuracy, p95 end-to-end latency and cost per query are **not measured** and therefore not published anywhere. They require the generation path (Phase 2) and the LLM-judge calibration described in PRD §14.3.
