# Retrieval evaluation - v0.3 (test split)

- run id: `test_20261222T094243Z`
- dataset sha256: `fc13b4ac69351a36`
- git: `unknown`
- store: `sqlite`, embeddings: `BAAI/bge-small-en-v1.5`
- questions scored: 39 answerable of 54 in this split (dataset: 110 questions)

| metric | dense | hybrid | hybrid_rerank |
|---|---:|---:|---:|
| Recall@5 | 0.9487 | 1.0 | 0.9744 |
| Recall@10 | 0.9744 | 1.0 | 1.0 |
| MRR@5 | 0.8846 | 0.8739 | 0.8291 |
| nDCG@5 | 0.8511 | 0.8497 | 0.8115 |
| latency p50 (ms) | 24.0 | 28.5 | 656.9 |
| latency p95 (ms) | 29.9 | 33.4 | 857.4 |
| questions with no relevant hit in top-10 | 1 | 0 | 0 |

## Biggest misses (hybrid_rerank)

None - every scored question had a relevant chunk in the top 10.
