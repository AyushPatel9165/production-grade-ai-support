# Retrieval evaluation - v0.1 (test split)

- run id: `test_20261222T074346Z`
- dataset sha256: `59bf704df8556b7e`
- git: `db9f720`
- store: `sqlite`, embeddings: `BAAI/bge-small-en-v1.5`
- questions scored: 34 answerable of 38

| metric | dense | hybrid | hybrid_rerank |
|---|---:|---:|---:|
| Recall@5 | 1.0 | 1.0 | 1.0 |
| Recall@10 | 1.0 | 1.0 | 1.0 |
| MRR@5 | 0.9643 | 0.8929 | 0.9107 |
| nDCG@5 | 0.9061 | 0.8736 | 0.8743 |
| latency p50 (ms) | 18.1 | 21.4 | 491.0 |
| latency p95 (ms) | 23.6 | 54.4 | 697.4 |
| questions with no relevant hit in top-10 | 0 | 0 | 0 |

## Biggest misses (hybrid_rerank)

None - every scored question had a relevant chunk in the top 10.
