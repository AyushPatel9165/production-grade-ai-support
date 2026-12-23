# production-grade-ai-support — final readiness audit (v2)

Auditor: local agent · Date: **2026-12-23** · State audited: **`81cbb43`** for the tree, plus
the follow-up commit that carries this file (it is its own parent's child — `git log -1 --
FINAL_READINESS_AUDIT.md` identifies it). Host: Linux sandbox; the Windows working copy was
**not** reachable from here, which is recorded as BLOCKED in §4 rather than assumed.

This is version 2 of the report. v1 was written against `f2d7fb9` and closed with *"ready to
release, not fully signed off"*, listing nine manual actions. Since then the developer asked
for everything an agent can close to be closed, so §7 records what changed between v1 and
v2 — including the three FAIL rows from v1, all now PASS.

Method: nothing is taken on trust. Every row below was executed, and the command is quoted so
it can be reproduced. No token value appears anywhere in this report; scans report **counts
and file paths only**.

---

## 1. Checklist

| # | Task | Evidence / command executed | Actual result | Status | Remaining action | Human confirmation? |
|---|---|---|---|---|---|---|
| 1 | Repository state | `git rev-parse --short HEAD` · `git rev-parse --short origin/main` | pushed `81cbb43`; working tree clean after the follow-up commit | **PASS** | none | no |
| 1b | Working tree | `git status --short` | 0 modified, 0 staged, 0 untracked after the follow-up commit | **PASS** | none | no |
| 2 | Unintended / missing files | `git ls-files \| wc -l` · `git ls-files --deleted \| wc -l` | **0 deleted**, no stray artifact; the 2 audit reports are now tracked, as they should be | **PASS** | none | no |
| 2b | Ignored-but-present data | `git status --ignored --short` | `.env`, `data/`, `__pycache__`, caches ignored and untracked | **PASS** | none | no |
| 3 | Validator, **actual template paths** | `python scripts/check_annotations.py` | `0/45 rows clean`, `0/20 rows clean`, **`NOT READY: 130 problem(s)`**, exit **1** | **PASS (as designed)** | a human must fill the templates | **yes** |
| 3b | Validator, agent-draft files | `python scripts/check_annotations.py --gold …gold_answers_agent_draft.csv --safety …safety_v3_heldout_agent_draft.jsonl` | `45/45 rows clean`, `20/20 rows clean`, **`READY`**, exit 0, **0 warnings** | **PASS** | rows still need human review (drafts are attributed `agent-draft`, unverified) | yes |
| 3c | Validator behaviour without a corpus (v1 FAIL 1) | fresh clone → same command | **`CANNOT VERIFY: …`**, exit **2**; `READY` is never printed for unchecked ids; `--allow-unchecked-ids` accepts the gap explicitly | **PASS (fixed)** | none | no |
| 4 | Windows result reproducible | `git clone` of `origin/main` → `python -m pytest -q` | clone (no corpus): **522 tests, 0 failures, 0 errors, 2 skipped**; local repo (corpus present): **522 passed, 0 skipped** | **PASS for the POSIX-equivalent** · **BLOCKED for the Windows host** | run `.venv\Scripts\python.exe -m pytest -q` in `C:\Users\pp333\pgais` once | **yes — only you can run Windows** |
| 5 | Annotation audit report exists | `ls -l eval/annotations/*.md` | `INDEPENDENT_ANNOTATION_AUDIT.md` present and tracked, now with a §7 status section | **PASS** | none | no |
| 6 | Documentation describes the annotation workflow (v1 FAIL 2) | `grep -rn "check_annotations\|gold_answers\|safety_v3" README.md docs/*.md` | **`docs/ANNOTATION-WORKFLOW.md`** added: template columns, validator command, exit codes 0/1/2, what `verified` may mean, the independent-authoring rule; linked from the README doc list | **PASS (fixed)** | none | no |
| 6b | Documentation numbers current (v1 FAIL 3) | `grep -rn "496 tests\|254 tests\|508 tests" README.md docs/*.md` | README **522 tests** ×3 (L7, L319, L344); `docs/QUALITY-TARGETS.md:141` **522 tests**; the stale 496/254/508 are gone | **PASS (fixed)** | none | no |
| 7 | Committed secrets / exposed PATs | strict shape scan over every commit: `git rev-list --all` × `git grep -lE "ghp_[A-Za-z0-9]{36}\|github_pat_[A-Za-z0-9_]{50,}\|AIza[0-9A-Za-z_-]{35}\|sk-or-v1-[a-f0-9]{40,}\|sk-[A-Za-z0-9]{32,}"` | **zero** matching paths; `.env` untracked (`.gitignore:9`); `pytest tests/test_secrets_hygiene.py` → **23 passed**; CI gitleaks green | **PASS** | none | no |
| 7b | No token value inside this session's reports | `grep -rlc "ghp_" *.md eval/annotations/*.md` | 0 matches | **PASS** | none | no |
| 8 | Token revocation / credential access | not attempted, by instruction | no token revoked, no account endpoint called with a token, no token copied into any file | **NOT ATTEMPTED (by design)** | **you** must revoke both PATs | **yes** |
| 9 | Whitespace / conflict check | `git diff --check` | clean, no output | **PASS** | none | no |
| 9b | Test + gate regression | `python -m pytest -q` · `python scripts/audit_requirements.py --check` · `python scripts/check_eval_floors.py` | **522 passed, 0 failed, 0 errors, 0 skipped** · `160 requirements, 100.0% weighted` · `all 17 gated metrics at or above floor` · ruff + format + mypy clean | **PASS** | none | no |
| 9c | Corpus / index coherence | `select count(*) from documents` · `find data/raw -name '*.md'` | index **55**, corpus **55**; the validator resolved **55** ids, so the id checks were real | **PASS** | none | no |
| 10 | Remaining manual actions identified | §5 below | 5 items, 3 of them human-only | **PASS (enumerated)** | see §5 | yes |

**Checklist totals: 19 PASS · 0 FAIL · 1 BLOCKED (Windows host) · 1 NOT ATTEMPTED BY DESIGN
(token revocation).** v1 was 15 PASS · 3 FAIL · 1 BLOCKED · 1 not-attempted; the three FAILs
are §7.1–§7.3 below.

---

## 2. Files: what is intended and what is not

| path | state | intended? |
|---|---|---|
| `FINAL_READINESS_AUDIT.md` (this file) | tracked | **yes** — the report |
| `eval/annotations/INDEPENDENT_ANNOTATION_AUDIT.md` | tracked | **yes** — the audit + its §7 status |
| `docs/ANNOTATION-WORKFLOW.md` | tracked (new) | **yes** — closes v1 FAIL 2 |
| `eval/annotations/gold_answers_template.csv` | byte-identical to `f2d7fb9` | unchanged, as required |
| `eval/datasets/safety_v3_heldout_TEMPLATE.jsonl` | byte-identical to `f2d7fb9` | unchanged, as required |
| `app/core/sensitive.py` | byte-identical to `f2d7fb9` | unchanged, as required |

No missing file, no unintended modification, no build artifact committed.

---

## 3. What this audit deliberately did not do

* Did not fill, edit or "fix" either **template** — the fixes in §7.2 landed in the
  `agent-draft` files, which stay `agent-draft` with no `verified_date`.
* Did not change any `verified` flag, `annotator` or `verified_date`. Human verification
  remains **0 of 65**.
* Did not add prompt-injection safety rows: the held-out rule needs an author who has not read
  `app/core/sensitive.py`. The gap is now *reported by the validator on every run* instead of
  being hidden.
* Did not revoke tokens, and did not call an account-level GitHub endpoint with a token.
* Did not weaken the validator to make the drafts pass. The drafts were fixed to satisfy the
  stricter validator, not the other way round: the template's own problem count went **87 →
  130** because the new rules are additive.

---

## 4. Why the Windows check is BLOCKED, not PASS

The audit ran on a Linux sandbox. A clone of `origin/main` reproduces the suite exactly
(522 / 0 / 0 / 2 skipped, the two skips being `tests/test_prd_endpoints.py` cases that need the
corpus, which is gitignored). On any machine that has fetched the corpus — including
`C:\Users\pp333\pgais` — the expected result is **522 passed, 0 skipped**, which is what the
local repository produced here.

That is evidence about the code, **not** evidence about your machine. The row stays BLOCKED
until you run:

```powershell
cd C:\Users\pp333\pgais
git rev-parse --short HEAD
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\check_annotations.py
```

Expected, in order: a HEAD equal to `origin/main` · `522 passed` with no `failed`/`error` ·
`NOT READY: 130 problem(s)` (empty templates are correct). If `HEAD` is behind, `git pull` first.

---

## 5. Remaining manual actions

| # | Action | Why the agent cannot do it | Blocks what |
|---|---|---|---|
| 1 | **Review the 65 annotation rows** and set `annotator` / `verified_date` / `verified` | requires a person's judgement; the agent must not self-certify | every "human labels" claim; 0/65 today |
| 2 | **Revoke both GitHub PATs** (Settings → Developer settings → Personal access tokens) | credential action, out of scope by instruction | repository security — the tokens are live until revoked |
| 3 | **Run the suite once on Windows** | no access to that host | the only unobserved environment |
| 4 | **Decide whether to add prompt-injection rows** to the held-out set (the validator now reports the gap every run) | the held-out rule needs an author who has not read `app/core/sensitive.py` | safety coverage of the injection class |
| 5 | **Decide whether the gold answers should move a metric** (they are a review artifact today; `grep -rn gold_answers --include=*.py` finds only the validator and its tests) | product decision, not a defect | the value of the 45 answers beyond review |

Closed since v1: V1/V2 plus V3-V6 (§7.1), the q007/q403/q020 template defects (§7.2), the
`serve` mismatch (§7.3), the missing documentation (§7.4), the stale counts (§7.4) and the
"should the reports be committed" question — they are committed.

---

## 6. Honest overall verdict

**Engineering: release-ready, and the audit findings that were code are now closed.**

* `81cbb43` + follow-up: **522 tests**, 0 failed, 0 errored, 0 skipped (2 skipped only where
  the corpus is absent), ruff + format + mypy clean, 160/160 requirement audit, 17/17 eval
  floors, CI `ci` + `eval-nightly` green on the rename commit.
* The validator no longer has the failure mode where a green verdict meant "not checked": a
  corpus-less run exits **2** with `CANNOT VERIFY`, and every one of V1-V6 is pinned by a test
  (19 tests in `tests/test_annotations.py`, up from 5).
* Both draft files validate clean: `45/45 rows clean`, `20/20 rows clean`, **0 warnings**.

**What is still not 100 %, and cannot be made so from here:**

* **Annotation review: 0 of 65 rows.** The drafts are attributed to `agent-draft` with no date.
  A validator cannot review an answer; only a person can.
* **Two live PATs.** No amount of local auditing revokes a credential.
* **The Windows host.** One command settles it; until then it is BLOCKED, not PASS.
* **Two open design questions** (§5 rows 4 and 5): whether to add prompt-injection rows, and
  whether the gold answers should feed a metric.

Bottom line: **the code and its validator are ready; what remains is human sign-off, one
Windows run, two credential actions and two product decisions.** Until those exist the truthful
status is **"ready to release, not fully signed off"** — the same words as v1, but with three
fewer engineering reasons behind them.

---

## 7. Changes between v1 and v2

| v1 finding | v2 status | evidence |
|---|---|---|
| **FAIL 1** — validator printed `READY` without checking any document id | **fixed** | `CANNOT VERIFY` + exit 2; `--allow-unchecked-ids` is the explicit opt-in; 2 tests |
| **FAIL 2** — no README/`docs/` page described the annotation workflow | **fixed** | `docs/ANNOTATION-WORKFLOW.md` (5 sections) + README link |
| **FAIL 3** — README "496 tests" ×3, `QUALITY-TARGETS.md` "254 tests" | **fixed** | 522 in all four places |
| V2-V6 validator weaknesses | **fixed** | §7.1 of `INDEPENDENT_ANNOTATION_AUDIT.md`, 12 new tests |
| q007 / q403 / q020 template defects | **fixed in the draft, flagged in-row** | no template byte changed; each answer carries a `corrected 2026-12-23` note |
| `sh07` / `sh14` expected `serve` while the validator rejected it | **fixed** | vocabulary accepts `serve`; draft aligned to the template's own value |
| 13 `must_mention` terms absent from their cited pages | **fixed** | gold draft now emits **0 warnings** |
| "decide whether the audit reports get committed" | **done** | both reports are tracked |
| 65-row review · PAT revocation · Windows run | **open** | human-only, §5 |
