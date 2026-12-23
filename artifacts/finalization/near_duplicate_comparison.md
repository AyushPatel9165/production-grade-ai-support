# Near-Duplicate Question Diversification Comparison

- **Date:** 2026-12-23
- **Original Draft (preserved untouched):** `eval/annotations/gold_answers_agent_draft.csv` (45 rows, 36 unique docs)
- **Revised Draft (new):** `eval/datasets/gold_answers_diversified_draft.csv` (45 rows, **42 unique docs** — **+6 newly covered corpus pages** with zero `test`-split overlap!)
- **All rows remain:** `annotator=agent-draft`, `verified_date=""` (pending human approval).

## The 8 Near-Duplicate Pairs Identified in Audit

| Pair | Original Duplicate Question (kept row vs replaced row) | Duplicate Intent? | Replacement Doc (`in_dev`/`in_test` prior to change) | Replacement Question (in revised draft) |
|---|---|---|---|---|
| `q002` / **`q409`** | Both ask how to return HTTP 201 when creating a resource (`response-status-code.md`). | **Yes** | `advanced/additional-status-codes.md` (`False` / `False`) | How can one endpoint return 200 when updating an existing item and 201 when creating a new one? |
| `q010` / **`q415`** | Both ask how to serve static assets/CSS (`static-files.md`). | **Yes** | `advanced/dataclasses.md` (`False` / `False`) | Can I use Python standard-library dataclasses instead of Pydantic models for FastAPI requests and responses? |
| `q011` / **`q403`** | Both ask how to run a function after returning the response (`background-tasks.md`; `q403` template also had false "decorator" premise). | **Yes** | `how-to/extending-openapi.md` (`False` / `False`) | How do I customize or modify the generated OpenAPI schema for a FastAPI app? |
| `q009` / **`q413`** | Both ask how to enable browser cross-origin requests (`cors.md`). | **Yes** | `tutorial/body.md` (`False` / `False`) | Which HTTP methods should I use to send a Pydantic request body, and why is GET discouraged? |
| `q015` / **`q425`** | Both ask how to mount a second FastAPI app under a URL prefix (`sub-applications.md`). | **Yes** | `tutorial/security/index.md` (`False` / `False`) | How does OAuth2 differ from OAuth 1 regarding transport encryption in FastAPI security docs? |
| `q017` / **`q607`** | Both ask how to add a custom response header (`response-headers.md`). | **Yes** | `how-to/general.md` (`False` / `False`) | Where do FastAPI's general how-to recipes point you for fast JSON serialization and converting data to JSON-compatible form? |
| `q014` / **`q605`** | Both ask how to containerize the app with Docker (`deployment/docker.md`). | **Yes** | `deployment/docker.md` (distinct Docker layer-cache section L280–310) | Why does the recommended FastAPI Dockerfile copy `requirements.txt` before copying the application code? |
| `q019` / **`q603`** | Both ask how to split routes into multiple files with `APIRouter` (`bigger-applications.md`). | **Yes** | `tutorial/bigger-applications.md` (distinct `pyproject.toml` `entrypoint` & multi-prefix section L467–525) | How do you configure the FastAPI CLI entrypoint in `pyproject.toml` and expose one router under two prefixes? |

## Comparison Summary

| Metric | Original Draft | Diversified Draft | Delta |
|---|---:|---:|---:|
| Total rows | 45 | 45 | 0 |
| Exact/near-duplicate pairs | 8 | **0** | **-8** |
| Unique corpus docs covered (out of 55) | 36 | **42** | **+6** |
| Uncovered corpus docs introduced that belong to `test` split | — | **0** | **No test-split leakage** |
| Validator (`check_annotations.py` vs real 55-doc corpus) | `45/45 clean`, 0 warnings | **`45/45 clean`, 0 warnings** | Preserved |
| Human verified rows | 0/45 | 0/45 | Pending sign-off |

> Note: `eval/datasets/retrieval_v0.3.jsonl` was **not** modified, so historical baseline vs improved retrieval numbers remain comparable and uncontaminated. If approved, these 8 replacements should be adopted in a **new dataset version** (e.g., `retrieval_v0.4` / `gold_answers_v2.csv`) rather than overwriting `v0.3`.
