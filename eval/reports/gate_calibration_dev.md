# Gate calibration - dev split

- dataset: `retrieval_v0.2.jsonl`, 27 questions (20 answerable, 7 unanswerable)
- mean top-1 cross-encoder relevance: answerable **3.002**, unanswerable **-5.429**
- thresholds: relevance_min **0.0**, coverage_min **0.0**, margin_min **0.0**
- balanced accuracy **0.8536** (answer recall 0.85, abstain recall 0.8571)
- false abstentions 3, false answers 1
- selection: max balanced accuracy subject to false_answers <= budget (budget 1), reported cost **0.5786** at w=3.0

| relevance_min | coverage_min | margin_min | cost | balanced acc | answer recall | abstain recall | false abstain | false answer |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 0.0 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 0.0 | 0.2 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 0.0 | 0.3 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| -1.0 | 0.0 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| -1.0 | 0.2 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| -1.0 | 0.3 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 1.0 | 0.0 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 1.0 | 0.2 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 1.0 | 0.3 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
| 1.1 | 0.0 | 0.0 | 0.5786 | 0.8536 | 0.85 | 0.8571 | 3 | 1 |
