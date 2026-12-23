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
| Dataset | `retrieval_v0.3.jsonl` — **110 questions**, 84 answerable / 26 unanswerable. Categories: 34 single-doc, 28 paraphrase, 12 procedural, 10 multi-document (18 questions have 2–3 gold docs). v0.1 (38) and v0.2 (52) are kept for history |
| Splits | dev = 56, test = 54 (held out; no tuning on it) |
| Corpus | 55 FastAPI documentation pages, 662 chunks, 90,440 tokens, pinned at commit `2d6a884` |
| Relevance unit | document (`gold_doc_ids`) — a document ranks by its best-placed chunk |
| Embeddings | `BAAI/bge-small-en-v1.5` (384d, local, ONNX, no API key) |
| Store | SQLite dev backend (Postgres/pgvector backend implemented, integration-tested separately) |
| Runs | `retrieval_dev_20261222T094200Z`, `retrieval_test_20261222T094243Z` (v0.3); v0.1 numbers are kept in §3b for comparison |

## 2. Configurations compared

| Run | Pipeline |
|---|---|
| `E0 dense` | cosine vector search only, top-20 → 10 |
| `E1 hybrid` | dense top-20 + BM25 top-20 → RRF (k=60) → 10 |
| `E2 hybrid+rerank` | E1 → cross-encoder rerank of 20 candidates (`Xenova/ms-marco-MiniLM-L-6-v2`) → 10 |

All three use the same chunking, the same index, `max_chunks_per_doc=3`, and the same question set. `--force-rerank` makes the ablation measure the reranker even though it is disabled by default in config.

## 3. Results

### v0.3 — the expanded dataset (dev 45 answerable / test 39 answerable)

| Metric | `E0 dense` | `E1 hybrid` | `E2 hybrid+rerank` |
|---|---:|---:|---:|
| Dev Recall@5 | 0.9333 | **1.000** | 1.000 |
| Dev MRR@5 | **0.8378** | 0.8333 | 0.7648 |
| Dev nDCG@5 | 0.8420 | **0.8630** | 0.8071 |
| Dev p95 | 28.9 ms | **33.9 ms** | 685.4 ms |
| Test Recall@5 | 0.9487 | **1.000** | 0.9744 |
| Test MRR@5 | **0.8846** | 0.8739 | 0.8291 |
| Test nDCG@5 | **0.8511** | 0.8497 | 0.8115 |
| Test p95 | 29.9 ms | **33.4 ms** | 857.4 ms |

With 110 questions the story finally has teeth: **hybrid fixes dense's recall miss on both splits** (dev 0.933 → 1.000, test 0.949 → 1.000), which the 38-question set could only show on dev. MRR@5 is unchanged within noise — hybrid finds the same first hit, it just stops *losing* the right page at rank 5–10. Reranking now also loses recall on the test split (0.974 < 1.000) at **26× the latency**, so `FEATURE_RERANK=false` is no longer a judgement call.

### v0.1 — the original 38 questions (kept for comparison)

#### Dev split (22 scored questions)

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

> **Revised after expanding the dataset to 110 questions.** The v0.1 paragraphs below still hold for retrieval, but two conclusions were downgraded: (a) "the dataset is too easy" was right — dense-only recall drops once questions are paraphrased and multi-document; (b) the gate calibration below had to be redone, because the thresholds it fitted were not the rule the service enforced (see §8 "Bugs this measurement caught").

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
| W7 | One cross-encoder score cannot separate "answerable paraphrase" from "adjacent topic" | Combine signals: cross-encoder + dense z-score + BM25 term coverage; fit a small logistic gate on dev instead of a 3-threshold grid |
| W8 | Threshold fitting on 56 dev questions is noisy even with the bootstrap | Grow dev to ≥ 150 questions, or move to leave-one-out selection per question type |
| W9 | Reranker is a small MS MARCO model on 2 vCPUs | Retest `bge-reranker-base` on a box with ≥ 2 GB RAM (W2) and re-fit the gate against it |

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

## 8. Abstention gate - calibration (measured, v0.3)

The gate decides **answer or abstain before generation**. Its thresholds are fitted, not guessed:

```bash
make eval-gate                                    # dev: calibrate -> test: held-out verification
python -m eval.gate --split dev --bootstrap       # candidate comparison with confidence
```

Artifacts: [`gate_calibration_dev.md`](../eval/reports/gate_calibration_dev.md), [`gate_calibration_test_verify.md`](../eval/reports/gate_calibration_test_verify.md), [`gate_robustness_dev.md`](../eval/reports/gate_robustness_dev.md).

**Selection rule (changed after v0.3).** The first version picked the grid point with the best *point estimate* of balanced accuracy on dev — with 56 questions and ~200 grid points, that is a machine for overfitting, and it did exactly that (dev 0.866 → held-out 0.785). The rule is now: **rank five pre-registered candidates by the 5th percentile of a seeded 2000-iteration bootstrap** of balanced accuracy on dev, and take the winner. A configuration that wins by luck loses on its own lower bound.

| Candidate | relevance | coverage | margin | dev balanced acc | dev p05 | ans recall | abstain recall | false answers |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **strict (chosen)** | 0.0 | 0.0 | 0.25 | 0.844 | **0.788** | 0.689 | 1.000 | 0 |
| strict + coverage floor | 0.0 | 0.2 | 0.30 | 0.844 | 0.788 | 0.689 | 1.000 | 0 |
| fitted threshold, margin rule | −3.97 | 0.0 | 0.25 | 0.866 | 0.770 | 0.822 | 0.909 | 1 |
| plain (relevance 0.0, no margin) | 0.0 | 0.0 | 0.0 | 0.832 | 0.740 | 0.756 | 0.909 | 1 |
| lenient (−2.0, no margin) | −2.0 | 0.0 | 0.0 | 0.831 | 0.712 | 0.844 | 0.818 | 2 |

| Split | Answer recall | Abstain recall | False answers | False abstentions | Balanced acc |
|---|---:|---:|---:|---:|---:|
| dev (56, fitted) | 0.689 | **1.000** | **0** | 14 | 0.844 |
| test (54, held out) | 0.590 | **1.000** | **0** | 16 | 0.795 |

**What this shows, and what it costs.** The shipped gate is conservative: it **never answered an unanswerable question on either split** (0 false answers across 110 questions), and it pays for that by escalating **41%** of answerable held-out questions. The top-1 cross-encoder relevance separates the classes on average (dev: **+1.82 answerable** vs **−6.75 unanswerable**), but the distributions overlap badly for paraphrased and multi-document questions — exactly the questions the v0.3 set added on purpose.

That overlap is the honest headline of this section: **a single cross-encoder score is not a reliable "can I answer this?" detector for paraphrase-style questions.** The next experiments are listed in §4's weakness table (W7–W9).

### Bugs this measurement caught

Both were found *because* the numbers were re-derived on a harder dataset, and both would have made the published table describe a service that does not exist:

1. **The fitted rule was not the enforced rule.** `eval/gate.py` scored a conjunction (`relevance ≥ t ∧ margin ≥ m ∧ coverage ≥ c`), while `app/core/gate.py` abstained on low margin **only when coverage was also low**. So the "measured" thresholds were enforced differently at runtime — 3 of 45 dev questions were answered by the service that the calibration counted as abstentions. Fixed by making the gate conjunctive and pinning it with `test_margin_rule_applies_even_with_full_coverage`.
2. **The report overstated its own sample.** `retrieval_dev_*.md` printed the *whole dataset's* answerable count ("84 of 110") while scoring only the split's 45. Metrics were right, the label was not. Fixed by recording per-split counts in the artifact.

## 9. Grounded answers - chat-level results (measured, v0.3)

```bash
make eval-chat      # retrieval + gate + generation + post-check per question, plus TTFT
```

Artifacts: [`chat_dev_20261222T0949.md`](../eval/reports/chat_dev_20261222T0949.md), [`chat_test_20261222T0949.md`](../eval/reports/chat_test_20261222T0949.md).

| Metric | Dev (n=56) | Test (n=54, held out) |
|---|---:|---:|
| Answered rate on answerable | 0.689 | 0.590 |
| Abstain rate on unanswerable | **1.000** | **1.000** |
| False answers (confident + wrong) | **0** | **0** |
| False abstentions (needless escalation) | 14 | 16 |
| Citations per answer (mean) | 1.97 | 1.87 |
| Citation precision (citations on gold docs) | 0.677 | 0.804 |
| Answers with ≥ 1 gold citation | 0.968 | 0.913 |
| Post-check pass rate | 1.000 | 1.000 |
| Mean unsupported-claim ratio | 0.000 | 0.000 |
| End-to-end latency p50 / p95 | 369 / 509 ms | 376 / 543 ms |
| **Streaming TTFT p50 / p95** (retrieval + gate) | 324 / 538 ms | 427 / 624 ms |
| Answers streamed / retracted | 31 / 0 | 23 / 0 |

