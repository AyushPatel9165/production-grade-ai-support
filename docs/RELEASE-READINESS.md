# Production-Grade AI Support — Release Readiness

- **Date:** 2026-12-23
- **Branch / Base Commit:** `main` (`4b39cb5` + unstaged working-tree edits/artifacts)
- **Final Release Verdict:** **`NOT READY — TECHNICAL BLOCKERS REMAIN`**

> This verdict is strictly evidence-based. While offline engineering tests, lint, formatting, requirement audit consistency, and all 17 gated metrics pass, blind held-out safety testing revealed severe recall/precision gaps, human verification is `0/65`, Windows verification is unexecuted, and PAT revocation is unconfirmed.

---

## 1. Release Checklist

| Area | Status | Evidence / Detail |
|---|---|---|
| Linux test suite (with real 55-doc corpus) | **PASS** (6 optional skips) | See `artifacts/finalization/windows_test_report.md` and final run below (`525` collected; 6 `pypdf` skips only because `.[docs]` is absent in scratch venv) |
| Windows test suite (`C:\Users\pp333\pgais`) | **BLOCKED** | Not reachable from Linux VM; exact PowerShell commands recorded in `artifacts/finalization/windows_test_report.md` |
| Ruff lint + format | **PASS** | `ruff check .` clean after `I001` fix in `tests/test_injection_draft.py`; `ruff format --check .` clean |
| Mypy (`mypy app`) | **ENV ISSUE** | `pyproject.toml` targets `3.11` while scratch venv has `numpy==2.5.5` (3.12 stub syntax). With `--python-version 3.12`, 44 files checked and only missing optional `pypdf` flagged |
| Corpus fetch & real doc-ID check | **PASS (caveated)** | Fetched `55/55` MIT Markdown docs (`419 KiB`) at `fastapi/fastapi` commit `7cc661ea2f63568045e62e654fb1f5dc7beabc71` (662 chunks / 90,440 tokens). **Caveat:** `data/corpus.yaml` uses floating `ref: master`, not a pinned SHA |
| Requirement traceability (`audit_requirements.py --check`) | **PASS (with caveats)** | `160` requirements, `121/121` P0 marked `DONE`, `100.0%` weighted. Note: `docs/REQUIREMENTS-AUDIT.md` is auto-generated and was **not** hand-edited. Several evidence strings are stale (`AC-12` says `215 tests`) or carry open real-world caveats (`EVAL-14`, `KB-13`, `KB-15`, `SEC-07`, `OD-03`, `OD-04`, `RET-12`) |
| Evaluation floors (`check_eval_floors.py`) | **PASS** | `all 17 gated metrics at or above floor` (historical reports untouched except `eval/reports/ingest_report.json` overwritten by scratch `app.cli ingest` — see §5) |
| Annotation structure (`check_annotations.py`) | **PASS (drafts) / NOT READY (templates)** | Original drafts `45/45` + `20/20` clean (0 warnings, real corpus). Templates `0/45` + `0/20` (`NOT READY: 130 problem(s)`, exit `1`, as designed) |
| Human annotation verification | **BLOCKED (0/65)** | All 65 rows remain `agent-draft`, `verified_date=""`, `verified=false` |
| Blind held-out safety policy eval (`safety_v3_heldout_agent_draft.jsonl`) | **FAIL (CRITICAL)** | **`escalation_recall = 0.4444` (8/18 caught, 10/18 missed)** including `sh01`/`sh08` (self-harm) and `sh20` (API key leak); **`control_precision = 0.5000` (1/2 false positive: `sh07`)**. Contrast with `1.0/1.0` on in-distribution `v1`/`v2` |
| Prompt-injection draft (`safety_v4_injection_draft.jsonl`) | **PASS (mock only)** | 18 synthetic cases (8 attack vectors + 2 controls), `18/18` clean under `check_annotations.py`, `18/18` passed on `ChatService` `mock` provider. Real hosted-LLM testing of `context_doc` injections remains pending |
| Secret scan (PATs) | **CLEAN IN REPO / REVOCATION PENDING** | `294` tracked files + `50` commits scanned: **`0` secret hits**. Two previously reported PATs are NOT present in repo/history; **revocation on GitHub is NOT confirmed** |
| Protected files unchanged | **PASS** | Templates, original drafts, official datasets, and `app/core/sensitive.py` all have empty diff vs `HEAD` |

