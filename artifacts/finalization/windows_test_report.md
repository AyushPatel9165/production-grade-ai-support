# Windows Test Execution Report

- **Date:** 2026-12-23
- **Windows Host Path Requested:** `C:\Users\pp333\pgais`
- **Current Environment:** Linux VM (Ubuntu 24.04, Python 3.12.16)
- **Windows Execution Status:** **BLOCKED (not reachable from this Linux environment)**

> No Windows test results were fabricated. Only the Linux suite below was executed in this environment.

## Linux Verification Run (Real 55-Doc Corpus Fetched)

Corpus fetched via `python scripts/fetch/fastapi_docs.py --manifest data/corpus.yaml --out data/raw`:
- Set: `fastapi-docs-en` (`55/55` docs, `419 KiB`)
- Resolved upstream commit: `7cc661ea2f63568045e62e654fb1f5dc7beabc71` (`ref: master`)
- Local scratch ingest (`hash-384`): `55/55` docs, `662` chunks, `90,440` tokens (matches `eval/reports/ingest_report.json` counts)

| Run | Environment | Collected | Passed | Failed | Skipped | Errors | Notes |
|---|---|---:|---:|---:|---:|---:|---|
| Pre-fetch full suite | Linux, no `data/raw`, no `pypdf` | 522 | 512 | 0 | 10 | 0 | 4 skips = missing corpus; 6 skips = missing optional `pypdf` |
| Targeted corpus + secrets tests (post-fetch) | Linux, `data/raw` fetched | 51 | 51 | 0 | 0 | 0 | `test_annotations.py` (19), `test_prd_endpoints.py` (9), `test_secrets_hygiene.py` (23) |
| Final full suite (post-new tests) | See final section of `docs/RELEASE-READINESS.md` | 525 | — | — | — | — | Includes 3 new tests in `tests/test_injection_draft.py` |

## Commands to Execute on Windows (`C:\Users\pp333\pgais`)

Run in PowerShell and save output before release sign-off:

```powershell
cd C:\Users\pp333\pgais
git rev-parse --short HEAD
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe scripts\fetch\fastapi_docs.py --manifest data\corpus.yaml --out data\raw
.\.venv\Scripts\python.exe -m pytest -rs --tb=short
.\.venv\Scripts\python.exe scripts\check_annotations.py
.\.venv\Scripts\python.exe scripts\check_annotations.py --gold eval\annotations\gold_answers_agent_draft.csv --safety eval\datasets\safety_v3_heldout_agent_draft.jsonl
.\.venv\Scripts\python.exe scripts\audit_requirements.py --check
.\.venv\Scripts\python.exe scripts\check_eval_floors.py
```

Expected on Windows (with `data/raw` present and `.[dev,docs]` installed): **0 failed, 0 errors, 0 skipped**.
