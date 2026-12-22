# Query expansion ablation (RET-12) - dev split

Generated 2026-12-22T18:34:17.535449+00:00 · 45 questions · hybrid retrieval, depth 10

Method: pseudo-relevance feedback (RM3-lite) + reciprocal rank fusion, 3 feedback chunks, 6 terms, **0 LLM calls**.

| metric | hybrid | hybrid + expansion | delta |
|---|---:|---:|---:|
| recall@5 | 0.9111 | 0.9778 | +0.0667 |
| mrr@5 | 0.8000 | 0.8267 | +0.0267 |
| ndcg@5 | 0.8630 | 0.8415 | -0.0215 |
| recall@10 | 1.0000 | 1.0000 | +0.0000 |
| mrr@10 | 0.8143 | 0.8304 | +0.0161 |
| ndcg@10 | 0.8665 | 0.8621 | -0.0044 |
| latency p95 (ms) | 50.4 | 52.5 | +2.1 |

**Verdict (dev):** recall@5 +0.0667 but nDCG@5 -0.0215 - not enabled: the answering context is the top 5 chunks, where ranking quality regresses

Caveats:

- dev decides whether the flag goes on; test is a confirmation, not a knob
- 45 answerable questions: a ~1-point difference is inside the interval
- only the hybrid arm is measured; expansion x reranker is untested
