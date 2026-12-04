# AUTH-C production daily run (unattended). Date-AGNOSTIC: the target
# trading day is derived EVERY run from the latest snapshot + supplied
# calendar (scripts/next_trading_day.py) — no hardcoded dates.
#
# CANONICAL SOURCE (2026-12-04 repair): this repo copy is the source of
# truth for the deployed scheduled-task script at
#   C:\shutu\runs\run_production.ps1
# Sync after any change:
#   Copy-Item scripts\run_production.ps1 C:\shutu\runs\run_production.ps1
# Chain: update (AUTH-A counter) -> verified merge -> Fed fetch -> daily
# cycle (real LLM) -> fixed shadows -> learning trigger + learning_blend
# shadow -> idempotency re-run -> Cockpit refresh -> evidence.
#
# 2026-12-04 fixes (final-acceptance repair, evidence:
# artifacts/evidence/ops/2026-12-04_final_acceptance_repair/):
# 1. CATCH-UP: the old guard no-op'ed on UtcNow.Date -ne $Target, so a
#    PAST target (missed session) could never self-heal — every later
#    firing exited 0 forever. Now: future target -> no-op (weekend before
#    a Monday target), past target -> run the catch-up immediately (its
#    data was published long ago; each missed session carries its own
#    fresh AUTH-A daily budget — one session per run, the next firing
#    picks the next session, exactly as the AUTH-C package's 补采 note
#    promised).
# 2. EVIDENCE: $CycleExit was referenced but never assigned, so
#    acceptance_evidence.json reported cycle_exit: null. Captured now.
# 3. HONESTY: the publication-wait comment claimed a 12h bound; the loop
#    is bounded by the task's ExecutionTimeLimit (P1DT6H). Stated as such.
param(
    [switch]$VerifyOnly,
    [string]$RepoRoot = "C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01",
    [string]$SnapshotBase = "",
    [string]$DataRoot = "C:\shutu\data",
    [string]$StateDir = "C:\shutu\state\daily_r4",
    [string]$StateRoot = "C:\shutu\state",
    [string]$OutRoot = "C:\shutu\runs\production"
)
$ErrorActionPreference = "Continue"
$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
function UtcNow { (Get-Date).ToUniversalTime() }
. C:\shutu\secrets\alpaca.env.ps1
if (Test-Path "C:\shutu\secrets\deepseek.env.ps1") {
    . C:\shutu\secrets\deepseek.env.ps1
}
$env:CURRENT_DATA_AUTHORIZED = "SIGNED"

# resolve the latest merged view as the base: pick by the manifest's
# actual window end (name sort is wrong — "research_window..." > "forward_...")
$mergedRoot = "C:\shutu\data\merged"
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
if (-not $base) { $base = Join-Path $DataRoot "merged\research_window_2020-07-27_2026-11-27" }

# derive the next trading session from real state (snapshot + calendar)
$next = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
    --snapshot-dir $base `
    --calendar-config (Join-Path $RepoRoot "configs\current_calendar.yaml") | ConvertFrom-Json
if (-not $next.next_session) {
    Write-Host "[production] REFUSED: cannot derive next session"
    exit 5
}
$Target = [datetime]::Parse($next.next_session).Date

# preflight (-VerifyOnly): the full unattended environment, NO network
if ($VerifyOnly) {
    $checks = [ordered]@{
        creds_env_names = ((Test-Path Env:APCA_API_KEY_ID) -and (Test-Path Env:APCA_API_SECRET_KEY))
        creds_file = (Test-Path "C:\shutu\secrets\alpaca.env.ps1")
        python = (Test-Path $Python)
        base_snapshot = (Test-Path "$base\collection_manifest.json")
        auth_a_record = (Test-Path "C:\shutu\secrets\continuous_data_authorization_record.json")
        auth_b_activation = (Test-Path "C:\shutu\secrets\provider_activation.yaml")
        calendar = (Test-Path (Join-Path $RepoRoot "configs\current_calendar.yaml"))
        git_sha = (& git -C $RepoRoot rev-parse --short HEAD)
    }
    foreach ($k in $checks.Keys) { Write-Host "[preflight] $k = $($checks[$k])" }
    if ($checks.Values -contains $false) { exit 5 }
    Write-Host "[preflight] PASS — target session: $((Get-Date $Target).ToString('yyyy-MM-dd')); no network sent"
    exit 0
}

# the update must run when the target session's data is actually published:
# after 21:15 UTC on the target day (16:00 ET close + vendor publication).
$targetCloseUtc = [datetime]::Parse(($Target.ToString("yyyy-MM-dd") + "T21:15:00Z"),
    [System.Globalization.CultureInfo]::InvariantCulture,
    [System.Globalization.DateTimeStyles]::AdjustToUniversal)
# FUTURE-target guard: the scheduler fires every day; when the derived
# target is not today but a FUTURE session (weekend before a Monday
# target), exit 0 cleanly — the next firing re-derives.
if ((UtcNow).Date -lt $Target) {
    Write-Host "[production] target session $((Get-Date $Target).ToString('yyyy-MM-dd')) is in the future (today $(UtcNow.ToString('yyyy-MM-dd'))) — nothing to do (no-op)"
    exit 0
}
# PAST target (a missed session): fall through and run the catch-up NOW —
# the wait loop below is naturally skipped because that session's
# close+publication moment has long passed. One catch-up session per
# run; the next firing derives and catches the next session.
while ((UtcNow).Date -eq $Target -and (UtcNow) -lt $targetCloseUtc) {
    Write-Host "[production] waiting for $((Get-Date $targetCloseUtc).ToString('yyyy-MM-dd HH:mm')) UTC (target session close + publication; bounded by the task's P1DT6H execution limit)"
    Start-Sleep -Seconds 900
}

$Stamp = (UtcNow).ToString("yyyyMMdd_HHmmss")
$UpdateDir = Join-Path $DataRoot "updates\$Stamp"
& $Python (Join-Path $RepoRoot "scripts\update_market_data.py") `
    --transport live --symbol SPY --symbol QQQ `
    --start $Target.ToString("yyyy-MM-dd") --end $Target.ToString("yyyy-MM-dd") `
    --budget 6 `
    --authorization-record C:\shutu\secrets\continuous_data_authorization_record.json `
    --output-dir $UpdateDir `
    --calendar-config (Join-Path $RepoRoot "configs\current_calendar.yaml")
if ($LASTEXITCODE -ne 0) {
    @{status="ABORTED"; stage="update"; exit=$LASTEXITCODE; target=$Target.ToString("yyyy-MM-dd")} |
        ConvertTo-Json | Set-Content (Join-Path $OutRoot "acceptance_evidence.json")
    exit 6
}

$MergedDir = Join-Path $DataRoot "merged\production_$Stamp"
& $Python (Join-Path $RepoRoot "scripts\merge_market_data.py") `
    --base $base --update (Join-Path $UpdateDir "historical_research") `
    --output-dir $MergedDir `
    --calendar-config (Join-Path $RepoRoot "configs\current_calendar.yaml")