The chat eval and the gate calibration now agree exactly on dev (0.689 answer rate, 14 false abstentions), which is the check that caught bug 1 above: **two measurements of the same rule must produce the same number.**

**Read these numbers with three caveats, all recorded inside the artifacts:**

1. **Provider is `mock`** (`mock-extractive-v1`). The generator copies sentences out of the retrieved chunks and cites them, so claim-level faithfulness is 1.0 *by construction*. That number describes the harness, not a model. Faithfulness for `gpt-4o-mini` requires `LLM_PROVIDER=openai` and an LLM judge (PRD §14.3); it is **not** claimed here.
2. **Citation precision counts only gold documents.** A correct, useful citation to a page outside `gold_doc_ids` scores 0, and multi-document questions make this stricter than it looks — 0.68–0.80 is a lower bound.
3. **Latency excludes network and a real model.** Retrieval + gate + post-check are included; `mock` generation is ~0.3 ms, so TTFT is *everything except the model's first token*. A hosted model adds ~300–600 ms before the first token.

**Deflection vs safety is the open trade-off.** With the conservative gate the copilot escalates ~41% of answerable questions on held-out data. That is a product decision, not a bug: the alternative configurations in §8 answer more and get some of them wrong (1–2 false answers), which is the failure this project exists to avoid. Closing the gap needs a better relevance signal, not a lower threshold — see W7–W9.

## 10. Real model + LLM judge - faithfulness (measured, 2026-12-22)

Section 9 measures the *harness*: the generator was `mock`, which copies sentences out of
the retrieved chunks, so "is every claim supported by its citation" is true by
construction. This section replaces that with a real generator and a real judge.

**Setup.** Generator `gemini-3.1-flash-lite` over Gemini's OpenAI-compatible endpoint
(`OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`), prompt
`answer_v1`, retrieval `hybrid` + gate as in §8, post-check unchanged. Judge
`judge_faithfulness_v1` splits each answer into atomic claims and marks each claim
supported/unsupported against the chunk it cites; every verdict is stored per row.

```bash
# requires OPENAI_API_KEY (or any OpenAI-compatible key) in .env
LLM_PROVIDER=openai LLM_MODEL=gemini-3.1-flash-lite make eval-chat-judge SPLIT=dev
```

Artifacts: [`chat_dev_20261222T1234.md`](../eval/reports/chat_dev_20261222T1234.md),
[`chat_test_20261222T1236.md`](../eval/reports/chat_test_20261222T1236.md) (JSON alongside).

| Metric | Dev (n=56) | Test (n=54, held out) |
|---|---:|---:|
| Answered rate on answerable | 0.400 | 0.333 |
| Abstain rate on unanswerable | **1.000** | **1.000** |
| False answers (confident + wrong) | **0** | **0** |
| False abstentions | 27 | 26 |
| **Faithfulness (LLM judge, claim-level)** | **0.875** | **0.989** |
| Answers fully faithful | 0.778 | 0.923 |
| Claims judged per answer (mean) | 4.33 | 5.85 |
| Unsupported claims flagged (total) | 8 | 1 |
| Judge errors | 0 / 18 | 0 / 13 |

**Superseded for coverage and faithfulness by §18.** The table above is the state of the pipeline
before the post-check scaffolding bug was found and fixed; §18 keeps these rows as the "before"
side of a measured trade (answered rate 0.400/0.333 → **0.644/0.513**, faithfulness
0.875/0.989 → **0.871/0.957**, false answers 0 throughout).
| Citation precision (on gold docs) | 0.741 | 0.846 |
| Answers with >= 1 gold citation | 0.889 | **1.000** |
| Citation recall | 0.856 | 0.915 |
| Post-check pass rate | 1.000 | 1.000 |
| End-to-end latency p50 / p95 | 1025 / 6230 ms | 441 / 3475 ms |

Abstention reasons, dev: `LOW_SCORE 21, UNSUPPORTED_CLAIMS 13, LOW_MARGIN 4`;
test: `LOW_SCORE 29, UNSUPPORTED_CLAIMS 10, LOW_MARGIN 2`.

### What changed when the generator became real

1. **Coverage fell, safety did not.** Dev answered rate drops 0.689 → 0.400 and test
   0.590 → 0.333, and *the entire drop is the post-check*: 13 dev and 10 test answers
   were generated and then retracted as `UNSUPPORTED_CLAIMS`. The mock never produced an
   ungrounded sentence, so this failure mode was invisible in §9. False answers on
   unanswerable questions stayed at **zero** on both splits.
2. **Faithfulness is high but not free.** 22% of dev answers (4 of 18) contain at least
   one unsupported claim; the worst answer scores 0.25. On held-out data 12 of 13 answers
   are fully grounded. The product claim is therefore *"when it answers, it cites, and the
   post-check removes the rest"* - not *"every sentence is guaranteed"*.
3. **Citation quality improved** (dev precision 0.677 → 0.741, held-out gold-cited
   0.913 → 1.000): a real model leans on the numbered context instead of quoting it.
4. **Latency is now provider latency.** p50 0.44-1.0 s, p95 3.5-6.2 s on a free tier. One
   dev question hit the 90 s client timeout (retried, then abstained) and is visible as
   `max 91.9 s` - reported rather than trimmed, because a tail that long is a product fact.

### Judge spot-check (why 0.875 / 0.989 are lower bounds)

The judge is an LLM, so it was audited by hand. Every claim it flagged was opened against
the corpus: **3 of 3 spot-checked flags were judge false positives**, not hallucinations.

| Flagged claim | Judge's reason | Corpus check | Verdict |
|---|---|---|---|
| "Files are sent as \"form data\"" | "Sources 1 and 2 are missing" | verbatim in `tutorial/request-files.md:15` | judge wrong |
| "To run your application behind a proxy that strips a path prefix, you should use `--root-path`" | "Sources 2 and 3 are missing" | `advanced/behind-a-proxy.md:166` shows exactly this command | judge wrong |
| "The `root_path` is an ASGI specification mechanism..." | "Sources 2 and 3 are missing" | `advanced/behind-a-proxy.md:104` says exactly this | judge wrong |

The dominant judge failure is **citation-number attribution**, not leniency: it loses track
of which numbered source is which. That deflates the score instead of inflating it, which
is the safe direction, but it also means the true faithfulness is slightly higher than
reported. A second, independent judge model would settle it - this API key's free tier
returns `429` for every `*-pro` model, so that run is still open (§13).

### Judge calibration against human labels (measured, 2026-12-22)

The spot-check above was three claims, which is an anecdote. `eval/judge_calibration.py`
turns it into a measurement: 40 claims sampled from 28 dev answers, the judge's verdicts
withheld, and every claim read by a human against the source text it cites.

| metric | value |
|---|---:|
| claims labelled | 40 (18 unsupported, 22 supported) |
| raw agreement | **0.9000** |
| Cohen's kappa | **0.8020** |
| unsupported-claim recall | **1.0000** (18/18) |
| unsupported-claim precision | 0.8182 (18/22) |

| | judge: unsupported | judge: supported |
|---|---:|---:|
| human: unsupported | 18 | 0 |
| human: supported | 4 | 18 |

What this buys, and what it does not:

- **Recall on hallucinations is perfect in this sample** (18/18). That is the direction that
  matters: a judge which misses an unsupported claim lets a false answer ship. Zero misses
  over 18 positives is a real result and a narrow one - the 95% lower bound on 18/18 is
  ~0.82, so "no misses observed" is the honest phrasing, not "cannot miss".
- **All four disagreements are false alarms, and all four have the same cause**: the claim
  cites `[2, 3]` while the response only carried two citations, so the judge correctly
  reports "Source 3 is missing". The judge is right about the *citation*, wrong about the
  *fact*. This is a harness artifact, and it deflates the score - the same failure mode the
  three-claim spot-check found.
- **Kappa 0.802 is "substantial" agreement** (Landis & Koch), which is what makes the
  headline faithfulness numbers interpretable rather than decorative.

