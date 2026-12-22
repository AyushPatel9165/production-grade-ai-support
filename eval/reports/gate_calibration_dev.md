# Gate calibration - dev split

- dataset: `retrieval_v0.3.jsonl`, 56 questions (45 answerable, 11 unanswerable)
- mean top-1 cross-encoder relevance: answerable **1.817**, unanswerable **-6.747**
- thresholds: relevance_min **0.0**, coverage_min **0.0**, margin_min **0.25**
- balanced accuracy **0.8444** (answer recall 0.6889, abstain recall 1.0)
- false abstentions 14, false answers 0
- selection: highest 5th percentile of bootstrap balanced accuracy (seeded, 2000 iterations) among pre-registered candidates; the point estimate is reported but not selected on

| candidate | relevance_min | coverage_min | margin_min | balanced acc | p05 | answer recall | abstain recall | false abstain | false answer |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| strict (relevance 0.0, margin 0.25) | 0.0 | 0.0 | 0.25 | 0.8444 | 0.7875 | 0.6889 | 1.0 | 14 | 0 |
| strict+coverage (0.0, 0.2, 0.3) | 0.0 | 0.2 | 0.3 | 0.8444 | 0.7875 | 0.6889 | 1.0 | 14 | 0 |
| fitted (relevance fitted on dev, margin rule on) | -3.97 | 0.0 | 0.25 | 0.8657 | 0.7696 | 0.8222 | 0.9091 | 8 | 1 |
| plain (relevance 0.0, no margin, no coverage floor) | 0.0 | 0.0 | 0.0 | 0.8323 | 0.7396 | 0.7556 | 0.9091 | 11 | 1 |
| lenient (-2.0, no margin) | -2.0 | 0.0 | 0.0 | 0.8313 | 0.7121 | 0.8444 | 0.8182 | 7 | 2 |
