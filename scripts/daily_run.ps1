# Shutu AI Trading Lab — daily operational runner (Windows 11 / PowerShell 7+)
# Task BUSINESS-V03-OPERATIONAL-ACTIVATION-20261127-R1 T3-D.
#
# USAGE (single manual run first — this is the acceptance path):
#   pwsh -File scripts\daily_run.ps1 -Asof 2026-11-27T22:00:00Z `
#        -SnapshotDir C:\shutu\data\historical_research `
#        -StateDir    C:\shutu\state\daily `
#        -OutputDir   C:\shutu\runs\2026-11-27
#
# SCHEDULED-DAILY (schtasks) — install ONLY after the operator has
# separately authorized (1) sustained scheduling and (2) the data-update
# authorization. Task doc §8 card C. Example registration:
#   schtasks /Create /TN "ShutuDailyRun" /SC DAILY /ST 22:30 /TR ^
#     "pwsh -File C:\dev-projects\Shutu-AI-Trading-Lab\scripts\daily_run.ps1 ^
#      -SnapshotDir C:\shutu\data\historical_research ^
#      -StateDir C:\shutu\state\daily -OutputDir C:\shutu\runs ^
#      -Update -UpdateRecord C:\shutu\secrets\current_data_authorization_record.json" ^
#      /RU "$env:USERNAME"
# (fixed 22:30 local is a PREP EXAMPLE only — the operator must derive
# the real trigger from the America/New_York session calendar incl. DST
# and 13:00 ET early closes before installing anything.)
# DISABLE / STOP (the uninstall pair):
#   schtasks /Change /TN "ShutuDailyRun" /DISABLE
#   schtasks /End /TN "ShutuDailyRun"
# The script derives --asof from the current UTC time when not passed.
#
# EXIT CODES (do NOT read 0 as "a trade happened"):
#   0 = cycle completed (action may be PENDING / NO_TRADE / EXECUTED /
#       REJECTED / CALENDAR_BLOCKED — read summary.json .action)
#   2 = usage / argument refusal (fail-closed)
#   4 = HALT (state reconciliation failed; operator decision required)
#   5 = infrastructure failure (missing venv / snapshot dir)
#   6 = data update or merge failed (-Update flow; cycle NOT run —
#       stale/missing data must never silently drive decisions)
#
# -Update flow (REAL-OPERATION-FIRST-RUN-20261128-R1 B线): incremental
# update -> verified merge -> daily cycle on the MERGED namespace.
#   pwsh -File scripts\daily_run.ps1 -SnapshotDir C:\shutu\data\historical_research `
#        -StateDir C:\shutu\state\daily -OutputDir C:\shutu\runs\<date> `
#        -Update -UpdateRecord C:\shutu\secrets\current_data_authorization_record.json `
#        [-UpdateStart 2026-01-01] [-UpdateEnd 2026-11-27] [-DataRoot C:\shutu\data]
# The update step itself enforces CURRENT_DATA_AUTHORIZED=SIGNED (the
# operator pre-sets it in the environment — this script never sets it)
# plus scope-matched record validation; update and merge each write to
# a FRESH timestamped directory (never in-place). Without -Update the
# cycle runs on the given snapshot exactly as before.
#
# Honesty: the mock account PnL is not strategy effectiveness; real
# broker orders are 0; forward days are counted only from genuinely
# observed sessions (REPLAY_MOCK where applicable).
param(
    [string]$Asof = "",
    [Parameter(Mandatory = $true)][string]$SnapshotDir,
    [string]$StateDir = "C:\shutu\state\daily",
    [Parameter(Mandatory = $true)][string]$OutputDir,
    [string]$InfoFile = "",
    [string]$RepoRoot = "",
    [switch]$Update,
    [string]$UpdateRecord = "",
    [string]$UpdateStart = "",
    [string]$UpdateEnd = "",
    # R4 T1.3: FIXED roots (never derived from SnapshotDir). The only
    # override is these explicit parameters — one controlled entry.
    [string]$DataRoot = "C:\shutu\data",
    [string]$StateRoot = "C:\shutu\state",
    [string]$LLMActivation = "",
    [switch]$FetchInfo,
    [switch]$Shadow,
    [switch]$Learning,
    [switch]$LearningShadow
)

$ErrorActionPreference = "Stop"

