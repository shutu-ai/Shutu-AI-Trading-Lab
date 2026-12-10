# R10 runtime production wrapper (directive 2026-12-10 §2/§3; scheduling
# package R10_RUNTIME_SCHEDULING_PACKAGE_2026-12-10.md §1 — the thin
# frozen-tree wrapper it calls for).
#
# Freeze discipline mirrors run_production.ps1: the scheduled task runs
# THIS script FROM the frozen ops worktree (C:\shutu\ops_repo) with
# -ExpectedRepoSha <sha>; the freeze gate refuses HEAD/worktree drift
# before anything runs. The python entry binds the AUTHORIZED production
# state root itself (--production — the ProductionStateRoot gate); this
# wrapper NEVER passes --state-root.
#
# Modes:
#   -VerifyOnly   value-blind preflight, zero writes, no network
#   -Once         the bounded probe: ONE tick, evidence JSON, exit
#   (default)     continuous: run_forever until the STOP stopfile
#
# Evidence: <RunsRoot>\evidence\r10_runtime_evidence_<stamp>.json
# (+ compat copy r10_runtime_evidence.json), schema r10_runtime_evidence_v1.
# Secret VALUES are never read or printed — the preflight checks names,
# presence and record STRUCTURE only (kind/scope keys), never contents.
param(
    [switch]$VerifyOnly,
    [switch]$Once,
    [string]$RepoRoot = "",
    [string]$StateRoot = "C:\shutu\state\r10",
    [string]$RunsRoot = "C:\shutu\runs\r10",
    [string]$SecretsDir = "C:\shutu\secrets",
    [string]$Python = "",
    [string]$ExpectedRepoSha = "",
    [datetime]$NowUtc = [datetime]::MinValue
)
$ErrorActionPreference = "Continue"
# M6-equivalent: a test context never runs the wrapper against
# production-shaped roots (same discipline as the daily wrapper)
if ($env:PYTEST_CURRENT_TEST) {
    $prodShaped = @($StateRoot, $RunsRoot, $SecretsDir) |
        Where-Object { $_ -like "C:\shutu*" -or $_ -like "C:/shutu*" }
    if ($prodShaped.Count -gt 0) {
        Write-Error ("TEST_CONTEXT_WITH_PRODUCTION_PATHS: refusing to run " +
            "the R10 wrapper from a test context with production-shaped " +
            "roots ($($prodShaped -join '; ')) — tests must point every " +
            "root at a temporary sandbox (M6)")
        exit 5
    }
}
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
if (-not $Python) { $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe" }
# credentials travel ONLY through environment variables (value-blind):
# a scheduled task starts with a bare environment, so the wrapper
# dot-sources the operator's secret loaders BEFORE anything runs.
# Values are never printed, echoed, or logged.
if (Test-Path (Join-Path $SecretsDir "alpaca.env.ps1")) {
    . (Join-Path $SecretsDir "alpaca.env.ps1")
}
if (Test-Path (Join-Path $SecretsDir "deepseek.env.ps1")) {
    . (Join-Path $SecretsDir "deepseek.env.ps1")
}

function UtcNow {
    if ($NowUtc -ne [datetime]::MinValue) { $NowUtc.ToUniversalTime() }
    else { (Get-Date).ToUniversalTime() }
}

$Mode = if ($VerifyOnly) { "VERIFY_ONLY" } elseif ($Once) { "PROBE" }
        else { "CONTINUOUS" }
$Stamp = (UtcNow).ToString("yyyyMMdd_HHmmss")
$EvDir = Join-Path $RunsRoot "evidence"
$LogDir = Join-Path $RunsRoot "logs"
$EvFile = Join-Path $EvDir "r10_runtime_evidence_$Stamp.json"
$StreamRecord = Join-Path $StateRoot "auth\stream_auth_a_rt_batch2_record.json"
$SourcesDir = Join-Path $StateRoot "auth\sources"
$Activation = Join-Path $RepoRoot "configs\provider_activation_r10.yaml"
$CalendarConfig = Join-Path $RepoRoot "configs\current_calendar.yaml"
$PidLock = Join-Path $StateRoot "runtime\runtime.pid"
$StopAll = Join-Path $StateRoot "runtime\STOP_ALL"

function Get-FileSha256 {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return $null }
    try {
        return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLower()
    } catch { return $null }
}

