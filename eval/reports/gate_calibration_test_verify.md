# Gate calibration - test split

- dataset: `retrieval_v0.2.jsonl`, 25 questions (14 answerable, 11 unanswerable)
- mean top-1 cross-encoder relevance: answerable **3.28**, unanswerable **-7.37**
- thresholds: relevance_min **0.0**, coverage_min **0.0**, margin_min **0.0**
- balanced accuracy **0.9643** (answer recall 0.9286, abstain recall 1.0)
- false abstentions 1, false answers 0
- selection: max balanced accuracy subject to false_answers <= budget (budget 1), reported cost **0** at w=3.0

| relevance_min | coverage_min | margin_min | cost | balanced acc | answer recall | abstain recall | false abstain | false answer |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 0.0 | 0.0 | 0 | 0.9643 | 0.9286 | 1.0 | 1 | 0 |