if ($LASTEXITCODE -ne 0) { @{status="ABORTED"; stage="merge"} | ConvertTo-Json | Set-Content (Join-Path $OutRoot "acceptance_evidence.json"); exit 6 }

$InfoDir = Join-Path $OutRoot "info"
& $Python (Join-Path $RepoRoot "scripts\fetch_info_events.py") `
    --output-dir $InfoDir --max-items 1
$InfoFile = Join-Path $InfoDir "events.jsonl"

$CycleOut = Join-Path $OutRoot "daily_cycle_$Stamp"
$Asof = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
& $Python (Join-Path $RepoRoot "scripts\run_business_mvp.py") `
    --mode daily --asof $Asof --snapshot-dir $MergedDir `
    --state-dir $StateDir --output-dir $CycleOut `
    --info-file $InfoFile `
    --llm-activation C:\shutu\secrets\provider_activation.yaml `
    --llm-call-log C:\shutu\state\llm\llm_calls.jsonl `
    --llm-cache C:\shutu\state\llm\assessment_cache.jsonl
$CycleExit = $LASTEXITCODE
if ($CycleExit -ne 0) { @{status="ABORTED"; stage="daily_cycle"; exit=$CycleExit} | ConvertTo-Json | Set-Content (Join-Path $OutRoot "acceptance_evidence.json"); exit 6 }

& $Python (Join-Path $RepoRoot "scripts\run_shadow_accounts.py") `
    --snapshot-dir $MergedDir --asof $Asof `
    --state-root (Join-Path $StateRoot "shadow") `
    --output-root (Join-Path $CycleOut "shadow")
$ShadowExit = $LASTEXITCODE
& $Python (Join-Path $RepoRoot "scripts\run_learning_daily.py") `
    --snapshot-dir $MergedDir `
    --today ((UtcNow).ToString("yyyy-MM-dd")) `
    --state-dir (Join-Path $StateRoot "learning")
$LearningExit = $LASTEXITCODE
& $Python (Join-Path $RepoRoot "scripts\run_learning_shadow.py") `
    --snapshot-dir $MergedDir --asof $Asof `
    --state-root (Join-Path $StateRoot "shadow")
$LearningShadowExit = $LASTEXITCODE
& $Python (Join-Path $RepoRoot "cockpit\generate.py") `
    --out (Join-Path $RepoRoot "cockpit\index.html")
$CockpitExit = $LASTEXITCODE

$CycleOut2 = Join-Path $OutRoot "daily_cycle_replay_$Stamp"
& $Python (Join-Path $RepoRoot "scripts\run_business_mvp.py") `
    --mode daily --asof $Asof --snapshot-dir $MergedDir `
    --state-dir $StateDir --output-dir $CycleOut2 `
    --info-file $InfoFile `
    --llm-activation C:\shutu\secrets\provider_activation.yaml `
    --llm-call-log C:\shutu\state\llm\llm_calls.jsonl `
    --llm-cache C:\shutu\state\llm\assessment_cache.jsonl
$ReplayExit = $LASTEXITCODE

@{
    status = "COMPLETED"
    target_session = $Target.ToString("yyyy-MM-dd")
    asof = $Asof
    update_dir = $UpdateDir
    merged_dir = $MergedDir
    cycle_exit = $CycleExit
    cycle_summary = (Join-Path $CycleOut "summary.json")
    cycle_report = (Join-Path $CycleOut "report.html")
    shadow_exit = $ShadowExit
    learning_exit = $LearningExit
    learning_shadow_exit = $LearningShadowExit
    cockpit_exit = $CockpitExit
    replay_exit = $ReplayExit
    replay_summary = (Join-Path $CycleOut2 "summary.json")
    production_git_sha = (& git -C $RepoRoot rev-parse --short HEAD)
} | ConvertTo-Json | Set-Content (Join-Path $OutRoot "acceptance_evidence.json")
Write-Host "[production] DONE — evidence in $OutRoot"
exit 0
