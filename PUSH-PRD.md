# How to push `docs/PRD.md` (PRD v1.1) to your repo

Your repo currently has only: `README.md`, `LICENSE`, `.gitignore` (Initial commit `9234879`).
This folder contains the reviewed PRD that belongs at **`docs/PRD.md`** in that repo.

> Note: I can't push to your GitHub repo — I have no credentials for it (and you should never paste a token in chat).
> Everything below takes ~30 seconds. Two options, pick one.

---

## Option A — Apply the ready-made commit (recommended, fastest)

**Bash / Git Bash / macOS / Linux / WSL**

```bash
cd path/to/production-grade-ai-support
git pull origin main
git am 0001-docs-add-PRD-v1.1.patch
git push origin main
```

**Windows PowerShell**

```powershell
cd C:\path\to\production-grade-ai-support
git pull origin main
git am .\0001-docs-add-PRD-v1.1.patch
git push origin main
```

The patch applies cleanly on top of commit `9234879` (verified on a fresh clone).
It creates the commit `docs: add product requirements document (v1.1)` with the full message and the file `docs/PRD.md`.

---

## Option B — Copy the file manually

**PowerShell (fixed version of the command you wrote)**

```powershell
New-Item -ItemType Directory -Force .\docs | Out-Null
Copy-Item .\docs\PRD.md .\docs\PRD.md -Force   # already in place after manual download; safe no-op
git add .\docs\PRD.md
git commit -m "docs: add product requirements document (v1.1)"
git push origin main
git status
```

**Bash**

```bash
mkdir -p docs && cp PRD.md docs/PRD.md
git add docs/PRD.md
git commit -m "docs: add product requirements document (v1.1)"
git push origin main
git status
```

---

## Why your original command would have failed

1. `Set-Content -Path .\docs\[PRD.md](http://PRD.md)` — the Markdown auto-link got pasted **into the path**. In PowerShell `[ ]` are also wildcard characters, so this targets a literal filename `[PRD.md](http://PRD.md)` inside `docs\`, not `PRD.md`.
2. The `docs\` folder didn't exist yet → `Set-Content` fails on a missing directory (it does not create it).
3. Correct form: `Set-Content -Path .\docs\PRD.md -Encoding utf8` (after `New-Item -ItemType Directory -Force .\docs`).
4. `git add .\docs\[PRD.md](http://PRD.md)` has the same broken filename, so the commit would have been empty or wrong.
5. `git push` needs credentials configured; if it prompts and you cancel, the commit stays local — always check `git status` after.
6. `-Encoding utf8` in Windows PowerShell 5.1 writes a BOM. Harmless for Markdown, but prefer `utf8` on PowerShell 7 (`pwsh`) or let the patch (Option A) handle encoding — that's another reason to use `git am`.

---

## Suggested follow-ups (not done yet — say the word)

| Item | Why |
|---|---|
| `README.md` (currently 1 line) | It's the first thing a reviewer sees; needs quickstart, diagram, eval table |
| `.gitignore` review | Already a big Python gitignore — only needs `.env`, `*.sqlite3`, `eval/reports/local_*`, `data/raw/` |
| `docs/ARCHITECTURE.md`, `docs/EVALUATION.md`, `docs/API.md`, `docs/SECURITY.md`, `data/SOURCES.md` | Created in Phase 0/1 per PRD §23 |
| `LICENSE` check | MIT for the code is fine; corpus licences still need `data/SOURCES.md` (PRD `KB-13`) |

---

## Verify after pushing

```bash
git log --oneline -3          # should show "docs: add product requirements document (v1.1)"
git show --stat HEAD          # should show docs/PRD.md | 1203 +
```

Then open: `https://github.com/AyushPatel9165/production-grade-ai-support/blob/main/docs/PRD.md`
