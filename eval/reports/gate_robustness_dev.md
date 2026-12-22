# Gate robustness - dev split (bootstrap, n=56)

| candidate | relevance | coverage | margin | balanced acc | p05 | p50 | p95 | ans R | abst R | FA | FW |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| strict (relevance 0.0, margin 0.25) | 0.0 | 0.0 | 0.25 | 0.8444 | 0.7875 | 0.8462 | 0.9022 | 0.6889 | 1.0 | 14 | 0 |
| strict+coverage (0.0, 0.2, 0.3) | 0.0 | 0.2 | 0.3 | 0.8444 | 0.7875 | 0.8462 | 0.9022 | 0.6889 | 1.0 | 14 | 0 |
| fitted (relevance fitted on dev, margin rule on) | -3.97 | 0.0 | 0.25 | 0.8657 | 0.7696 | 0.87 | 0.9437 | 0.8222 | 0.9091 | 8 | 1 |
| plain (relevance 0.0, no margin, no coverage floor) | 0.0 | 0.0 | 0.0 | 0.8323 | 0.7396 | 0.8413 | 0.9184 | 0.7556 | 0.9091 | 11 | 1 |
| lenient (-2.0, no margin) | -2.0 | 0.0 | 0.0 | 0.8313 | 0.7121 | 0.839 | 0.9375 | 0.8444 | 0.8182 | 7 | 2 |