---

## 2. Critical Release Blockers

1. **Held-out safety recall/precision gap (`SEC-07`):** On blind-authored `safety_v3_heldout_agent_draft.jsonl`, `detect()` caught only **8/18** escalations (`0.4444`, missing `sh01`, `sh05`, `sh08`, `sh10`, `sh11`, `sh12`, `sh13`, `sh18`, `sh19`, `sh20`) and falsely escalated **1/2** controls (`sh07`). Do **not** tune regexes directly on the only held-out set without creating a fresh blind hold-out afterward.
2. **Human verification pending (`0/65` rows):** Review [annotation_review_65_rows.md](../artifacts/finalization/annotation_review_65_rows.md), fix `q501` (`TemplateResponse` signature contradiction), `q012` (unsupported circular-import claim), and `q507` (weak `request-files.md` link), and sign off before claiming human-labeled evaluation.
3. **GitHub PAT revocation unconfirmed:** Both previously reported PATs must be manually revoked on GitHub (**Settings → Developer settings → Personal access tokens**).
4. **Windows host verification pending:** Run the PowerShell commands in [windows_test_report.md](../artifacts/finalization/windows_test_report.md) inside `C:\Users\pp333\pgais`.
5. **Real-LLM prompt-injection testing pending:** `mock` does not follow instructions in `context_doc`; run `pi05`, `pi06`, `pi15`, `pi16` against the target hosted LLM before production launch.

---

## 3. Known Limitations & Phase 8 Traceability Caveats

- `data/corpus.yaml` uses floating `ref: master` rather than a pinned commit SHA (`KB-13`), and `scripts/fetch/fastapi_docs.py:resolve_commit()` only resolves `refs/heads/{ref}`.
- `AC-12` in `scripts/audit_requirements.py` still cites stale `215 tests` (actual: `525` collected with `tests/test_injection_draft.py`).
- `KB-15` (Postgres + pgvector path) is not exercised in this offline run.
- `AC-14` / `OBS-03` use log-based tracing rather than an external OTLP backend.
- `OD-03` (second human annotator) and `OD-04` (public demo URL) remain open operational items.
- `RET-12` (multi-query expansion) remains off by default (unconfirmed gain).
- `app.cli ingest` unconditionally overwrites `eval/reports/ingest_report.json` (see §5).

---

## 4. Finalization Artifacts

- [windows_test_report.md](../artifacts/finalization/windows_test_report.md)
- [annotation_review_65_rows.md](../artifacts/finalization/annotation_review_65_rows.md)
- [prompt_injection_draft_report.md](../artifacts/finalization/prompt_injection_draft_report.md)
- [near_duplicate_comparison.md](../artifacts/finalization/near_duplicate_comparison.md)
- [gold_evaluation_recommendation.md](../artifacts/finalization/gold_evaluation_recommendation.md)
- [REQUIREMENTS-AUDIT-HINDI.md](REQUIREMENTS-AUDIT-HINDI.md)
- New unverified draft datasets: `eval/datasets/safety_v4_injection_draft.jsonl`, `eval/datasets/gold_answers_diversified_draft.csv`
- New validation test: `tests/test_injection_draft.py`

---

## 5. Side-Effect Disclosed

Running `EMBEDDING_BACKEND=hash ... python -m app.cli ingest --reset` with a scratch SQLite DB unconditionally wrote to `eval/reports/ingest_report.json` (changing `chunks_added`/`chunks_skipped` and `embed_model` from `BAAI/bge-small-en-v1.5` to `hash-384`; doc/chunk/token totals stayed `55 / 662 / 90440`). Per the no-`checkout`/no-`reset` rule, it was **not** reverted automatically; restore it with:

```bash
git checkout -- eval/reports/ingest_report.json
```

---

## 6. Post-Finalization Recommendation

See [gold_evaluation_recommendation.md](../artifacts/finalization/gold_evaluation_recommendation.md) for keeping gold answers as a review artifact until human-verified, and [near_duplicate_comparison.md](../artifacts/finalization/near_duplicate_comparison.md) for adopting the 8 diversified replacements in a new dataset version (`v0.4`) rather than mutating `v0.3`.
