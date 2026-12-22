# Query expansion ablation (RET-12) - test split

Generated 2026-12-22T18:34:22.040535+00:00 · 39 questions · hybrid retrieval, depth 10

Method: pseudo-relevance feedback (RM3-lite) + reciprocal rank fusion, 3 feedback chunks, 6 terms, **0 LLM calls**.

| metric | hybrid | hybrid + expansion | delta |
|---|---:|---:|---:|
| recall@5 | 1.0000 | 1.0000 | +0.0000 |
| mrr@5 | 0.8598 | 0.8919 | +0.0321 |
| ndcg@5 | 0.8497 | 0.8738 | +0.0241 |
| recall@10 | 1.0000 | 1.0000 | +0.0000 |
| mrr@10 | 0.8598 | 0.8919 | +0.0321 |
| ndcg@10 | 0.8549 | 0.8738 | +0.0189 |
| latency p95 (ms) | 54.0 | 54.1 | +0.1 |

Caveats:

- dev decides whether the flag goes on; test is a confirmation, not a knob
- 39 answerable questions: a ~1-point difference is inside the interval
- only the hybrid arm is measured; expansion x reranker is untested
