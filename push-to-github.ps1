# Push / sync workspace files to GitHub
# Usage (from the folder that contains this script):
#   pwsh ./push-to-github.ps1 -Repo "C:\code\production-grade-ai-support" -Message "docs: add PRD v1.1"
#   powershell -ExecutionPolicy Bypass -File .\push-to-github.ps1 -Repo "..." -Message "..."
#
# What it does: copies project files from this folder into your local clone,
# commits them, and pushes. GitHub credentials are used by your own git config
# (Git Credential Manager / SSH key) - nothing secret is stored in this script.

param(
    [Parameter(Mandatory = $true)][string]$Repo,
    [string]$Message = "chore: sync project files",
    [string]$Remote = "origin",
    [string]$Branch = "main",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Source = $PSScriptRoot

if (-not (Test-Path (Join-Path $Repo ".git"))) {
    throw "'$Repo' is not a git repository. Clone it first: git clone https://github.com/AyushPatel9165/production-grade-ai-support.git"
}

Write-Host "==> Pulling latest from $Remote/$Branch" -ForegroundColor Cyan
git -C $Repo pull --rebase $Remote $Branch

$excludeDirs  = @('.git', 'node_modules', '__pycache__', '.venv', 'dist', 'build', '.pytest_cache', '.ruff_cache', '.mypy_cache')
$excludeFiles = @('push-to-github.ps1', 'push-to-github.sh', 'PUSH-PRD.md')

Write-Host "==> Copying files from $Source to $Repo" -ForegroundColor Cyan
$copied = 0
Get-ChildItem -Path $Source -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($Source.Length).TrimStart('\', '/')
    $top = ($rel -split '[\\/]')[0]
    if ($excludeDirs -contains $top) { return }
    if ($excludeFiles -contains $rel) { return }
    if ($_.Name -like '*.patch') { return }

    $dest = Join-Path $Repo $rel
    $destDir = Split-Path $dest -Parent
    if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Force -Path $destDir | Out-Null }
    Copy-Item -Path $_.FullName -Destination $dest -Force
    $copied++
}
Write-Host "    copied $copied file(s)"

Write-Host "==> Staging" -ForegroundColor Cyan
git -C $Repo add -A
$status = git -C $Repo status --porcelain
if ([string]::IsNullOrWhiteSpace($status)) {
    Write-Host "    nothing to commit - repo already up to date." -ForegroundColor Yellow
    exit 0
}
git -C $Repo status --short

if ($DryRun) {
    Write-Host "==> DryRun: skipping commit/push. Staged changes left in place." -ForegroundColor Yellow
    exit 0
}

Write-Host "==> Committing" -ForegroundColor Cyan
git -C $Repo commit -m $Message

Write-Host "==> Pushing to $Remote/$Branch" -ForegroundColor Cyan
git -C $Repo push $Remote $Branch

Write-Host "`nDone." -ForegroundColor Green
git -C $Repo log --oneline -3
git -C $Repo status -sb
