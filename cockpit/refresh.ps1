# Trading Cockpit refresh entrypoint (R5-R7 D线, phase 2; productized).
#
# One command: (1) snapshot the local ShutuDailyRun scheduled task into
# cockpit\schedule_snapshot.json (fail-soft — absence renders as UNKNOWN on
# the page, never an invented state), (2) regenerate cockpit/index.html from
# the latest on-disk artifacts, then (3) open it in the default browser.
#
#   pwsh -File cockpit\refresh.ps1            # snapshot + regenerate + open
#   pwsh -File cockpit\refresh.ps1 -NoOpen    # snapshot + regenerate only
#
# M9 (release-freeze round): the generated artifacts are OPERATIONAL
# OUTPUT and default to the ops state tree (C:\shutu\state\cockpit) —
# a run from the FROZEN ops worktree must not write into it, because
# the wrapper's freeze gate enforces a CLEAN worktree. -RepoCopy
# additionally refreshes the in-repo copies (the DEV-worktree evidence
# flow; explicitly opt-in because it dirties the checkout).
#
# Read-only boundary: the Python generator only READS C:\shutu artifacts
# (SQLite via mode=ro) and writes exactly one file — <OutDir>\index.html.
# This script additionally writes only <OutDir>\schedule_snapshot.json
# (a query cache of the local Windows Task Scheduler entry), plus the
# in-repo copies when -RepoCopy is passed.
#
# EXIT CODES: 0 = report regenerated; 2 = generation failed (the old report,
# if any, is left untouched on disk).
param(
    [switch]$NoOpen,
    [switch]$RepoCopy,
    [switch]$SnapshotOnly,
    [string]$OutDir = "C:\shutu\state\cockpit",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$CockpitDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $CockpitDir
New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutFile = Join-Path $OutDir "index.html"

# --- 1) schedule snapshot (fail-soft: any failure leaves the old snapshot) ---
$TaskName = "ShutuDailyRun"
$SnapPath = Join-Path $OutDir "schedule_snapshot.json"
try {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    $info = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction Stop
    $action = @($task.Actions)[0]
    # LogonType spelling is edition-dependent (pwsh CIM renders
    # "Interactive", WinPS 5.1 renders "InteractiveToken" — same scheduler
    # fact). Normalize to the task-XML vocabulary via the numeric enum so
    # the snapshot (and the page's unattended disclosure) is stable.
    $LogonMap = @{ 0 = "None"; 1 = "Password"; 2 = "S4U"
                   3 = "InteractiveToken"; 4 = "Group"; 5 = "ServiceAccount" }
    $lt = [int]$task.Principal.LogonType
    $logonType = if ($LogonMap.ContainsKey($lt)) { $LogonMap[$lt] }
                 else { [string]$task.Principal.LogonType }
    # Honesty (readiness-gate): a DISABLED task never fires — the stored
    # NextRunTime would be stale, so null it and say why. Review finding
    # #6: scheduler State values are Ready/Running/Queued/Disabled/Unknown
    # (never the literal "Enabled"); keying on anything else would blank
    # the next run of a freshly RE-ENABLED (Ready) task.
    $nextRunTime = $null
    $nextIso = $null
    $nextRunNote = ""
    if ("$($task.State)" -notin @("Disabled")) {
        $nextRunTime = [string]$info.NextRunTime
        if ($nextRunTime) {
            try { $nextIso = ([DateTime]$nextRunTime).ToString("yyyy-MM-ddTHH:mm:ss") } catch { $nextIso = $null }
        }
        $nextRunNote = "derived from Get-ScheduledTaskInfo (task State=$($task.State) — fires per trigger)"
    } else {
        $nextRunNote = ("task State={0} — scheduler will not fire; stored " +
                        "NextRunTime nulled as stale") -f $task.State
    }
    $snap = [ordered]@{
        task_name     = $TaskName
        status        = [string]$task.State
        next_run_time = $nextRunTime
        next_run_iso  = $nextIso
        next_run_note = $nextRunNote
        last_run_time = [string]$info.LastRunTime
        last_result   = [string]$info.LastTaskResult
        task_to_run   = (@($action.Execute) + @($action.Arguments) -join " ").Trim()
        # 2026-12-04 repair: run identity + unattended-relevant settings
        # (P0-4 verification facts — verbatim scheduler metadata, never
        # inferred)
        principal_id  = [string]$task.Principal.UserId
        logon_type    = $logonType
        run_level     = [string]$task.Principal.RunLevel
        start_when_available = [bool]$task.Settings.StartWhenAvailable
        execution_time_limit = [string]$task.Settings.ExecutionTimeLimit
        multiple_instances   = [string]$task.Settings.MultipleInstances
        trigger_type  = [string]@($task.Triggers)[0].CimClass.CimClassName
        trigger_start = [string]@($task.Triggers)[0].StartBoundary
        query_utc     = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        query_source  = "Get-ScheduledTask (cockpit/refresh.ps1)"
    }
    # BOM discipline (2026-12-07 live finding): WinPS 5.1's
    # Set-Content -Encoding UTF8 writes a BOM — write BOM-less UTF-8
    # explicitly so every reader (strict or sig) sees the same bytes.
    $snapJson = $snap | ConvertTo-Json
    [System.IO.File]::WriteAllText($SnapPath, $snapJson + "`n",
        (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "[cockpit] schedule snapshot written: $SnapPath"
} catch {
    Write-Host "[cockpit] schedule snapshot unavailable ($($_.Exception.Message)) — page will show UNKNOWN"
}

# --- 2) regenerate the dashboard ---
# -SnapshotOnly (nightly chain, 2026-12-12): write the schedule query cache
# and skip regeneration — run_production's cockpit_refresh stage regenerates
# separately, so the nightly chain never double-generates.
if ($SnapshotOnly) { exit 0 }

# Prefer the repo venv python (as daily_run.ps1 does), else any `python`.
if (-not $Python) {
    $Venv = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $Venv) {
        $Python = $Venv
    } else {
        $ParentVenv = Join-Path (Split-Path -Parent $RepoRoot) ".venv\Scripts\python.exe"
        if (Test-Path $ParentVenv) { $Python = $ParentVenv } else { $Python = "python" }
    }
}

Write-Host "[cockpit] regenerating with $Python"
& $Python (Join-Path $CockpitDir "generate.py") --out $OutFile --cockpit-dir $OutDir
$exit = $LASTEXITCODE
if ($exit -ne 0) {
    Write-Error "[cockpit] generation failed (exit=$exit) — previous report left untouched"
    exit 2
}
Write-Host "[cockpit] refreshed: $OutFile"

# -RepoCopy: refresh the in-repo evidence copies (DEV worktree flow only —
# running this from the frozen ops worktree would dirty it)
if ($RepoCopy) {
    Copy-Item $SnapPath (Join-Path $CockpitDir "schedule_snapshot.json") -Force
    Copy-Item $OutFile (Join-Path $CockpitDir "index.html") -Force
    Write-Host "[cockpit] repo evidence copies refreshed"
}

if (-not $NoOpen) {
    Start-Process $OutFile
}
exit 0