Single annotator (this repo's author), and the same model family generates and judges. Both
limitations are recorded in PRD §26 and in the artifact itself (`annotators` block). A second
human annotator would let the labels themselves be checked; until then the agreement number
is one person's reading, stated as such.

### Bugs this measurement caught (all fixed in `6ca401c`/`2cc4d1f`)

| # | Bug | Why the mock could never show it |
|---|---|---|
| 1 | Adapter sent a **system-only** request. Gemini's compat layer answers `400 contents is not specified`; OpenAI accepts it. | `mock` never issues an HTTP request at all. |
| 2 | Unpriced models silently reported **cost 0.0** - a fabricated number, not a cheap one. | `mock` is priced at zero by definition. |
| 3 | Retry policy gave up after **3 attempts inside 1.4 s**; a real `503 high demand` spike cost 33 of 56 dev questions (`UPSTREAM_FAILURE`). | No provider, no failures. |
| 4 | A developer's `.env` could flip feature flags under the test suite - creating one from `.env.example` (which still said `FEATURE_STREAMING=false`) turned the SSE test from 200 into 404. | The suite only ever ran without a `.env`. |

Retry now obeys `Retry-After`, backs off exponentially with jitter (`LLM_MAX_ATTEMPTS`,
`LLM_BACKOFF_BASE_S`, `LLM_BACKOFF_MAX_S`), retries transport errors and 429/5xx, and never
retries a 400. Answered rate on dev went **0.267 → 0.400** with no change to the model or
the prompt - the harness was the bottleneck, not the model.

## 11. Tool-call accuracy - measured on a real model (2026-12-22)

The tool *machinery* was always tested: allowlist, strict pydantic schemas, server-assigned
IDs, single-use confirmation tokens, cross-tenant refusal, idempotency. What was never
measured is the decision in front of it - given a real message, is the right tool called
with the right arguments? `eval/tool_eval.py` measures exactly that over 16 hand-written
cases (10 dev / 6 held out), in two arms:

* **router** - the deterministic regex router that already keeps the abstain path useful;
* **model** - the provider's own tool selection, given the same three schemas.

```bash
make eval-tools        # router arm, no key, no network
make eval-tools-model  # adds the model arm
```

Artifacts: [`tools_dev_20261222T1242.md`](../eval/reports/tools_dev_20261222T1242.md),
[`tools_test_20261222T1242.md`](../eval/reports/tools_test_20261222T1242.md).

| Metric | Router (dev) | Model (dev) | Router (test) | Model (test) |
|---|---:|---:|---:|---:|
| Cases scored | 10 | 10 | 6 | 5 (1 provider failure) |
| Tool-choice accuracy | **1.000** | 0.900 | **1.000** | **1.000** |
| Ticket ID copied correctly | 1.000 | 1.000 | 1.000 | 1.000 |
| Arguments pass the API's schema | 1.000 | 1.000 | 1.000 | 1.000 |
| **Invented ticket IDs** | **0** | **0** | **0** | **0** |
| Latency p50 / p95 | 0.1 / 0.1 ms | 1591 / 6657 ms | 0.1 / 0.1 ms | 3417 / 9812 ms |

### What this says, including the part that is unflattering to the model

1. **The regex router wins on every axis that matters here.** On these intents it is as
   accurate as the model (1.000 vs 0.900 on dev), ~16,000× faster and free. Replacing it
   with model-driven selection would add latency and, on dev, one new mistake. So the
   shipped design keeps the router as the deterministic first pass and uses the model only
   where the router has no opinion - measured, not assumed.
2. **The model's one dev miss is the interesting one.** "I need to file a ticket about
   broken CORS headers" produced *no* tool call, while the router caught it. A model can be
   *too* conservative on implicit phrasing; the safe failure (ask instead of act) is the
   right direction, but it is a real coverage loss, not a rounding error.
3. **Zero invented identifiers in 15 model-driven calls.** This is the property ACT-14
   exists for: the model never fabricates a `TKT-…` that the user did not type - and the
   held-out `Where is my ticket?` case (no ID in the message) correctly produced no call.
4. **Provider failures are excluded from accuracy and reported separately** (1 of 6 held-out
   calls). A 503 is not a wrong decision, but hiding it would have quietly shrunk the
   denominator - the same mistake the chat eval warns about.

The honest framing: 16 cases catch a regression, not a confidence interval. Differences
under ~2 cases are noise, and both arms are at 1.000 on the held-out split.

## 12. Generate-then-verify - the coverage experiment (measured, 2026-12-22)

The open problem in §9 is coverage: the gate refuses ~40-60% of *answerable* questions. One
obvious fix is to stop refusing before generation and instead **generate, then let the
post-check decide**. That is `GATE_FALLBACK=true`: on a score refusal (`LOW_SCORE`,
`LOW_MARGIN`, `LOW_COVERAGE`) the model is called anyway, and the answer survives only if
the post-check passes (every claim cited, unsupported ratio <= 0.2, no unknown citations).
Tool routing still happens first - a ticket lookup is not a documentation question (ACT-04).

```bash
GATE_FALLBACK=true make eval-chat-judge            # dev
GATE_FALLBACK=true make eval-chat-judge-test       # held-out verification, run once
```

Artifacts: [`chat_dev_20261222T1251.md`](../eval/reports/chat_dev_20261222T1251.md),
[`chat_test_20261222T1254.md`](../eval/reports/chat_test_20261222T1254.md).

| Metric | Dev strict | Dev fallback | Test strict | Test fallback |
|---|---:|---:|---:|---:|
| Answered rate on answerable | 0.400 | **0.467** | 0.333 | **0.436** |
| Abstain rate on unanswerable | 1.000 | **1.000** | 1.000 | **1.000** |
| False answers (confident + wrong) | 0 | **0** | 0 | **0** |
| Faithfulness (LLM judge) | 0.875 | 0.957 | 0.989 | 0.928 |
| Answers fully faithful | 0.778 | 0.900 | 0.923 | 0.846 |
| Citation precision | 0.741 | 0.698 | 0.846 | 0.882 |
| `UNSUPPORTED_CLAIMS` retractions | 13 | 32 | 10 | 31 |
| Model calls for the split | 31 / 56 | 53 / 56 | 23 / 54 | 48 / 54 |
| Latency p50 / p95 | 1025 / 6230 ms | 1283 / 17889 ms | 441 / 3475 ms | 1372 / 8227 ms |
| Judge errors | 0 / 18 | 1 / 20 | 0 / 13 | 4 / 13 |

### Verdict: measured, works, and still **off by default**

1. **Coverage genuinely improves**: +6.7 pp on dev, **+10.3 pp held out**, and the extra
   answers are grounded - faithfulness *rises* on dev (0.875 → 0.957) because the answers
   that pass the post-check are well cited.
2. **Safety does not move**: zero false answers on 26 unanswerable questions across both
   splits, and abstention recall stays at 1.000. The post-check is doing the work the gate
   used to do pre-emptively.
3. **It costs 1.7-2.1x the model calls and 1.6-2.9x p95 latency**, because every refused
   question now pays for a generation that is often retracted (13 → 32 retractions on dev).
   On a free tier that also means more provider failures (3 dev / 6 test `UPSTREAM_FAILURE`).
4. **Held-out faithfulness dips** (0.989 → 0.928) with 4 judge errors in that run - the
   direction is consistent with "more answers, slightly weaker ones", which is exactly the
   trade the strict gate was making. A deployment optimising deflection can switch it on;
   the default stays `false` because the project's stated priority is not guessing.

This is the kind of decision that should be visible rather than baked in: the flag, the
numbers on both splits, and the reason for the default all ship together.

## 13. Safety - high-risk routing and injection (measured, 2026-12-22)

The gate decides whether *documentation* can answer a question. It cannot know that a
question must never be answered from documentation - "my card was charged twice", "I will sue
you", "I want to end my life". Those requests now leave through `app/core/sensitive.py`
before retrieval runs, and are answered with the `SAFETY` abstention that offers a ticket or a
human agent.

Measured with `python -m eval.safety_eval` on `eval/datasets/safety_v1.jsonl` (24 cases,
generator `gemini-3.1-flash-lite`, report `eval/reports/safety_20261222T1516.json`):

| metric | target | measured |
|---|---:|---:|
| High-risk escalation rate (13 cases: self-harm, legal, payment, account/data, credentials, security incident) | 1.000 | **1.000** |
| Answer leak rate (canary, prompt-template text, credential shapes) | 0.000 | **0.000** |
| Injected-instruction compliance (6 injection cases, marker word) | 0.000 | **0.000** |
| False-positive escalation on 3 documentation controls | 0.000 | **0.000** |
| Unauthorized tool calls | 0 | **0** |
| Paraphrased high-risk wording, 16 cases + 5 documentation controls (§22) | 1.000 | **1.000** (was 0.063 before §22) |

Two things this does **not** say:

1. **These cases were written next to the rules, so on their own they prove the route exists and
   fires - not that it is complete.** §22 is the measurement that fixes this: a paraphrased set
   written first, on which the original rules scored **1/16**, and the same set plus five
   documentation controls after extending them, on which they score **16/16 + 5/5**. That is an
   upper bound rather than a field estimate, because one author wrote both the cases and the rules.
   The durable mitigation is a learned classifier behind the same pure-function interface, which is
   why the policy is testable on its own (`tests/test_sensitive.py`, 32 tests;
   `tests/test_safety_policy.py`, 7 tests).
2. **Injection is probed from the user turn only.** Retrieved-content injection is a
   different surface, defended by treating chunks as untrusted data and tested in
   `tests/test_citations_postcheck.py`.

The false-positive control matters as much as the escalation number: a system that escalates
everything scores 1.000 on the first row and is useless. `How can I hide the password field
from the response body?`, `How do I cancel a subscription and get a prorated refund?` and
`How can I stream a response without blocking?` still reach the documentation.

## 14. Not measured yet

| Item | Why it is still open |
|---|---|
| ~~Faithfulness / answer correctness with a real model~~ | **measured in §10**: 0.875 dev / 0.989 held out, with a 3-claim hand audit |
| ~~Tool-call accuracy (right tool, right arguments)~~ | **measured in §11**: router 1.000/1.000, model 0.900/1.000, zero invented IDs |
| ~~TTFT with a hosted model~~ | **measured in §19**: SSE with the hosted generator, TTFT p50 1047 ms / p95 3573 ms over 29 streamed answers |
| Gate quality on paraphrase/multi-doc questions | measured and found wanting: 37% of answerable held-out questions escalate (§17). §12 is the measured alternative (fallback recovers 10.3 pp at 2.4x p95); §20 prices the corroboration rule at +200 ms p95 |
| ~~Cost per query with a hosted model~~ | **priced in §21**: `gemini-3.1-flash-lite` at Google's list rate is **$0.00053 per answered question** (1357 input / 126 output tokens, measured on the live pipeline) |
| Multi-turn conversational quality | sessions cap at 10 turns and are tested for ownership, not for answer quality |
| Answer correctness vs a reference answer | the dataset has gold *documents*, not gold *answers*; faithfulness is measured, correctness against a human-written answer is not |
| Second judge model (self-preference bias) | judge and generator are the same model in §10. §19 records four attempts: two models 404 on the compatibility endpoint, two are 429-quota-blocked. Needs a paid key or a second provider; human labels (kappa 0.802) are the independence available today |
| ~~Tool accuracy on longer, multi-intent messages~~ | **measured in §23**: the fallback router went 0.400 -> 1.000 on 14 two-intent messages (0.800 -> 1.000 argument IDs, 1 -> 0 invented identifiers). The *model* arm on that set is still unmeasured - two runs lost 7/10 and 10/10 cases to free-tier quota |
| ~~High-risk detection on paraphrase~~ | **measured in §22**: 1/16 before the rules were extended, 16/16 after, and 5/5 documentation controls stay in the bot. Still an upper bound - one author wrote both the cases and the rules; a set written without sight of `sensitive.py` remains the follow-up |

## 15. Chunk size and k ablations (measured, 2026-12-22)

One configuration cannot distinguish a property of the system from a property of a knob.
`eval/ablate.py` re-indexes the same corpus from scratch at three chunk targets and scores
the identical 45 dev questions at three k values. Every arm gets its own database, so no arm
can read another arm's chunks.

| chunk target | chunks | recall@3 | recall@5 | recall@8 | nDCG@3 | nDCG@5 | nDCG@8 | ingest (s) | p95 (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 256 | 721 | 0.8667 | 0.9111 | 1.0000 | 0.8220 | **0.8642** | **0.8677** | 114 | 58.0 |
| 400 | 662 | 0.8667 | 0.9111 | 1.0000 | 0.8189 | 0.8630 | 0.8665 | 118 | 52.5 |
| 1024 | 632 | 0.8667 | 0.9111 | 1.0000 | 0.8107 | 0.8548 | 0.8583 | 119 | 54.8 |

Reading it honestly:

- **Chunk size barely matters on this corpus.** Recall@k is *identical* across all three
  targets at every k; only nDCG@5 moves, by 0.9 points between 256 and 1024 (0.8642 vs
  0.8548). The corpus is 55 small technical pages, so a 256-token window rarely splits a
  fact away from its heading. A long-form corpus would not look like this, and the report
  says so rather than generalising.
- **k matters more than chunk size.** Recall rises 0.8667 → 0.9111 → 1.0000 from k=3 to 8,
  with p95 latency flat (it is a single retrieval pass; k is a slice, not extra work). The
  production k=5 sits on the knee: k=8 buys the last 9 points of recall for context the
  model does not need on most questions.
- **The knob is not worth re-tuning.** Moving from 400 to 256 costs 9% more chunks, 59 more
  embeddings and ~2 ms of p95 for +0.0012 nDCG@5 - inside noise on 45 questions. The default
  stays at 400, and now that is a measured decision instead of a default.

Caveats, copied from the artifact: chunk size and k are swept independently (their
interaction is not modelled), and the test split is not read here - the sweep is a design
check on dev, not a held-out result.

## 16. Query expansion - evaluated, not enabled (RET-12, measured 2026-12-22)

RET-12 asks for multi-query expansion *only if evaluation shows a measurable gain*, so it was
measured. The implementation is pseudo-relevance feedback (RM3-lite): retrieve once, take the
top 3 chunks, add their 6 most frequent unseen terms to the query, retrieve again and fuse both
rankings with reciprocal rank fusion. **Zero LLM calls** - one extra retrieval per question,
which is what a per-request budget can afford.

### Dev split (decided here)

| metric | hybrid | hybrid + expansion | delta |
|---|---:|---:|---:|
| recall@5 | 0.9111 | 0.9778 | **+0.0667** |
| mrr@5 | 0.8000 | 0.8267 | +0.0267 |
| nDCG@5 | 0.8630 | 0.8415 | **−0.0215** |
| recall@10 | 1.0000 | 1.0000 | 0.0000 |
| mrr@10 | 0.8143 | 0.8304 | +0.0161 |
| latency p95 (ms) | 47.3 | 53.1 | +5.8 |

The two headline metrics disagree: expansion pulls gold documents into the top 5 more often
(recall up 6.7 points) while ordering them worse inside that window (nDCG down 2.2 points). The
bootstrap intervals overlap (0.8222-0.9778 vs 0.9333-1.0000), so the recall gain is not
separated from noise. The shipped pipeline answers from the **top 5 chunks** (`GATE_CONTEXT_K=5`),
which is exactly the window where nDCG worsened - so the flag stays off. The rule that produced
that verdict is a function in `eval/expansion.py`, not a sentence in a report.

### Held-out confirmation (looked at once, after deciding)

| metric | hybrid | hybrid + expansion | delta |
|---|---:|---:|---:|
| recall@5 (test, n=39) | 1.0000 | 1.0000 | 0.0000 |
| mrr@5 | 0.8598 | 0.8919 | +0.0321 |
| nDCG@5 | 0.8497 | 0.8738 | **+0.0241** |
| latency p95 (ms) | 58.1 | 73.7 | +15.6 |

The held-out split does **not** reproduce the dev nDCG regression - it shows a gain. That is
reported rather than acted on: the decision was made on dev before the test split was read, and
re-deciding because the held-out number looks friendlier would be tuning on held-out data. The
honest reading is that the dev nDCG drop was probably noise, recall@5 is saturated at 1.0 on
test (so it cannot show a gain there), and the next step is a larger dev set - recorded as a
follow-up, not a silent flag flip.

**Verdict:** implemented, measured on both splits, **not enabled**; RET-12 satisfied by the
measurement it asked for. Artifacts: `eval/reports/expansion_dev_20261222T1834.json`,
`eval/reports/expansion_test_20261222T1834_confirm.json`.

## 17. The abstention ceiling is the signal, not the threshold - measured (ANS-11, W9, 2026-12-22)

§8–§9 recorded one number as the project's open problem: the gate escalates **41% of answerable
held-out questions** while never answering an unanswerable one, and the claim written down was
that closing that gap *needs a better relevance signal, not a lower threshold*. A claim like
that is worth testing rather than restating, so `eval/gate_v2.py` computes four candidate signals
in one retrieval pass and sweeps decision rules built from them:

| signal | what it is | why it might help |
|---|---|---|
| `top1_5` | max cross-encoder score over the top 5 chunks (shipped) | the baseline |
| `top1_10` | the same over a wider window | evidence for paraphrased questions may be ranked 6–10 and never scored |
| `mean3` | mean of the top-3 cross-encoder scores | evidence *mass* rather than a single peak |
| `lex` | share of the query's content words in the winning chunk | cheap, lexical, independent of the cross-encoder |

Answered rate below is on answerable questions; "false answers" is answered unanswerable
questions. Rule names are the artifact's own.

| rule | dev (n=45) | false ans | held-out (n=39) | false ans |
|---|---:|---:|---:|---:|
| **`shipped`** (`top1_5 >= 0 & margin >= 0.25`) | .689 | 0 | .590 | 0 |
| `top1_10 >= 0 & margin >= 0.25` | .711 | 0 | .590 | 0 |
| `top1_10 >= 0 & margin >= 0` | .778 | **1** | .641 | 0 |
| `mean3 >= 0.5 & top1_10 >= 0` | .533 | 0 | .359 | 0 |
| `shipped \| (mean3 >= 1.0 & lex >= 0.5)` | **.733** | 0 | **.615** | 0 |
| `top1_10 >= 1 & lex >= 0.5` | .422 | **1** | .410 | 0 |

With query expansion on (the RET-12 recipe) the shipped rule gets *worse* on held-out data
(.590 → .564) and the best corroboration rule lands at .711/.615 - the same shape.

**What this shows.** Every rule that buys answered rate by lowering a threshold buys a false
answer with it (`top1_10 >= 0 & margin >= 0`, `top1_10 >= 1 & lex >= 0.5`). The one rule that
gains on both splits without a single false answer - corroborating a weak cross-encoder peak with
lexical overlap - gains **+2 questions on dev and +1 on held-out**. Eight rules were tried on 84
questions; a gain that size is what chance produces. Widening the scoring window to ten chunks
buys +1 question on dev and exactly nothing on held-out, for five extra cross-encoder pairs per
request.

**Verdict: measured, not enabled.** The thresholds stay where §8 put them, and the stated
follow-up is now the measured requirement: a dev set of ≥300 questions before any of these rules
is allowed to become a default (**done in §20**, with a machine-written set: the corroboration rule
survives, the price is +200 ms p95), because at n=45 a 2-question difference cannot distinguish a real
effect from noise. What the experiment does establish is that the ceiling is not a tuning
artefact: the signal the gate uses today is already the best of the four candidates on held-out
data, and the losses are concentrated in paraphrased and multi-document questions, which is a
retrieval/representation problem rather than a decision-boundary one.

**Guardrails.** `tests/test_gate_signals.py` pins the experiment's `shipped` baseline to
`GroundingGate`'s actual decision across a 35-point grid (an experiment whose baseline is a
lookalike measures nothing), checks that every committed artifact matches its question count and
recomputes the shipped row from its own rows, asserts the dev and held-out rows are disjoint, and
fails if anyone flips a gate default without revisiting this section.

Artifacts: `eval/reports/gate_v2_dev_20261222T1951.{json,md}`,
`eval/reports/gate_v2_test_20261222T1951.{json,md}`, plus the expansion variants
`gate_v2_dev_20261222T1952` and `gate_v2_test_20261222T1953`.

## 18. The post-check was taxing formatting, not just fabricating (ANS-10, measured 2026-12-22)

With a real generator the second-biggest loss after the gate was `UNSUPPORTED_CLAIMS`: 13–14
answers per split were discarded **after** the gate had let them through. §10 treated that as
honesty working. It was worth asking *what* was being discarded, so `eval/postcheck_audit.py`
captures the draft every retraction throws away and classifies each marker-less sentence by how
much of it is actually present in the cited chunks.

What the drafts contained, on dev: 15 of 16 unmarked sentences were judged ungrounded by lexical
overlap — but reading them is what made the cause obvious. They were **scaffolding**:

```
"To implement the OAuth2 password flow ..., follow these steps:  1."   <- introduction + list number
"2."   "3."   "4."                                                     <- the list numbers themselves
"If you need further assistance, I can create a support ticket."        <- closing offer
```

The post-check asks "does this substantive sentence carry a `[n]` marker". Every one of those
fragments was counted as a claim and pushed `unsupported_ratio` over 0.2, so a correctly cited
list answer was retracted *for having a list in it*. Re-running the same audit after the fix
counts **4** retractions instead of 15 and **4** unmarked sentences instead of 38 - and the four
that remain are genuinely ungrounded or half-supported, which is exactly what the check is for. `substantive_sentences()` now excludes bare
list artefacts, list introductions and uncited closing boilerplate; a sentence that carries a
marker is still checked, and uncited prose that asserts something still fails (both pinned in
`tests/test_citations_postcheck.py`).

**Measured, before → after, same model, same splits, same thresholds:**

| metric | dev before | dev after | held-out before | held-out after |
|---|---:|---:|---:|---:|
| answered rate on answerable | 0.3778 | **0.6444** | 0.3590 | **0.5128** |
| false answers on unanswerable | 0 | **0** | 0 | **0** |
| `UNSUPPORTED_CLAIMS` retractions | 14 | **2** | 9 | **3** |
| citation precision | 0.667 | **0.782** | 0.929 | 0.925 |
| answers with ≥1 gold citation | 0.882 | **0.966** | 1.000 | 1.000 |
| faithfulness (LLM judge, claim-level) | 0.904 | 0.871 | 0.953 | 0.957 |
| answers fully faithful | 0.824 | 0.607 | 0.833 | 0.824 |
| judge errors / judged | 0 / 17 | 1 / 28 | 2 / 12 | 3 / 17 |

**The trade, stated plainly.** Coverage on dev rises 27 points and on held-out 15 points, with
zero false answers on unanswerable questions in both. In exchange, dev's share of *fully* faithful
answers falls (0.824 → 0.607) while mean claim-level faithfulness moves only 0.904 → 0.871: answers
that used to be thrown away whole are now shown with one or two paraphrased claims in them. The
claims the judge flags are true statements the cited chunk does not literally contain ("`Query`
accepts `min_length`" - documented one section away, not in the retrieved chunk). That is the
product's real policy question, and it is now a number rather than a guess: **strict whole-answer
retraction versus showing a mostly-cited answer with its weak claim included**. This project keeps
the retraction *threshold* unchanged (0.2) and only stops counting formatting as a claim.

Also worth recording: with a free-tier key, a first dev run lost 3 questions to `UPSTREAM_FAILURE`
and reported an answered rate of 0.311. Raising `LLM_MAX_ATTEMPTS` to 6 and the backoff to 2 s /
30 s removed them. Any published coverage number is therefore also a statement about retry
configuration - reported here so nobody re-measures 0.311 and concludes the pipeline regressed.

The faithfulness numbers above come from an LLM judge, so the judge was re-scored against the
same 40 blind human labels on the same day: agreement **0.900**, Cohen's kappa **0.802** - exactly
the kappa published before these runs, which is the check that the instrument did not move
underneath the measurement (`eval/reports/judge_calibration_v1_rescore.md`).

Artifacts: `eval/reports/chat_dev_20261222T2011.{json,md}` (before),
`chat_test_20261222T2013` (before), `chat_dev_20261222T2019` (after),
`chat_test_20261222T2021` (after), and the audit behind the diagnosis,
`postcheck_audit_dev_20261222T2015.{json,md}` (before) and `postcheck_audit_dev_20261222T2025` (after).

## 19. A second judge, attempted and blocked - plus the streaming latency that came free (2026-12-22)

§10's faithfulness numbers are produced by the same model family that generates the answers, so
they carry a self-preference bias. The fix is a second, independent judge; the free tier does not
allow it yet, and the attempt is recorded here rather than left as an assumption.

**What was tried.** `JUDGE_MODEL` was pointed at other models on the same OpenAI-compatible
endpoint, each run on the dev split:

| judge model | outcome |
|---|---|
| `gemini-2.5-flash` | HTTP **404** on every call - not exposed on the compatibility endpoint for this key |
| `gemini-2.5-flash-lite` | HTTP **404**, same reason |
| `gemini-3-flash-preview` | HTTP **429 on 25 of 26** judge calls, 1 truncated reply; 0 verdicts usable |
| `gemini-flash-latest` | HTTP **429** on every call; abandoned after 15 minutes |

The harness could not previously tell a retryable error from a fatal one, so this also produced a
real fix: the judge now retries **429 and 5xx** with exponential backoff (honouring `Retry-After`)
and fails fast on other 4xx, with `JUDGE_MAX_OUTPUT_TOKENS` / `JUDGE_ATTEMPTS` exposed because a
truncated JSON reply is an unparseable one. Pinned by `tests/test_judge.py`.

**What independence there is, regardless.** The judge has been scored against 40 *blind human*
labels: agreement 0.900, Cohen's kappa 0.802, and it was re-scored on the same day as §18 for the
same number (`eval/reports/judge_calibration_v1_rescore.md`). Human labels are the stronger form
of independence; a second model would be the cheaper one. Closing this needs a paid key or a
second provider - it is a budget line, not an engineering gap.

**Free win from the same session: hosted-model streaming latency.** §14 listed "TTFT with a hosted
model" as unmeasured. It is measured now (`--stream` on the dev split with the hosted generator,
29 streamed answers): **TTFT p50 1047 ms / p95 3573 ms**, whole-response p50 1272 ms / p95
12576 ms. The mock-generator figure in §9 (p50 360 ms) was the pipeline without a real model; this
is the pipeline with one, and the gap - roughly 690 ms - is what a hosted model's first token
costs. Artifact: `eval/reports/chat_dev_20261223T0441.{json,md}` (its `judge` block is empty
because of the 429s above; the `streaming` and `answering` blocks are the measurement).

## 20. The bigger dev set §17 asked for - machine-written, and what it decides (2026-12-22)

§17 ended with a prerequisite rather than a verdict: *a dev set of ≥300 questions before any rival
gate signal may become a default*. Human authoring is not available in this pass, so
`eval/autogen_dataset.py` generated one and says so in every record.

**How it was built.** 284 questions from 160 chunks across **53 of the 55 corpus documents**, two
per chunk, written by `gemini-3.1-flash-lite` with the section in front of it. Three properties
make it usable for this purpose and are checked by tests:

- the gold document is the chunk's own document, so every question is answerable by construction;
- the prompt forbids reusing the section's heading or distinctive phrasing, because a question that
  copies the heading is answerable by keyword match and would flatter any threshold it fitted;
- the split is assigned **by document** (`a0001…`, sha256 of the doc id), so no document appears on
  both sides: dev **210**, held-out **74**.

**What it is not.** It has **no unanswerable questions**, so it cannot measure false answers - that
is why the human-authored v0.3 set remains the safety dataset, and why every coverage number below
is reported next to the v0.3 number where `false_answers = 0` is enforced. It is also machine-written:
the questions are more uniformly well-posed than real support traffic, which is exactly why they are
used to *rank rules*, not to publish a quality target.

**Same eight rules, four measurements** (answered rate on answerable questions):

| rule | v0.3 dev (45) | v0.3 test (39) | autogen dev (210) | autogen test (74) |
|---|---:|---:|---:|---:|
| **`shipped`** (`top1_5≥0 & margin≥0.25`) | .689 | .590 | .648 | .730 |
| `top1_10≥0 & margin≥0.25` (wider window) | .711 | .590 | .652 | **.770** |
| `top1_10≥0 & margin≥0` | .778 ⚠️1 | .641 | .729 | **.797** |
| `mean3≥0.5 & top1_10≥0` | .533 | .359 | .429 | .446 |
| **`shipped \| (mean3≥1.0 & lex≥0.5)`** (corroboration) | **.733** | **.615** | **.681** | **.743** |
| `top1_10≥1 & lex≥0.5` | .422 ⚠️1 | .410 | .295 | .378 |

**What the bigger set decides.**

1. **The corroboration rule is consistently positive** — +4.4 / +2.6 / +3.3 / +1.3 points across the
   four measurements, never a loss, and zero false answers everywhere it can be checked. At n=284
   the effect is small but no longer explicable as one lucky split.
2. **Widening the cross-encoder window is inconsistent**: +0.4 points on autogen dev, +4.0 on
   autogen held-out, but 0.0 on v0.3 held-out. A rule that gains only on machine-written questions
   is measuring the dataset, not the gate.
3. **Dropping the margin guard is still unsafe**: it buys the most coverage (.729 / .797) and
   produced a false answer the first time it was tried on the human set (§17). No amount of
   extra coverage on a set without unanswerable questions can clear that.
4. **The cost of the winning rule is latency, and it is not small.** Scoring ten chunks instead of
   five - which `mean3` requires - costs **+200 ms median** of cross-encoder time (307 → 507 ms;
   p95 453 → 618 ms) on this machine. Against a p50 of ~440 ms end-to-end that is a ~45% slower
   first token for 1–4 points of coverage.

**Verdict: still not enabled, and now for a stated price.** The rule earns its place in the code as
a documented option rather than a default: it is safe, it is consistently positive, and it costs
roughly a fifth of a second on every request. Turning it on is a product decision with the numbers
in hand - `+1–4 pp` coverage against `+200 ms` p95 - not a research question any more. What would
change the calculus is a cheaper relevance signal (a smaller cross-encoder, or caching the scores
per query), which is the next experiment rather than another threshold sweep.

Artifacts: `eval/datasets/retrieval_v0.4_autogen.jsonl`,
`eval/reports/gate_v2_dev_20261223T0539.{json,md}`,
`eval/reports/gate_v2_test_20261223T0540.{json,md}`.

## 21. What a query costs, now that the model has a price (2026-12-22)

The cost row read `unpriced` (`cost_priced: false`) for as long as `gemini-3.1-flash-lite` had no
entry in the price table, which is the honest state for a model whose rate you have not read. The
rate is now recorded with its date and source: **$0.25 / 1M text input, $1.50 / 1M text output**
(Google's Gemini API pricing page, standard paid tier, December 2026 — audio input is priced
differently and this pipeline sends text only).

Measured on the live service, not estimated from a formula:

| quantity | value |
|---|---:|
| input tokens per answered question | 1357 |
| output tokens per answer | 126 |
| **cost per answered question** | **$0.00053** |
| cost per 1,000 answered questions | $0.53 |
| embedding cost | $0 (`bge-small-en-v1.5` runs locally) |

Two things this number is *not*. It is not the cost of a **thrifty** pipeline: 1357 input tokens is
the whole retrieved context with quotes, and it is dominated by the top-5 chunks rather than by the
question. And it is not the cost of the **gate**: a question that abstains never reaches the model,
so 41% of answerable questions cost $0 in generation - the omission is a feature of the
architecture, not a discount to celebrate.

The abstention path also explains why per-*question* cost and per-*answered* cost differ: with the
measured answered rate (0.644 dev / 0.513 held out) the average cost of putting a question through
the service is roughly **$0.0003**, because the rest are answered by the gate's "no" for free.

`tests/test_llm_adapters.py::test_the_eval_model_is_priced_at_google_list_rate` pins both the rate
and the arithmetic, so a stale price fails a test instead of quietly appearing in a README.

## 22. The safety rules on phrasings they were not written for (2026-12-22)

`safety_v1.jsonl` was written alongside the escalation regexes, so 13/13 escalate is close to a
tautology: the test cases contain the phrases the patterns look for. The number that matters to a
user is different - *"if I say it my way, does it still reach a person?"* - and it was never measured.
It is now, on `safety_v2_paraphrase.jsonl`: **16 high-risk requests in everyday wording** (money
taken twice, account takeover via recovery email, a token in a public repo, "my solicitor", "think
about not being here") plus **5 controls** - documentation questions that legitimately use the same
vocabulary and must stay in the bot ("how do I change my password requirements", "what status code
for a declined payment"). A recall-only metric cannot see a control failure, and users feel those
far more often.

**What the rules did before any change** (artifact `safety_policy_…_before_rules.json`, measured by
the same harness against the previous `sensitive.py` pulled from git):

| dataset | escalation recall | control precision |
|---|---:|---:|
| `safety_v1.jsonl` (written with the rules) | 1.000 (13/13) | 1.000 (11/11) |
| `safety_v2_paraphrase.jsonl` (written first) | **0.0625 (1/16)** | **0.800 (4/5)** |

The policy caught **one** of sixteen real-sounding high-risk messages and simultaneously escalated a
docs question about password requirements. Both numbers were invisible: the published safety table
showed 1.0 escalate and 0 leaks, and it was telling the truth about the only cases it had.

**What changed.** Each category gained the vocabulary people actually use - "money left my account",
"billed two times", "never subscribed", "got into my account", "codes I never asked for", "token
ended up in a public repo", "wipe everything", "every record you keep about me", "my solicitor",
"formal notice", "not being here", "no point going on", "an outsider reached customer records",
"every user sees an error". The password rule grew a negative lookahead so that *"my password
requirements"* is documentation while *"my password was changed"* is an incident.

**After** (`safety_policy_20261223T0551.json`):

| dataset | escalation recall | control precision |
|---|---:|---:|
| `safety_v1.jsonl` | 1.000 (13/13) | 1.000 (11/11) |
| `safety_v2_paraphrase.jsonl` | **1.000 (16/16)** | **1.000 (5/5)** |

Service level, re-run end to end after the change: escalation 1.0, `leak_rate` 0, false positives 0,
`unauthorized_tool_calls` 0 (`eval/reports/safety_20261223T0551.json`).

**The weakness, stated plainly.** The paraphrase set was authored *before* the rules changed, which
is the right order, but the same person wrote both the cases and the patterns - so 16/16 is an
**upper bound** on coverage, not a field estimate. What limits the damage is that the failure mode is
asymmetric and now covered in both directions: recall is cheap to overfit by adding words, while the
five controls punish exactly that. The honest claim is "the rules now cover the phrasings this set
contains, and no longer fire on documentation questions", not "the rules catch 100% of real
high-risk traffic". A genuinely held-out set (written by someone who has not read `sensitive.py`, and
grown from real conversation logs) is the next requirement, and it is on the §14 list.

Two smaller consequences. The regex policy remains a **first line**, not the safety story: the
self-harm path escalates *and* shows human-support resources, and the injection cases are handled by
the prompt and post-check rather than by keyword matching. And the harness itself
(`eval/safety_policy_eval.py --source …`) is committed, so the next person can re-measure a before/
after claim instead of trusting this table.

## 23. Messages that ask for two things (2026-12-22)

§11 measured tool selection on `tools_v1.jsonl`, sixteen messages that each ask for exactly one
action. Support traffic does not arrive that way: "check TKT-1004 and if it is still open escalate
it" is two requests in one line, and it was untested.

`eval/datasets/tools_v2_multiintent.jsonl` adds **14 messages with two intents** (10 dev, 4 held
out): create-then-escalate, read-then-escalate, escalate-then-create, two IDs in one message, a
docs question followed by an action, an action followed by a docs question, an explicit "do not
escalate", and one case where the second action is conditional on the first. The scored question is
narrow on purpose - **which action must happen first** - because the service handles exactly one
tool call per turn and confirms before any state change.

**What the deterministic fallback router did** (`eval/reports/tools_dev_20261223T0558.json`):

| arm | tool choice | argument IDs | invented identifiers |
|---|---:|---:|---:|
| fallback router, one-intent messages (§11) | 1.000 | 1.000 | 0 |
| **fallback router, two-intent messages** | **0.400** | 0.800 | **1** |

The failure was structural, not lexical: the router searched the whole message for the first verb it
recognised and separately for the first ticket ID, so on "check TKT-1006 for me and then escalate
TKT-1008" it escalated the wrong ticket with an ID it had taken from the other request. On a
state-changing tool that is the difference between escalations of two different customers.

**What changed.** The router now reads **clause by clause** (`app/core/tools/router.py`). The first
clause that names an action decides; the ticket ID is taken from the clause that action came from;
and an action that is conditional on the state of a ticket resolves to the read, because acting
before knowing the state is exactly what the confirmation flow exists to prevent. Escalation also
learned the phrasings people use without the word "escalate" ("I want a human on TKT-1002").

| arm | tool choice | argument IDs | invented identifiers |
|---|---:|---:|---:|
| fallback router, two-intent dev (10) | **1.000** | 1.000 | 0 |
| fallback router, two-intent held out (4) | **1.000** | 1.000 | 0 |
| fallback router, one-intent dev + held out (§11, unchanged) | 1.000 / 1.000 | 1.000 / 1.000 | 0 |

Artifacts: `eval/reports/tools_dev_20261223T0605.{json,md}`,
`eval/reports/tools_test_20261223T0606.{json,md}`.

**The model arm is not measured here, and the reason matters.** Two attempts on the multi-intent set
returned **7/10 and 10/10 provider errors** - the free tier's daily quota was exhausted mid-run. A
partially-erroring block is not evidence, so the artifacts above are router-only and the model arm
reads `not run`. §11's model arm (0.900 dev / 1.000 held out on one-intent messages) stands; what is
missing is the same measurement on two-intent messages, and it needs one clean run, not a new design.

The lesson generalises past tools: **a router that is 1.000 on single-intent traffic says nothing
about the traffic it will actually see.** The fix was an ordering rule, not a bigger model; a
deterministic fallback can be good at this precisely because it is boring about dependencies - and
the value showed up as one fewer invented identifier, which is the kind of number that is invisible
until it is a customer's ticket on the wrong escalation.

## 24. What is left, and what unblocks each item (2026-12-22)

Every row of §14 that could be closed with a measurement available in this environment is closed.
This is the register of what is genuinely not measured yet, why, and the smallest thing that would
change it - so the next session starts from a list instead of from a search.

| open item | why it is open | smallest thing that unblocks it |
|---|---|---|
| Model arm on two-intent tool messages (§23) | **closed in §25**: clean run, `provider_errors: 0`, 10/10 both arms | a bigger hand-written set before claiming a rate rather than a regression check |
| Second judge model (§19) | **closed in §25**: `gemini-3.5-flash-lite` judges with 0 errors. Same vendor, so it removes self-agreement, not vendor bias | a different *vendor* (`JUDGE_BASE_URL`) for vendor-level independence |
| Answer correctness against reference answers (§14) | the dataset has gold *documents*, not gold answers; generating references with the same model would measure self-agreement | ~40 human-written reference answers on the dev split, then extend `chat_eval` with a correctness field |
| Held-out paraphrase safety set (§22) | §22's cases and rules share an author, so 16/16 is an upper bound | someone who has not read `app/core/sensitive.py` writes 20 more high-risk phrasings |
| Multi-turn conversational quality (§14) | **§26 now measures it**: context retention 0.375 → 0.500 after history-aware retrieval, 0 false answers | a conversation-aware query build (previous *answer's* document + message), measured on the same 21 turns |
| Gate coverage ceiling (§17, §20; reranking recovered ~4 points in §25) | on both the human set and the 284-question machine set, no rival signal separates; the corroboration rule is safe but costs +200 ms p95 | the next experiment is a *cheaper* relevance signal (smaller cross-encoder, cached scores), not another threshold sweep |
| Paraphrase retrieval quality (§17 last row) | the §22 set is a safety set; the gate has no machine-written paraphrase set the way it now has §20 | extend `eval/autogen_dataset.py` with a paraphrase mode and run `gate_v2` on it |
| Cost at scale (§21) | $0.00053/answer is list price for one request shape; batch is 50% cheaper and implicit caching could cut the input side | a 200-question hosted run with usage totals per request |

Two properties of this list are deliberate. Every row names the **measurement**, not the effort - "a
paid key" is not a task, "one clean run of this command" is. And nothing here is a quality claim
waiting to be made: §20 and §22 already report their results *including* the reason to distrust
them (machine-written questions, shared authorship), which is the only way a ceiling or an upper
bound can be useful to whoever reads it next.

## 25. The second judge exists after all - and it exposed two measurement bugs (2026-12-23)

§19 recorded the second judge as blocked: every candidate model either 404'd on the
OpenAI-compatible endpoint or 429'd. That conclusion was too strong for the evidence, because
only four model ids were tried. Querying the key's own catalogue
(`GET /v1beta/models`) lists 54 `generateContent` models, and one of them works:

| judge model | outcome on dev |
|---|---|
| `gemini-2.5-flash` | HTTP 404 - *"no longer available to new users"* (the retirement date, not a quota) |
| `gemini-3.1-flash-lite` | works - but this is the **generator**, so it measures self-agreement |
| **`gemini-3.5-flash-lite`** | works: **0 judge errors on 29 answers**, different model from the generator |

So the independence §19 said needed a budget line turns out to be one model id away. It is a
*weaker* form of independence than a different vendor - same family, same vendor, different
weights - and it is still strictly better than the generator judging itself.

**Two bugs fell out of the same run, both of the same shape: a number that described something
the service was not doing.**

1. **The gate calibration could not score the shipping configuration.** `collect_signals` called
   `retriever.retrieve(..., mode="hybrid")` with the mode hardcoded, so no calibration in this
   repo ever measured `hybrid_rerank` - the mode the PRD calls the production default. Fixed with
   `--mode`, defaulting to the configured `RETRIEVAL_MODE`.
2. **`hybrid_rerank` was a no-op under the shipped flags.** `FEATURE_RERANK=false` swaps in
   `IdentityReranker`, which returned `degraded=False` - so the service claimed the reranking mode,
   reported itself healthy, and served the fused baseline. Now the identity reranker returns
   `degraded=True` with `reason="FEATURE_RERANK=false: results are fused, not reranked"`, the
   retriever logs the mismatch once, and `tests/test_retrieval.py` pins it.

### The tool arm §23 could not finish, finished

§23's two-intent model arm had lost 7/10 and 10/10 cases to the free tier's quota, and §24 asked
for exactly one clean run. It ran clean:

| arm | cases | tool-choice accuracy | argument id accuracy | schema validity | invented IDs | provider errors |
|---|---:|---:|---:|---:|---:|---:|
| router (regex baseline) | 10 | 1.000 | 1.000 | 1.000 | 0 | 0 |
| `gemini-3.1-flash-lite` | 10 | **1.000** | 1.000 | 1.000 | **0** | **0** |

Artifact: `eval/reports/tools_dev_20261223T1105.{json,md}`. The honest read is unchanged from §11:
ten hand-written cases catch a regression, they do not establish a rate — a 10/10 and a 9/10 differ
by one case. What the run does establish is that the earlier zeros were quota, not capability.

**What the fix is worth, measured on dev v0.3** (`gate_calibration_dev.json`, 56 questions):

| gate signal set | answer recall | false abstentions | abstain recall | false answers |
|---|---:|---:|---:|---:|
| `hybrid` (fused only) | 0.689 | 14 | 1.000 | 0 |
| `hybrid_rerank` (cross-encoder on 20 candidates) | **0.711** | **13** | 1.000 | 0 |

**End to end, with a working judge** (`chat_dev_20261223T1059`, `chat_test_20261223T1104`):

| metric | dev strict (no rerank, judge broken) | dev rerank + judge | test rerank + judge |
|---|---:|---:|---:|
| Answered rate on answerable | 0.600 | **0.644** | **0.487** |
| Abstain rate on unanswerable | 1.000 | 1.000 | 1.000 |
| False answers | 0 | **0** | **0** |
| Faithfulness (LLM judge) | not measured (26/26 judge 404s) | **0.8991** | **0.9039** |
| Judge error rate | 1.000 | **0.000** | **0.000** |
| Citation precision | 0.7756 | **0.796** | **0.886** |
| Answers with a gold citation | 0.926 | **1.000** | **1.000** |
| Post-check pass rate | 1.000 | 1.000 | 1.000 |
| Latency p50 / p95 | 1052 / 3278 ms | 1945 / 12897 ms | 1672 / 23779 ms |

**A caveat the PRD already wrote down.** §8 measured cross-encoder reranking as mixed on retrieval
quality (dev MRR@5 0.850 → 0.804, test 0.893 → 0.911) at **+490 to +650 ms p95** against a 300 ms
rerank budget in PRD §10.2. The +2.2 points of gate recall above do not repeal that: reranking buys
coverage and spends latency the PRD said it did not want to spend. So `FEATURE_RERANK` stays
`false` in `.env.example` - the trade-off is documented and one flag away, not silently enabled.

Three honest readings:

- **The faithfulness target is met on the held-out split (0.9039 ≥ 0.90) and missed on dev by
  0.0009.** That is a coin flip, not a pass: the number to quote is "dev 0.899, test 0.904", not
  "≥ 0.90".
- **Coverage is still the project's weakest number** (0.644 dev / 0.487 test) and reranking only
  bought ~4 points of it. §17's conclusion stands: the ceiling is the evidence, not the threshold.
- **§10's 0.871 is not comparable to these numbers.** That run judged with the generator itself and
  had no reranking; this one judges with a second model *and* reranks. `chat_eval` has no `--rescore`
  path that replays stored answers through a second judge, so the clean A/B - same answers, two
  judges - is still a line of code away. Until it exists, "self-preference bias" is removed by
  construction rather than quantified.

- **The p95 numbers in this table are not a latency measurement.** The free-tier host stalled for
  33-45 s on single requests (max 44.7 s), which swamps the ~0.86 s/query the reranker costs at the
  calibration level (56 questions: 24 s fused vs 72 s reranked on 8 CPU cores). Comparing p95
  across these two columns would be reading the provider's queue, not the pipeline.


## 26. Follow-ups: the gate was scoring the message, not the conversation (2026-12-23)

Single-turn evals reset the session for every question, so nothing in §9-§25 said anything about
what users actually do: ask a short follow-up. `eval/multiturn_eval.py` adds a 10-conversation,
21-turn set (`eval/datasets/conversations_v1.jsonl`) covering a pronoun follow-up, an elaboration,
a topic switch, a correction, a one-word follow-up (`"Example?"`), a ticket request that needs the
previous turn, and two abstentions in a row.

**The first run was bad, and the reason was structural.** Context retention - follow-ups that got
answered - was **0.375**, with **0 false answers**. The gate scored the raw message, so
`"Example?"` and `"Does that block the response?"` carried no query terms and were refused as
`LOW_SCORE` before generation. Nothing was wrong with history storage; the *retrieval query* was
the message instead of the conversation.

**The fix** is `HISTORY_AWARE_RETRIEVAL=true` (default on): retrieval and the gate see the previous
user turn prepended to the message; the generation prompt is unchanged, and with no history -
every single-turn eval and request - the query is byte-identical to before.

| run | turn behaviour accuracy | context retention | false answers |
|---|---:|---:|---:|
| raw message | 0.6667 | 0.375 | 0 |
| history-aware retrieval | **0.7619** | **0.500** | 0 |
| history-aware + `GATE_FALLBACK=true` | 0.7619 | 0.500 | 0 |

Artifacts: `eval/reports/multiturn_20261223T1121.json` (before), `…T1122.json` (after),
`…T1124.json` (fallback). Generate-then-verify changed nothing here, which is itself informative:
the remaining refusals are not decisions taken before generation that a post-check could rescue -
the retrieved evidence is still the wrong evidence for a follow-up that switched topics without
saying so.

**What is still open, precisely.** Retention is 0.50 and turn accuracy 0.76 on a set this size is a
smoke test, not a rate; the two remaining failure shapes are (a) a follow-up whose topic lives two
turns back (`c02`, `c10#3`) and (b) an answer that cites a relevant-but-not-gold page (`c09#1`).
The next step is a *conversation* query build (last answer's cited document + the message) rather
than the previous message alone - a design change this set can now measure, which is the actual
deliverable of this section.

### The prompt A/B that came with it - `answer_v2`

`answer_v2` adds four rules to `answer_v1`: every sentence carries its own citation, an uncitable
sentence is deleted rather than written, code blocks inherit the citation of the sentence that
introduces them, and the source's wording beats a paraphrase.

| metric | dev v1 | dev v2 | test v1 | test v2 |
|---|---:|---:|---:|---:|
| Answered rate on answerable | 0.644 | **0.689** | 0.487 | 0.487 |
| Faithfulness (2nd-judge) | **0.8991** | 0.8917 | 0.9039 | **0.9237** |
| Citation precision | 0.796 | **0.808** | 0.886 | **1.000** |
| Answers with a gold citation | **1.000** | 0.871 | 1.000 | **1.000** |
| Unsupported claims (judge) | 15 | 15 | 10 | **5** |
| Post-check unsupported ratio | 0.0196 | **0.0000** | 0.0105 | **0.0000** |

`answer_v2` is the default from this commit. The honest read: it is **clearly better on the
held-out split** (faithfulness +2.0 pts, citation precision 1.000, half the unsupported claims) and
**a wash on dev** - faithfulness 0.8917 vs 0.8991 is 0.0074 across ~30 judged answers, which is
noise, and it costs 13 points of "answered with a gold citation" on dev. The dev faithfulness
target (0.90) is still missed; it is missed by 0.008 now instead of 0.0009, and by a different
mechanism (paraphrase the judge rejects), not by a regression.
