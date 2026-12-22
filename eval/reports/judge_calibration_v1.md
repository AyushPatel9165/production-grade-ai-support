# Judge calibration vs human labels (gemini-3.1-flash-lite)

40 claims sampled from the dev split, labelled blind.

| metric | value |
|---|---:|
| raw agreement | 0.9000 |
| Cohen's kappa | 0.8020 |
| unsupported-claim recall | 1.0 |
| unsupported-claim precision | 0.8182 |

| | judge: unsupported | judge: supported |
|---|---:|---:|
| human: unsupported | 18 | 0 |
| human: supported | 4 | 18 |

## Disagreements

- `q009-c007` — judge called it unsupported. Claim: *When a frontend communicates with a backend in a different origin, the browser sends an `OPTIONS` request to the backend [2, 3].* (judge said: Source 3 is missing.)
- `q605-c069` — judge called it unsupported. Claim: *Use the following structure, adjusting paths if your application is a single file* (judge said: Source 4 is not provided in the input.)
- `q409-c036` — judge called it unsupported. Claim: *You can use convenience variables from `fastapi.status` to avoid memorizing the numeric codes* (judge said: Source 3 does not mention convenience variables.)
- `q421-c038` — judge called it unsupported. Claim: *If `bump-pydantic` does not work, you can perform a gradual migration by upgrading to Pydantic v2 and using `pydantic.v1` models within your app* (judge said: Source 2 is missing.)

## Limitations

- single annotator (OD-03: second annotator unavailable, limitation documented in PRD §26)
- Same model family generates and judges; self-preference inflates agreement.
