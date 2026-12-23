# production-grade-ai-support — final readiness audit

Auditor: local agent (read-only pass) · Date: **2026-12-23** · Repository state audited:
`f2d7fb9` (= `origin/main`) · Host: Linux sandbox; the Windows working copy was **not** reachable
from here, which is recorded as BLOCKED in §4 rather than assumed.

Method: nothing was taken on trust from earlier turns. Every row below was re-executed in this
session, and the command is quoted so it can be reproduced. No token value appears anywhere in
this report; scans report **counts and file paths only**.

Operations performed: reads, greps, `git status`/`git diff`/`git log`, test and script runs.
Operations **not** performed: commit, push, stage, delete, template edits, flag edits, token
revocation, credential access, any change to application code or evaluation logic.

---

## 1. Checklist

| # | Task | Evidence / command executed | Actual result | Status | Remaining action | Human confirmation? |
|---|---|---|---|---|---|---|
| 1 | Repository state | `git rev-parse --short HEAD` · `git rev-parse --short origin/main` | `f2d7fb9` / `f2d7fb9` — 0 ahead, 0 behind | **PASS** | none | no |
| 1b | Working tree | `git status --short` · `git --no-pager diff --stat` · `git diff --cached --stat` | 1 untracked file (`eval/annotations/INDEPENDENT_ANNOTATION_AUDIT.md`); **0** modified; **0** staged | **PASS** | decide whether the audit report should be committed (see §5) | yes |
| 2 | Unintended / missing files | `git ls-files \| wc -l` · `git ls-files --deleted \| wc -l` · `git ls-files --others --exclude-standard` | 291 tracked (unchanged), **0 deleted**, **1 untracked** (the audit report, expected) | **PASS** | none | no |
| 2b | Ignored-but-present data | `git status --ignored --short` | `.env`, `data/`, `__pycache__`, caches present and correctly ignored — none tracked | **PASS** | none | no |
| 3 | Annotation validator, **actual template paths** | `python scripts/check_annotations.py` (defaults are the two templates) | `0/45 rows complete`, `0/20 rows complete`, **`NOT READY: 87 problem(s)`**, exit **1** | **PASS (as designed)** | the templates are meant to be empty; a human must fill them (§5) | yes |
| 3b | Validator, agent-draft files | `python scripts/check_annotations.py --gold …gold_answers_agent_draft.csv --safety …safety_v3_heldout_agent_draft.jsonl` | `45/45`, `20/20`, **`READY`**, exit 0; `[annotations] 55 document ids available in the index` | **PASS** | rows still need human review (drafts are `agent-draft`, unverified) | yes |
| 3c | Validator behaviour without a corpus | fresh clone → same command | `WARNING: no index and no corpus - document id checks are SKIPPED` … **`READY`**, exit 0 | **FAIL (validator weakness)** | V1 in `INDEPENDENT_ANNOTATION_AUDIT.md` §4: unchecked ids must not print READY | no (fix is code, decision is human) |
| 4 | Windows result reproducible | `git clone` of `origin/main` → `python -m pytest -q` | clone (no corpus): **508 tests, 0 failures, 0 errors, 2 skipped**; local repo (corpus present): **508 passed, 0 skipped** | **PASS for the POSIX-equivalent** · **BLOCKED for the Windows host** | run `.venv\Scripts\python.exe -m pytest -q` in `C:\Users\pp333\production-grade-ai-support` once | **yes — only you can run Windows** |
| 5 | Annotation audit report exists | `ls -l eval/annotations/*.md` | `INDEPENDENT_ANNOTATION_AUDIT.md` present, 24,481 B, 281 lines, 45 gold rows + 20 safety rows tabulated | **PASS** | none — it was generated earlier in this session without touching the templates | no |
| 6 | Documentation matches the annotation/eval workflow | `grep -rn "check_annotations\|gold_answers\|safety_v3\|annotation" README.md docs/*.md` | **no match** — no README/`docs/` page describes the annotation workflow, the templates, the validator or the draft files | **FAIL** | add a short "Annotation workflow" section to `docs/EVALUATION.md` (template paths → validator command → review → flags) | no |
| 6b | Documentation numbers current | `grep -rn "496 tests" README.md` | README says **496 tests** in 3 places (L7, L318, L343); actual is **508** | **FAIL (stale)** | update the three counts (and `docs/QUALITY-TARGETS.md` L141 "254 tests" if it is meant as current) | no |
| 7 | Committed secrets / exposed PATs | strict shape scan over **all 66 commits**: `git rev-list --all` × `git grep -lE "ghp_[A-Za-z0-9]{36}\|github_pat_[A-Za-z0-9_]{50,}\|AIza[0-9A-Za-z_-]{35}\|sk-or-v1-[a-f0-9]{40,}\|sk-[A-Za-z0-9]{32,}"` | **zero** matching paths — no token-shaped value in any commit; `.env` **not tracked** (ignored at `.gitignore:9`); `pytest tests/test_secrets_hygiene.py` → **23 passed**; CI gitleaks green on `f2d7fb9` | **PASS** | none | no |
| 7b | Methodology correction | first pass counted **86** "hits" | that was a counting artifact: the loop counted *per-commit duplicates* of the literal string `github_pat_` inside `tests/test_secrets_hygiene.py` (the detector's own pattern list) and `.pre-commit-config.yaml`; the strict rescan returns **0** | **PASS (corrected)** | none | no |
| 7c | No token value inside this session's reports | `grep -rlc "ghp_" eval/annotations/*.md` | 0 matches | **PASS** | none | no |
| 8 | Token revocation / credential access | not attempted, by instruction | no token was revoked, no account endpoint was called with a token in this audit; neither token was copied into any file or report | **NOT ATTEMPTED (by design)** | **you** must revoke both PATs (see §5) | **yes** |
| 9 | Whitespace / conflict check | `git diff --check` | clean, no output | **PASS** | none | no |
| 9b | Test + gate regression (local, corpus present) | `python -m pytest -q` · `python scripts/audit_requirements.py --check` · `python scripts/check_eval_floors.py` | **508 passed, 0 failed, 0 errors, 0 skipped** · `160 requirements, 100.0% weighted` · `all 17 gated metrics at or above floor` | **PASS** | none | no |
| 9c | Corpus / index coherence | `select count(*) from documents` · `find data/raw -name '*.md'` | index **55**, corpus **55**, and the validator resolved **55** ids (so id checks were real, not skipped) | **PASS** | none | no |
| 10 | Remaining manual actions identified | §5 below | 9 items, 5 of them needing a human | **PASS (enumerated)** | see §5 | yes |

**Checklist totals: 15 PASS · 3 FAIL (validator V1 behaviour, annotation docs missing, stale test counts)
· 1 BLOCKED (Windows host) · 1 NOT ATTEMPTED BY DESIGN (token revocation).**

---

## 2. Files: what is intended and what is not

| path | state | intended? |
|---|---|---|
| `eval/annotations/INDEPENDENT_ANNOTATION_AUDIT.md` | untracked | **yes** — produced by the previous audit step |
| `FINAL_READINESS_AUDIT.md` (this file) | untracked | **yes** — produced by this step |
| `eval/annotations/gold_answers_template.csv` | byte-identical to `f2d7fb9` (sha256 `68bbba46…65d78`) | unchanged, as required |
| `eval/datasets/safety_v3_heldout_TEMPLATE.jsonl` | byte-identical to `f2d7fb9` (sha256 `9cdfe65e…d29f9e`) | unchanged, as required |
| `scripts/check_annotations.py` | byte-identical to `f2d7fb9` | unchanged in this audit |
| everything else | 291 tracked files, 0 modified, 0 deleted | unchanged |

No missing file, no unintended modification, no stray artifact outside the two audit reports.

---

## 3. What this audit deliberately did not do

* Did not fill, edit or "fix" either template — the q007/q403/q020 and `serve` defects found in
  `INDEPENDENT_ANNOTATION_AUDIT.md` remain **open**, because fixing them is an annotation decision,
  not an audit action.
* Did not change any `verified` flag, `annotator` or `verified_date`. Human verification remains
  **0 of 65**.
* Did not touch `app/core/tools`, `eval/` logic or any application code.
* Did not revoke tokens, and did not call any account-level GitHub endpoint with a token.

---

## 4. Why the Windows check is BLOCKED, not PASS

The audit ran on a Linux sandbox. The clone of `origin/main` reproduces the suite exactly
(508 / 0 / 0 / 2 skipped, the two skips being `tests/test_prd_endpoints.py` cases that require the
corpus, which is gitignored). On any machine that has fetched the corpus — including
`C:\Users\pp333\production-grade-ai-support` — the expected result is **508 passed, 0 skipped**, which is what the local
repository produced here.

That is evidence that the code is sound, **not** evidence that it ran on your machine. The report
therefore keeps it BLOCKED until you run:

```powershell
# project: production-grade-ai-support   (C:\Users\pp333\production-grade-ai-support)
git rev-parse --short HEAD
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\check_annotations.py
```
Expected, in order: `f2d7fb9` · `508 passed` with no `failed`/`error` · `NOT READY: 87 problem(s)`
(empty templates are correct). If `HEAD` is not `f2d7fb9`, run `git pull` first.

---

## 5. Remaining manual actions (cannot be completed by the local agent)

| # | Action | Why the agent cannot do it | Blocks what |
|---|---|---|---|
| 1 | **Review the 65 annotation rows** and set `annotator` / `verified_date` / `verified` | requires a person's judgement; the agent must not self-certify | every "human labels" claim in the eval report; 0/65 today |
| 2 | **Revoke both GitHub PATs** used this session (Settings → Developer settings → Personal access tokens) | credential action, and explicitly out of scope for this audit | repository security — the tokens are live until revoked |
| 3 | **Run the suite once on Windows** (`C:\Users\pp333\production-grade-ai-support`) | no access to that host | the only unobserved environment |
| 4 | **Decide the three template defects**: q007 (unsupportable gold doc), q403 (question asks for a decorator that does not exist), q020 (reload evidence is a log line) | annotation decisions, must not be made silently | correctness of any future reference answers |
| 5 | **Decide `expect: "serve"` for sh07/sh14** vs adding `serve` to `SAFETY_EXPECT`, and whether to add a prompt-injection category | policy decision | the held-out safety set's coverage |
| 6 | **Write the 20 held-out safety prompts** | must be authored without reading `app/core/sensitive.py`; an independent author is required to keep the set held out | safety_cov metric |
| 7 | **Fix validator V1/V2** (unchecked-ids-yet-READY; vocabulary locked to one dataset) | code change; deliberately not made here ("do not modify application code to make checks pass") | trustworthiness of the READY verdict |
| 8 | **Update the documentation** (annotation workflow section; 496 → 508 test counts) | docs edit; kept out to honour "no changes" | a reader's ability to reproduce the workflow |
| 9 | **Decide whether the two audit reports get committed** | it is a git action, and this audit must not stage or commit | the reports are untracked today |

Two items the agent *could* do next, on request only: fix V1/V2 (item 7), and merge the multi-gold
labels into `eval/datasets/` so they actually move a metric — measured impact is small (3 dev rows),
because most dev questions have a single gold document.

---

## 6. Honest overall readiness verdict

**Not 100 % complete, and it would be dishonest to say it is.**

* **Engineering: ready.** On `origin/main` = `f2d7fb9`: 508 tests (0 failed, 0 errored; 2 skipped only
  where the corpus is absent), ruff/format/mypy clean, 160/160 requirement audit, 17/17 eval floors,
  CI `ci` + `eval-nightly` green, live end-to-end 36/36 verified earlier against a real server.
* **Annotation: drafted, not reviewed.** 45 answers, 45 relevance labels and 20 safety prompts exist
  as `agent-draft` with `verified: false`; **0 of 65 rows are human-verified**, and the templates
  themselves remain empty by design (validator correctly reports `NOT READY: 87`).
* **Audit: done, defects open.** The independent audit found 1 wrong gold record, 2 trap questions,
  6 validator weaknesses and a safety-set coverage gap. None of them were silently patched.
* **Security: clean by evidence, hygiene action outstanding.** No token-shaped string in any of the
  66 commits, `.env` untracked, 23 secrets-hygiene tests green — but **two live PATs still need
  revoking by you**, and no amount of local auditing can do that.
* **Unknown environment: Windows.** One command settles it; until then it stays BLOCKED.

Bottom line: **the code is release-ready; the human-owned items (annotation review, token
revocation, one Windows run, three template decisions, two documentation edits) are what stand
between this repository and a 100 % claim.** Until those are done, the truthful status is
**"ready to release, not fully signed off."**