function Write-Evidence {
    param([int]$Exit, [hashtable]$Tick)
    New-Item -ItemType Directory -Force $EvDir, $LogDir | Out-Null
    $gitSha = $null
    try { $gitSha = (& git -C $RepoRoot rev-parse --short HEAD 2>$null) } catch {}
    $assessment = Join-Path $StateRoot "runtime\assessment_latest.json"
    $heartbeat = Join-Path $StateRoot "runtime\heartbeat.json"
    $ledger = Join-Path "C:\shutu\state\llm" "budget.sqlite3"
    $ev = [ordered]@{
        wrapper_schema = "r10_runtime_evidence_v1"
        mode = $Mode
        pid = $PID
        exit_code = $Exit
        state_root = $StateRoot
        runs_root = $RunsRoot
        repo_sha = $gitSha
        expected_repo_sha = $ExpectedRepoSha
        started_utc = $Stamp
        completed_utc = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        tick = $Tick
        assessment_latest = @{
            present = (Test-Path $assessment)
            mtime_utc = if (Test-Path $assessment) {
                (Get-Item $assessment).LastWriteTimeUtc.ToString(
                    "yyyy-MM-dd'T'HH:mm:ss'Z'") } else { $null }
            sha256 = Get-FileSha256 $assessment
        }
        heartbeat = @{
            present = (Test-Path $heartbeat)
            mtime_utc = if (Test-Path $heartbeat) {
                (Get-Item $heartbeat).LastWriteTimeUtc.ToString(
                    "yyyy-MM-dd'T'HH:mm:ss'Z'") } else { $null }
        }
        ledger = @{
            # size/mtime only — an honest read-only proxy; the row-level
            # delta is verified by the deployment audit (mode=ro queries)
            budget_sqlite3_size = if (Test-Path $ledger) {
                (Get-Item $ledger).Length } else { $null }
            budget_sqlite3_mtime_utc = if (Test-Path $ledger) {
                (Get-Item $ledger).LastWriteTimeUtc.ToString(
                    "yyyy-MM-dd'T'HH:mm:ss'Z'") } else { $null }
        }
    }
    $ev | ConvertTo-Json -Depth 6 | Set-Content $EvFile -Encoding utf8
    Copy-Item $EvFile (Join-Path $EvDir "r10_runtime_evidence.json") -Force
    Write-Host "[r10-runtime] evidence: $EvFile"
}

# ---- value-blind preflight (§5.1 of the scheduling package) --------------
# reads ONLY existence + STRUCTURE (key names) — never any credential value
function Test-Preflight {
    $checks = [ordered]@{}
    $checks.alpaca_creds_env_names = (
        (Test-Path Env:APCA_API_KEY_ID) -and
        (Test-Path Env:APCA_API_SECRET_KEY))
    $checks.deepseek_creds_env_name = (Test-Path Env:DEEPSEEK_API_KEY)
    $checks.python_exists = Test-Path $Python
    $checks.state_parent_exists = (Test-Path (Split-Path -Parent $StateRoot))
    $checks.stream_auth_record_present = Test-Path $StreamRecord
    $checks.stream_auth_record_structure = $false
    if ($checks.stream_auth_record_present) {
        try {
            $rec = Get-Content $StreamRecord -Raw | ConvertFrom-Json
            $props = @($rec.PSObject.Properties.Name)
            $scopeProps = @()
            if ($props -contains "scope" -and $null -ne $rec.scope) {
                $scopeProps = @($rec.scope.PSObject.Properties.Name)
            }
            # structural facts only — key NAMES, never values. BOTH
            # record shapes are legitimate: batch-1 (flat scope.symbols)
            # and batch-2 (scope.existing / scope.added — the production
            # record). The real symbol-coverage validation stays on the
            # python side (parse_stream_authorization_record).
            $shapeOk = ($scopeProps -contains "symbols") -or
                (($scopeProps -contains "existing") -and
                 ($scopeProps -contains "added"))
            $refOk = ($props -contains "authorization_ref") -or
                ($props -contains "schema")   # batch-2 carries a schema
                                                  # marker, not a flat ref
            $checks.stream_auth_record_structure =
                $refOk -and
                ($props -contains "scope") -and
                $shapeOk -and
                ($scopeProps -contains "feed") -and
                ($scopeProps -contains "start") -and
                ($scopeProps -contains "end")
        } catch { $checks.stream_auth_record_structure = $false }
    }
    $checks.source_auth_dir_present = (Test-Path $SourcesDir)
    $checks.deepseek_activation_present = (
        (Test-Path $Activation) -and
        ((Get-Item $Activation).Length -gt 0))
    $checks.calendar_supply_present = (Test-Path $CalendarConfig)
    $checks.emergency_stop_absent = (-not (Test-Path $StopAll))
    $checks.no_live_single_instance_lock = $true
    if (Test-Path $PidLock) {
        try {
            $oldPid = [int]((Get-Content $PidLock -Raw).Trim())
            if (Get-Process -Id $oldPid -ErrorAction SilentlyContinue) {
                $checks.no_live_single_instance_lock = $false
                Write-Host "[preflight] single-instance lock held by LIVE pid $oldPid (ALREADY_RUNNING)"
            }
        } catch { }   # stale/garbage lock — python's guard takes over
    }
    if ($ExpectedRepoSha) {
        $head = ""
        $status = @()
        try {
            $head = (& git -C $RepoRoot rev-parse --short HEAD 2>$null)
            if ($LASTEXITCODE -ne 0) { $head = "" }
            $status = @(& git -C $RepoRoot status --porcelain 2>$null)
            if ($LASTEXITCODE -ne 0) { $status = @("GIT_FAILED") }
        } catch { $status = @("GIT_FAILED") }
        $checks.repo_sha_match = ($head -eq $ExpectedRepoSha)
        $checks.repo_worktree_clean = ($status.Count -eq 0)
        if (-not $checks.repo_sha_match) {
            Write-Host "[preflight] freeze: HEAD=$head expected=$ExpectedRepoSha"
        }
    }
    foreach ($k in $checks.Keys) {
        Write-Host "[preflight] $k = $($checks[$k])"
    }
    if ($checks.Values -contains $false) { return $false }
    return $true
}

