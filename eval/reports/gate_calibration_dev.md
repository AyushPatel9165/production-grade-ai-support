# Gate calibration - dev split

- dataset: `retrieval_v0.3.jsonl`, 56 questions (45 answerable, 11 unanswerable)
- mean top-1 cross-encoder relevance: answerable **2.257**, unanswerable **-6.164**
- thresholds: relevance_min **0.0**, coverage_min **0.0**, margin_min **0.25**
- balanced accuracy **0.8556** (answer recall 0.7111, abstain recall 1.0)
- false abstentions 13, false answers 0
- selection: highest 5th percentile of bootstrap balanced accuracy (seeded, 2000 iterations) among pre-registered candidates; the point estimate is reported but not selected on

| candidate | relevance_min | coverage_min | margin_min | balanced acc | p05 | answer recall | abstain recall | false abstain | false answer |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| strict (relevance 0.0, margin 0.25) | 0.0 | 0.0 | 0.25 | 0.8556 | 0.8 | 0.7111 | 1.0 | 13 | 0 |
| strict+coverage (0.0, 0.2, 0.3) | 0.0 | 0.2 | 0.3 | 0.8556 | 0.8 | 0.7111 | 1.0 | 13 | 0 |
| fitted (relevance fitted on dev, margin rule on) | -3.44 | 0.0 | 0.25 | 0.8768 | 0.7804 | 0.8444 | 0.9091 | 7 | 1 |
| plain (relevance 0.0, no margin, no coverage floor) | 0.0 | 0.0 | 0.0 | 0.8434 | 0.7506 | 0.7778 | 0.9091 | 10 | 1 |
| lenient (-2.0, no margin) | -2.0 | 0.0 | 0.0 | 0.8535 | 0.7347 | 0.8889 | 0.8182 | 5 | 2 |