# --- resolve repo root & venv -------------------------------------------------
if (-not $RepoRoot) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    # fall back to the launcher-created venv at the repo root of the
    # main checkout when running from a worktree
    $Alt = Get-ChildItem -Path (Join-Path $RepoRoot "..") -Filter ".venv" `
        -Directory -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($Alt) { $VenvPython = Join-Path $Alt.FullName "Scripts\python.exe" }
}
if (-not (Test-Path $VenvPython)) {
    Write-Error "venv python not found under $RepoRoot — create it first: py -3.13 -m venv .venv; .\.venv\Scripts\pip install -e '.[dev]'"
    exit 5
}
if (-not (Test-Path $SnapshotDir)) {
    Write-Error "snapshot dir not found: $SnapshotDir (run collect_historical_snapshot.py first)"
    exit 5
}

# --- derive asof from current UTC when not supplied ---------------------------
if (-not $Asof) {
    $Asof = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    Write-Host "[daily_run] asof not supplied; using current UTC: $Asof"
}

# --- -Update flow: incremental update -> verified merge -----------------------
if ($Update) {
    if (-not $UpdateRecord -or -not (Test-Path $UpdateRecord)) {
        Write-Error "-Update requires -UpdateRecord <operator authorization record JSON> (existing file)."
        exit 2
    }
    if (-not $DataRoot) {
        # default: sibling of the base snapshot dir (C:\shutu\data)
        $DataRoot = $DataRoot   # fixed root (R4 T1.3; no SnapshotDir derivation)
    }
    $Stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
    $UpdateDir = Join-Path $DataRoot "updates\$Stamp"
    $MergedDir = Join-Path $DataRoot "merged\$Stamp"

    Write-Host "[daily_run] step 1/2: incremental update -> $UpdateDir"
    $UpdateArgs = @(
        (Join-Path $RepoRoot "scripts\update_market_data.py"),
        "--symbol", "SPY", "--symbol", "QQQ",
        "--transport", "live",
        "--authorization-record", $UpdateRecord,
        "--output-dir", $UpdateDir
    )
    if ($UpdateStart -and $UpdateEnd) {
        $UpdateArgs += @("--start", $UpdateStart, "--end", $UpdateEnd)
    }
    & $VenvPython @UpdateArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Warning ("data update failed (exit=$LASTEXITCODE) — cycle NOT run. " +
            "exit 3 = credentials not configured; exit 4 = authorization refused " +
            "(CURRENT_DATA_AUTHORIZED=SIGNED + record scope must match).")
        exit 6
    }

    Write-Host "[daily_run] step 2/2: verified merge -> $MergedDir"
    $MergeArgs = @(
        (Join-Path $RepoRoot "scripts\merge_market_data.py"),
        "--base", $SnapshotDir,
        "--update", $UpdateDir,
        "--output-dir", $MergedDir,
        "--calendar-config", (Join-Path $RepoRoot "configs\current_calendar.yaml")
    )
    & $VenvPython @MergeArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "merge failed (exit=$LASTEXITCODE) — cycle NOT run (update data preserved at $UpdateDir)."
        exit 6
    }
    $SnapshotDir = $MergedDir
    Write-Host "[daily_run] cycle will run on merged snapshot: $SnapshotDir"
}

# --- build the command --------------------------------------------------------
$ArgList = @(
    (Join-Path $RepoRoot "scripts\run_business_mvp.py"),
    "--mode", "daily",
    "--asof", $Asof,
    "--snapshot-dir", $SnapshotDir,
    "--state-dir", $StateDir,
    "--output-dir", $OutputDir
)
# R3 B1 fix: resolve the info file FIRST (explicit -InfoFile wins, else the
# fresh fetch), and gate -LLMActivation on the RESOLVED file — gating on the
# parameter rejected `-FetchInfo -LLMActivation` even though the fetch was
# about to produce the file, and an info-source failure now degrades to
# NO_INFORMATION instead of refusing the whole cycle.
$ResolvedInfoFile = $InfoFile
if (-not $ResolvedInfoFile -and $FetchInfo) {
    if (-not $DataRoot) {
        $DataRoot = $DataRoot   # fixed root (R4 T1.3; no SnapshotDir derivation)
    }
    $InfoStamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
    $InfoDir = Join-Path $DataRoot "info\$InfoStamp"
    Write-Host "[daily_run] fetching information events -> $InfoDir"
    & $VenvPython (Join-Path $RepoRoot "scripts\fetch_info_events.py") `
        --output-dir $InfoDir --max-items 1
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "information fetch failed (exit=$LASTEXITCODE) — the cycle continues with NO_INFORMATION (the quantitative path is unaffected)."
    } else {
        $ResolvedInfoFile = Join-Path $InfoDir "events.jsonl"
    }
}
if ($ResolvedInfoFile) { $ArgList += @("--info-file", $ResolvedInfoFile) }
if ($LLMActivation) {
    if (-not $ResolvedInfoFile) {
        Write-Warning "-LLMActivation given but no information events are available (-InfoFile not passed, -FetchInfo not passed or fetch failed) — continuing WITHOUT the LLM analyzer (RULE-only, honestly labeled); pass -InfoFile to enable."
    } elseif (-not (Test-Path $LLMActivation)) {
        Write-Error "LLM activation file not found: $LLMActivation"
        exit 2
    } else {
        $ArgList += @("--llm-activation", $LLMActivation)
        # R3 B2: FIXED private persistent paths (cross-date, cross-process
        # budget + cache) unless explicitly overridden — never per-run dirs
        if (-not $DataRoot) {
            $DataRoot = $DataRoot   # fixed root (R4 T1.3; no SnapshotDir derivation)
        }
        $LlmState = Join-Path $StateRoot "llm"
        New-Item -ItemType Directory -Force -Path $LlmState | Out-Null
        $ArgList += @("--llm-call-log", (Join-Path $LlmState "llm_calls.jsonl"))
        $ArgList += @("--llm-cache", (Join-Path $LlmState "assessment_cache.jsonl"))
    }
}

