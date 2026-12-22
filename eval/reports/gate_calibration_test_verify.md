# Gate calibration - test split

- dataset: `retrieval_v0.3.jsonl`, 54 questions (39 answerable, 15 unanswerable)
- mean top-1 cross-encoder relevance: answerable **0.808**, unanswerable **-7.547**
- thresholds: relevance_min **0.0**, coverage_min **0.0**, margin_min **0.25**
- balanced accuracy **0.7949** (answer recall 0.5897, abstain recall 1.0)
- false abstentions 16, false answers 0
- selection: highest 5th percentile of bootstrap balanced accuracy (seeded, 2000 iterations) among pre-registered candidates; the point estimate is reported but not selected on

| candidate | relevance_min | coverage_min | margin_min | balanced acc | p05 | answer recall | abstain recall | false abstain | false answer |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| - | 0.0 | 0.0 | 0.25 | 0.7949 | - | 0.5897 | 1.0 | 16 | 0 |
