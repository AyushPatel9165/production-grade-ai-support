# Chunk-size / k ablation (dev split, hybrid)

Generated 2026-12-22T15:55:34.008101+00:00 · dataset `retrieval_v0.3.jsonl` · 45 questions

| chunk target | chunks | recall@3 | recall@5 | recall@8 | ndcg@3 | ndcg@5 | ndcg@8 | ingest (s) | p95 (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 256 | 721 | 0.8667 | 0.9111 | 1.0000 | 0.8220 | 0.8642 | 0.8677 | 114 | 58.0 |
| 400 | 662 | 0.8667 | 0.9111 | 1.0000 | 0.8189 | 0.8630 | 0.8665 | 118 | 52.5 |
| 1024 | 632 | 0.8667 | 0.9111 | 1.0000 | 0.8107 | 0.8548 | 0.8583 | 119 | 54.8 |

Caveats:

- each arm re-indexes the corpus from scratch into its own SQLite file
- chunk size and k are swept independently; their interaction is not modelled
- one split only - the test split is not read here, so no tuning against it