Write-Host "[daily_run] $VenvPython $($ArgList -join ' ')"

# --- run (output also appended to a dated log) --------------------------------
$LogDir = Join-Path $OutputDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogPath = Join-Path $LogDir ("daily_" + (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss") + ".log")

$pending = Start-Process -FilePath $VenvPython -ArgumentList $ArgList `
    -NoNewWindow -Wait -PassThru `
    -RedirectStandardOutput $LogPath -RedirectStandardError "$LogPath.err"

Write-Host "[daily_run] exit=$($pending.ExitCode) log=$LogPath"

# --- R5 multi-strategy shadow accounts (independent, fail-soft) ---------------
if ($Shadow) {
    $ShadowAsof = if ($Asof) { $Asof } else { (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'") }
    Write-Host "[daily_run] shadow accounts (asof $ShadowAsof)"
    & $VenvPython (Join-Path $RepoRoot "scripts\run_shadow_accounts.py") `
        --snapshot-dir $SnapshotDir --asof $ShadowAsof `
        --state-root (Join-Path $StateRoot "shadow") `
        --output-root (Join-Path $OutputDir "shadow")
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "shadow accounts failed (exit=$LASTEXITCODE) — main cycle evidence unaffected"
    }
}

# --- R6 learning trigger evaluation (monthly batch; NOT_DUE is a normal outcome) ---
if ($Learning) {
    Write-Host "[daily_run] learning trigger evaluation"
    & $VenvPython (Join-Path $RepoRoot "scripts\run_learning_daily.py") `
        --snapshot-dir $SnapshotDir `
        --today ((Get-Date).ToUniversalTime().ToString("yyyy-MM-dd")) `
        --state-dir (Join-Path $StateRoot "learning")
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "learning daily failed (exit=$LASTEXITCODE) — main cycle evidence unaffected"
    }
}

# --- R6 learning-blend shadow account (independent, fail-soft) ------------------
# B线: the registered learning version's blend through its own state dir
# (shadow\learning_blend); untrained (no version yet) honestly exits 0.
if ($LearningShadow) {
    $LSAsof = if ($Asof) { $Asof } else { (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'") }
    Write-Host "[daily_run] learning-blend shadow account (asof $LSAsof)"
    & $VenvPython (Join-Path $RepoRoot "scripts\run_learning_shadow.py") `
        --snapshot-dir $SnapshotDir --asof $LSAsof `
        --state-root (Join-Path $StateRoot "shadow") `
        --output-root (Join-Path $OutputDir "shadow")
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "learning-blend shadow failed (exit=$LASTEXITCODE) — main cycle evidence unaffected"
    }
}

# --- summarize what happened (never claim a trade from exit 0) ----------------
$SummaryPath = Join-Path $OutputDir "summary.json"
if (Test-Path $SummaryPath) {
    $summary = Get-Content $SummaryPath -Raw | ConvertFrom-Json
    Write-Host ("[daily_run] action=" + $summary.action +
        " cycle=" + $summary.cycle_id +
        " replayed=" + $summary.idempotent_replay)
    Write-Host ("[daily_run] report: " + (Join-Path $OutputDir "report.html"))
    if ($summary.action -in @("PENDING", "NO_TRADE", "CALENDAR_BLOCKED")) {
        Write-Host "[daily_run] NOTE: no orders this cycle (action=$($summary.action)) — this is a normal outcome."
    }
}

switch ($pending.ExitCode) {
    4 { Write-Warning "HALT: state reconciliation failed — operator decision required (latched)." }
    5 { Write-Warning "infrastructure failure — see log." }
    2 { Write-Warning "usage refusal — fix the arguments." }
}
exit $pending.ExitCode
