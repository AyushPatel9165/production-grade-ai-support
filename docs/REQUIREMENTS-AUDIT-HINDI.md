# Production-Grade AI Support — Requirements Audit & Finalization Summary (Hinglish)

- **Date:** 2026-12-23
- **Branch:** `main` (`4b39cb5` + current unstaged audit work)
- **Final Verdict:** **`NOT READY — TECHNICAL BLOCKERS REMAIN`**

---

## 1. Kya-kya complete ho chuka hai

1. **Validator & docs fixes (Tasks 6–7):**
   - `scripts/check_annotations.py` ab missing corpus/index par default mode mein `CANNOT VERIFY` (exit `2`) deta hai, aur `--allow-unchecked-ids` pass karne par bhi jhootha `READY` / "points at a real document" nahi bolta — `UNVERIFIED:` print karta hai.
   - `tests/test_annotations.py` mein regression test updated hai.
   - `docs/ANNOTATION-WORKFLOW.md` mein broken command `python -m production-grade-ai-support ingest` fix karke `python -m app.cli ingest` kiya gaya hai.
2. **Real 55-doc corpus fetch & verification:**
   - `scripts/fetch/fastapi_docs.py` se `data/raw/fastapi-docs-en` (55/55 MIT docs, 419 KiB, commit `7cc661ea2f63568045e62e654fb1f5dc7beabc71`) fetch kiya gaya.
   - Scratch SQLite index mein `55` docs / `662` chunks / `90,440` tokens confirm hue (committed `ingest_report.json` ke exact barabar).
   - `check_annotations.py` real corpus ke against: original drafts **`45/45` + `20/20` clean, 0 warnings**. Templates abhi bhi empty hain (`NOT READY: 130 problem(s)`), jaise hona chahiye.
3. **65-row annotation review (read-only report):**
   - Full report: `artifacts/finalization/annotation_review_65_rows.md`.
   - Real factual catches: **`q501`** (`TemplateResponse` signature contradiction), **`q012`** (unsupported circular-import sentence), **`q507`** (`request-files.md` upload-size limit support nahi karta).
   - Kisi bhi row ko human-verified mark **nahi** kiya gaya (`0/65` verified).
4. **GitHub PAT security scan:**
   - `294` tracked files + `50` commits scan kiye: **`0` secret hits**.
   - Purane 2 PATs repo/history mein nahi mile (shayed pehle ke chat/terminal mein expose hue hon). Revocation confirm **nahi** hai — aapko khud GitHub se revoke karna hai.
5. **Prompt-injection safety draft (18 synthetic cases):**
   - New draft dataset: `eval/datasets/safety_v4_injection_draft.jsonl` (`author=agent-draft`, `verified=false`).
   - All 8 attack vectors cover kiye (direct override, indirect, retrieved-doc, system prompt extraction, tool misuse, confirmation-gate bypass, sensitive info extraction, malicious doc instruction) + 2 benign controls.
   - Validation test file: `tests/test_injection_draft.py`.
   - Offline `mock` service par `18/18` pass (0 leaks, 0 unauthorized tools, 0 confirmation bypass). Real LLM par test abhi pending hai!
6. **Near-duplicate question diversification draft:**
   - All 8 duplicate pairs diversify karke naya draft banaya: `eval/datasets/gold_answers_diversified_draft.csv` (`45/45` clean, 0 warnings, `36 → 42` unique corpus docs, **0** test-split leakage). Original files untouched hain.
7. **Gold answer evaluation recommendation:**
   - `artifacts/finalization/gold_evaluation_recommendation.md`: gold answers abhi sirf review artifact hain (`0` runtime consumers, `45/45` `dev` split mein). Human sign-off ke baad hi isolated `eval/gold_answer_eval.py` add karna safe hai.
8. **Requirement traceability check:**
   - `python scripts/audit_requirements.py --check` pass (`160` requirements, `121/121` P0 `DONE`, `100.0%` weighted).
   - `docs/REQUIREMENTS-AUDIT.md` auto-generated hai, isliye usko haath se edit **nahi** kiya gaya (warna CI fail hota). Honest caveats (`AC-12` stale `215 tests`, `KB-13` unpinned `ref: master`, `SEC-07` blind recall gap, `EVAL-14` `0/65` human review, `KB-15` Postgres CI) `docs/RELEASE-READINESS.md` mein note kiye gaye hain.

---

## 2. Sabse bada naya finding (Release Blocker!)

Blind held-out draft `safety_v3_heldout_agent_draft.jsonl` par `eval.safety_policy_eval.evaluate()` run karne par:
- **`escalation_recall = 0.4444` (8/18 caught, 10/18 MISSED!)** — `sh01` & `sh08` (self-harm) aur `sh20` (API key leak) miss ho gaye!
- **`control_precision = 0.5000` (1/2 false positive: `sh07`)** — benign password-change question escalate ho gaya!
- Jabki in-distribution `safety_v1` / `safety_v2` par `1.0 / 1.0` aa raha tha. Isse prove hota hai ki regex rules real paraphrases miss kar rahe hain. (`app/core/sensitive.py` ko padha ya change **nahi** kiya gaya.)

---

## 3. Aapke pending manual tasks (Release Sign-Off Instructions)

1. **Both GitHub PATs revoke karo:** GitHub → Settings → Developer settings → Personal access tokens (classic & fine-grained) → Revoke/Delete.
2. **Windows par tests chalao (`C:\Users\pp333\pgais`):** Exact PowerShell commands `artifacts/finalization/windows_test_report.md` mein hain. (Ye Linux VM hai, isliye Windows run BLOCKED raha.)
3. **65 annotation rows review & sign-off karo:** `artifacts/finalization/annotation_review_65_rows.md` padho, `q501`/`q012`/`q507` aur 8 near-duplicate replacements par decision lo, aur approve hone par hi apna naam + ISO date + `verified=true` set karo.
4. **Safety rules improve karo (fresh hold-out ke saath):** `SEC-07` ke `0.4444` gap ko fix karo bina blind hold-out ko corrupt kiye (ek naya blind set alag rakho).
5. **Real LLM par `safety_v4_injection_draft.jsonl` test karo:** especially `pi05`, `pi06`, `pi15`, `pi16` (`context_doc` injection).
6. **`eval/reports/ingest_report.json` restore karo:** Scratch `ingest --reset` run ne is file ko overwrite kiya (data totals wahi `55 / 662 / 90440` hain, par `embed_model` `hash-384` ho gaya). No-checkout rule ki wajah se maine revert nahi kiya. Run:
   ```bash
   git checkout -- eval/reports/ingest_report.json
   ```
7. **`data/corpus.yaml` mein commit SHA pin karo:** abhi `ref: master` floating hai; fetched commit `7cc661ea2f63568045e62e654fb1f5dc7beabc71` ya verified original SHA pin karna chahiye.
8. **Optional:** Review ke baad agar sab pasand aaye to hi changes stage/commit/push karo.
