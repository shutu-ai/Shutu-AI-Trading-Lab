# R11 wave-2 §3 — scheduled R7 autonomous research wrapper (one command).
#
# Runs as the \ShutuR7Research scheduled task (weekly, non-trading
# window) from the FROZEN ops tree. Every write lands OUTSIDE the frozen
# tree (OutRoot / StateRoot). The decision to actually run a research
# round is the TRIGGER's — a NOT_DUE / NO_NEW_EVIDENCE / INCONCLUSIVE
# verdict is a legal, recorded outcome and consumes ZERO LLM budget
# (directive §3: no forced daily hypotheses, no unbounded re-triggering,
# no meaningless budget burn).
#
# Overlap safety: the nightly chain's run lock is not needed here — this
# wrapper writes only to R7-owned roots and its LLM calls serialize on
# the same budget ledger (BEGIN IMMEDIATE) as the daily chain's.
#
# Evidence: one JSON record per firing under <OutRoot>\scheduled —
# verdict, registry snapshot, and (when run) the cycle report pointer.
param(
    [string]$RepoRoot = "",
    [string]$Python = "",
    [string]$StateRoot = "C:\shutu\state",
    [string]$DataRoot = "C:\shutu\data",
    [string]$OutRoot = "C:\shutu\runs\r7",
    [string]$ActivationPath = "C:\shutu\secrets\provider_activation.yaml",
    [string]$LlmStateDir = "C:\shutu\state\llm",
    [string]$Symbols = "SPY,QQQ"
)
$ErrorActionPreference = "Continue"
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
if (-not $Python) { $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe" }

$Stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
$RunDir = Join-Path $OutRoot "scheduled\$Stamp"
New-Item -ItemType Directory -Force $RunDir | Out-Null
$EvFile = Join-Path $RunDir "r7_scheduled_evidence.json"

$S = [ordered]@{
    schema = "r7_scheduled_evidence_v1"
    started_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    verdict = $null; verdict_reason = $null
    snapshot = $null; cycle_output = $null; cycle_exit = $null
    completed_utc = $null
}
function Write-Evidence {
    $S.completed_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    $S | ConvertTo-Json -Depth 5 | Set-Content $EvFile -Encoding utf8
}

# ---- latest merged view (same manifest-window scan as run_production) ----
$mergedRoot = Join-Path $DataRoot "merged"
$base = $null
if (Test-Path $mergedRoot) {
    $cand = Get-ChildItem $mergedRoot -Directory |
        Where-Object { Test-Path (Join-Path $_.FullName "collection_manifest.json") } |
        ForEach-Object {
            $m = Get-Content (Join-Path $_.FullName "collection_manifest.json") -Raw |
                ConvertFrom-Json
            [pscustomobject]@{ dir = $_.FullName
                               end = [datetime]::Parse($m.window.end) }
        } | Sort-Object end -Descending | Select-Object -First 1
    if ($cand) { $base = $cand.dir }
}
if (-not $base) {
    $S.verdict = "INCONCLUSIVE"; $S.verdict_reason = "NO_MERGED_VIEW"
    Write-Evidence
    Write-Host "[r7] REFUSED: no merged view — evidence: $EvFile"
    exit 5
}
$S.snapshot = $base

# ---- the trigger decides (zero LLM spend on NOT_DUE) ----------------------
$trigOut = & $Python (Join-Path $RepoRoot "scripts\r7_research_trigger.py") `
    --registry-dir (Join-Path $StateRoot "r7\registry") `
    --daily-state (Join-Path $StateRoot "daily_r4\daily_state.json") `
    --learning-state-dir (Join-Path $StateRoot "learning") `
    --runs-root $OutRoot
if ($LASTEXITCODE -ne 0 -or -not $trigOut) {
    $S.verdict = "INCONCLUSIVE"; $S.verdict_reason = "TRIGGER_FAILED"
    Write-Evidence
    Write-Host "[r7] trigger failed (exit $LASTEXITCODE) — evidence: $EvFile"
    exit 5
}
try { $verdict = $trigOut | ConvertFrom-Json } catch {
    $S.verdict = "INCONCLUSIVE"; $S.verdict_reason = "TRIGGER_UNPARSABLE"
    Write-Evidence
    Write-Host "[r7] trigger output unparsable — evidence: $EvFile"
    exit 5
}
$S.verdict = "$($verdict.verdict)"
$S.verdict_reason = "$($verdict.reason)"
Write-Evidence

if (-not ($verdict.verdict -like "DUE_*")) {
    Write-Host "[r7] $($verdict.verdict): $($verdict.reason) — no round run, no budget spent — evidence: $EvFile"
    exit 0
}

# ---- DUE: one real AI research round (existing gateway, shared ledger) ----
$CycleOut = Join-Path $OutRoot "ai_cycle_$Stamp"
& $Python (Join-Path $RepoRoot "scripts\run_r7_ai_cycle.py") `
    --snapshot-dir $base `
    --output-dir $CycleOut `
    --registry-dir (Join-Path $StateRoot "r7\registry") `
    --activation $ActivationPath `
    --symbols $Symbols *> (Join-Path $RunDir "ai_cycle.log")
$S.cycle_exit = $LASTEXITCODE
$S.cycle_output = $CycleOut
Write-Evidence
if ($LASTEXITCODE -ne 0) {
    Write-Host "[r7] AI cycle FAILED (exit $LASTEXITCODE; a failed round is recorded honestly) — evidence: $EvFile"
    exit $LASTEXITCODE
}
Write-Host "[r7] round complete — evidence: $EvFile; report: $CycleOut"
exit 0