if ($VerifyOnly) {
    $ok = Test-Preflight
    if (-not $ok) {
        Write-Host "[r10-runtime] VERIFY_ONLY: FAIL (exit 5)"
        exit 5
    }
    Write-Host "[r10-runtime] VERIFY_ONLY: PASS — no network sent, zero writes"
    exit 0
}

# ---- operational modes: freeze gate first, then evidence on every exit ---
if ($ExpectedRepoSha) {
    $gitOk = $true
    $head = ""
    $status = @()
    try {
        $head = (& git -C $RepoRoot rev-parse --short HEAD 2>$null)
        if ($LASTEXITCODE -ne 0) { $gitOk = $false; $head = "" }
        $status = @(& git -C $RepoRoot status --porcelain 2>$null)
        if ($LASTEXITCODE -ne 0) { $gitOk = $false; $status = @() }
    } catch { $gitOk = $false }
    if (-not $gitOk) {
        # FAIL-CLOSED (final review #4): a failed git call must never
        # read as a clean tree — a held index.lock while rev-parse
        # still answers would otherwise launch the runtime on an
        # unverified tree (the daily wrapper's Test-FreezeGate pattern)
        Write-Evidence 5 @{}
        Write-Host "[r10-runtime] BLOCKED at freeze_check (REPO_UNREADABLE) — evidence: $EvFile"
        exit 5
    }
    if (($head -ne $ExpectedRepoSha) -or ($status.Count -gt 0)) {
        $reason = if ($head -ne $ExpectedRepoSha) { "REPO_SHA_MISMATCH" }
                  else { "REPO_WORKTREE_DIRTY" }
        Write-Evidence 5 @{}
        Write-Host "[r10-runtime] BLOCKED at freeze_check ($reason) — evidence: $EvFile"
        exit 5
    }
}

if (-not (Test-Preflight)) {
    Write-Evidence 5 @{}
    Write-Host "[r10-runtime] BLOCKED at preflight — evidence: $EvFile"
    exit 5
}

$PyArgs = @((Join-Path $RepoRoot "scripts\run_r10_runtime.py"), "--production")
if ($Once) { $PyArgs += "--once" }
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Log = Join-Path $LogDir "$Mode`_$Stamp.log"
& $Python @PyArgs *> $Log
$rc = $LASTEXITCODE

# parse the tick JSON (python stdout) for the evidence record — verbatim
# fields only; an unparsable stdout records tick = null (honest)
$Tick = $null
$raw = ""
try { $raw = (Get-Content $Log -Raw) } catch { }
if ($raw) {
    $m = [regex]::Match($raw, '\{.*\}', 'Singleline')
    if ($m.Success) {
        try {
            $parsed = $m.Value | ConvertFrom-Json
            $Tick = @{
                phase = "$($parsed.phase)"
                stream_state = "$($parsed.stream_state)"
                analyses_triggered = "$($parsed.analyses_triggered)"
                tick_index = "$($parsed.tick_index)"
            }
            if ($parsed.stops) { $Tick.stops = (@($parsed.stops) -join ",") }
        } catch { $Tick = $null }
    }
}
Write-Evidence $rc $Tick
Write-Host "[r10-runtime] $Mode exit $rc — log: $Log"
exit $rc
