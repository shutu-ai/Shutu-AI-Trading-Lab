# AUTH-C production daily run (unattended). Date-AGNOSTIC: the target
# trading day is derived EVERY run from the latest snapshot + supplied
# calendar (scripts/next_trading_day.py) — no hardcoded dates.
#
# RELEASE FREEZE (M9, 2026-12-05 round): formal scheduling runs a
# FROZEN git worktree — `git worktree add --detach C:\shutu\ops_repo
# <accepted-sha>` — and the task action executes THIS script FROM that
# worktree with -ExpectedRepoSha <sha>. RepoRoot then resolves to the
# worktree itself (script-relative default below), the freeze gate
# refuses any HEAD/worktree drift before a stage runs, and cockpit
# output lands in <StateRoot>\cockpit (never inside the frozen tree).
# The old copy-deploy to C:\shutu\runs\run_production.ps1 is retired
# (AUTH_C_ENABLEMENT_PACKAGE.md carries the freeze deployment steps).
# Chain: update (AUTH-A counter) -> verified merge -> Fed fetch -> daily
# cycle (real LLM) -> fixed shadows -> learning trigger + learning_blend
# shadow -> idempotency re-run -> Cockpit refresh -> evidence.
#
# 2026-12-04 fixes (final-acceptance repair, evidence:
# artifacts/evidence/ops/2026-12-04_final_acceptance_repair/):
# 1. CATCH-UP: the old guard no-op'ed on UtcNow.Date -ne $Target, so a
#    PAST target (missed session) could never self-heal — every later
#    firing exited 0 forever. Now: future target -> no-op (weekend before
#    a Monday target), past target -> run the catch-up immediately.
# 2. EVIDENCE: $CycleExit was referenced but never assigned, so
#    acceptance_evidence.json reported cycle_exit: null. Captured now.
# 3. HONESTY (2026-12-05): the publication-wait comment claimed a 12h
#    bound; the loop was bounded by the task's ExecutionTimeLimit.
#    (2026-12-15 directive §2): the SAME-DAY publication WAIT is REMOVED
#    entirely — a same-day firing whose close+publication has not passed
#    exits NO_OP and the 23:30 evening trigger owns the D-0 decision.
#    The 06:30 morning trigger only checks/backfills COMPLETED sessions
#    and can no longer park for hours or IgnoreNew-refuse the evening
#    trigger.
#
# 2026-12-05 readiness-gate fixes (P0, evidence:
# artifacts/evidence/ops/2026-12-05_readiness_gate/):
# 4. TEMPORAL SEMANTICS (§3): the decision cycle no longer runs at the
#    firing wall clock. Catch-up firings run EVERY unprocessed session
#    oldest-first at that session's BOUNDED decision asof
#    (next_trading_day.py --session: max(prev-bar availability,
#    ET-midnight)), so a backfilled decision sees exactly the target
#    session's information frame (late-fetched info events are excluded
#    by the workflow's max(available,received)<=asof PIT gate). Data
#    collection stays ONE session per run (AUTH-A pacing unchanged).
#    Same-day firings keep the real UtcNow frame.
# 5. AUTHORIZATION BINDING (§2): CURRENT_DATA_AUTHORIZED=SIGNED is set
#    ONLY after the operator's continuous record is verified value-blind
#    against the target (kind/symbols/window/per-day budget). Any miss
#    BLOCKs (exit 5) before any stage runs.
# 6. PER-CYCLE EVIDENCE (§5): per-stamp
#    evidence/acceptance_evidence_<stamp>.json rewritten after every
#    stage (a crash leaves the last completed stage recorded), plus the
#    compat copy acceptance_evidence.json for discovery. Business
#    result (from the cycle summary) travels with the exit codes.
# 7. TEST SEAMS: -SecretsDir/-LlmStateDir/-Python redirect every
#    external touchpoint; -NowUtc injects the clock (the ONLY time
#    source is UtcNow) so offline scenario tests are deterministic.
#
# R11 WAVE-2 (2026-12-10, §5 decision/execution freshness):
# 8. RANGE CATCH-UP: the update collects the WHOLE unpublished gap in ONE
#    range request — --start stays the collect anchor (the next session
#    after the base view), --end becomes the newest session whose
#    close+publication has passed at the (possibly waited-through) now
#    (next_trading_day.py --last-session-on-or-before). A D-2/D-3 chain
#    jumps current in ONE run instead of one session per night; the
#    AUTH-A budget is unchanged (a range fetch is one request per
#    symbol; the per-trading-day ledger books the range under its end
#    date). NO_BARS aborts only when the WHOLE range returned zero rows.
# 9. DECISION TARGET RE-DERIVATION: the decision ceiling is the MERGED
#    view's window.end (what actually has collected bars), not the
#    pre-update anchor. Every session in (lastProcessed, merged-end]
#    decides oldest-first at its own BOUNDED frame; the same-day evening
#    firing keeps the REAL clock frame (target == today) so freshly
#    fetched info events can legally enter (received_at <= asof).
#    Evidence: target_session is now the DECISION target; the collection
#    range travels separately as collect_window; wrapper_schema v3.
param(
    [switch]$VerifyOnly,
    [string]$RepoRoot = "",
    [string]$SnapshotBase = "",
    [string]$DataRoot = "C:\shutu\data",
    [string]$StateDir = "C:\shutu\state\daily_r4",
    [string]$StateRoot = "C:\shutu\state",
    [string]$OutRoot = "C:\shutu\runs\production",
    [string]$SecretsDir = "C:\shutu\secrets",
    [string]$LlmStateDir = "C:\shutu\state\llm",
    [string]$R10ViewPath = "",
    [string]$GroupBooksStart = "",
    [string]$Python = "",
    [string]$ExpectedRepoSha = "",
    [datetime]$NowUtc = [datetime]::MinValue
)
$ErrorActionPreference = "Continue"
# M9 (release-freeze round): RepoRoot resolves SCRIPT-RELATIVE — the
# frozen ops worktree (a detached `git worktree` at the accepted SHA)
# runs its OWN copy of this script, so formal scheduling never depends
# on the dev worktree. When the task action passes -ExpectedRepoSha,
# the freeze gate below refuses any drift before a stage runs.
# M6 (release-freeze round): a test context must never LOAD production
# credentials — not even offline. PYTEST_CURRENT_TEST propagates to
# child processes, so a pytest-spawned wrapper that still carries any
# production-shaped root refuses HERE, before the secrets are sourced.
# Production entry points (Task Scheduler) never run under pytest, so
# the guard is invisible to the nightly flow.
if ($env:PYTEST_CURRENT_TEST) {
    $prodShaped = @($SecretsDir, $DataRoot, $StateDir, $StateRoot,
                    $OutRoot, $LlmStateDir) |
        Where-Object { $_ -like "C:\shutu*" -or $_ -like "C:/shutu*" }
    if ($prodShaped.Count -gt 0) {
        Write-Error ("TEST_CONTEXT_WITH_PRODUCTION_PATHS: refusing to run " +
            "the wrapper from a test context with production-shaped roots " +
            "($($prodShaped -join '; ')) — tests must point every root at a " +
            "temporary sandbox and use an isolated SecretsDir (M6)")
        exit 5
    }
}
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $PSScriptRoot }
if (-not $Python) { $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe" }
# C3 (R11 wave-2 §2.3): production R10 fused view consumed by the daily
# chain through the gate-preserving bridge
if (-not $R10ViewPath) {
    $R10ViewPath = Join-Path $StateRoot "r10\runtime\assessment_latest.json"
}
function UtcNow {
    if ($NowUtc -ne [datetime]::MinValue) { $NowUtc.ToUniversalTime() }
    else { (Get-Date).ToUniversalTime() }
}
. (Join-Path $SecretsDir "alpaca.env.ps1")
if (Test-Path (Join-Path $SecretsDir "deepseek.env.ps1")) {
    . (Join-Path $SecretsDir "deepseek.env.ps1")
}

$SYMBOLS = @("SPY", "QQQ")
$BUDGET = 6
$AUTH_RECORD = Join-Path $SecretsDir "continuous_data_authorization_record.json"
$ACTIVATION = Join-Path $SecretsDir "provider_activation.yaml"
$CalendarConfig = Join-Path $RepoRoot "configs\current_calendar.yaml"

# ---- run identity + evidence infrastructure (§5/§6) -----------------------
$ExecutionStartedAt = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
$Stamp = (UtcNow).ToString("yyyyMMdd_HHmmss")
$RunDir = Join-Path $OutRoot "daily_cycle_$Stamp"
$EvDir = Join-Path $OutRoot "evidence"
$EvFile = Join-Path $EvDir "acceptance_evidence_$Stamp.json"
$LogDir = Join-Path $RunDir "logs"

$S = @{
    status = "RUNNING"; exit = 0; run_mode = "NORMAL"; target = ""
    decision_asof = ""; information_available_at = ""; availability_basis = ""
    market_data_cutoff = $null; pending_execution_session = $null
    collect_start = $null; collect_end = $null
    r10_view = $null; group_books_start = $null
    sessions_decided = @(); auth_ref = $null; info_status = "NONE"
    business_result = $null; learning_verdict = $null
    shadow_sessions = @(); learning_blend_sessions = @()
    failed_optional_stages = @(); stages = [ordered]@{}
}

function Write-Evidence {
    New-Item -ItemType Directory -Force $EvDir, $OutRoot | Out-Null
    $gitSha = $null
    try { $gitSha = (& git -C $RepoRoot rev-parse --short HEAD) } catch {}
    $ev = [ordered]@{
        status = $S.status
        exit_code = $S.exit
        run_mode = $S.run_mode
        target_session = $S.target
        execution_started_at = $ExecutionStartedAt
        decision_asof = $S.decision_asof
        information_available_at = $S.information_available_at
        availability_basis = $S.availability_basis
        market_data_cutoff = $S.market_data_cutoff
        pending_execution_session = $S.pending_execution_session
        collect_window = @{ start = $S.collect_start; end = $S.collect_end }
        r10_view = $S.r10_view
        group_books_start = $S.group_books_start
        sessions_decided = $S.sessions_decided
        shadow_sessions = $S.shadow_sessions
        learning_blend_sessions = $S.learning_blend_sessions
        stages = $S.stages
        business_result = $S.business_result
        learning_verdict = $S.learning_verdict
        failed_optional_stages = $S.failed_optional_stages
        info_status = $S.info_status
        authorization_ref = $S.auth_ref
        run_dir = $RunDir
        production_git_sha = $gitSha
        wrapper_schema = "acceptance_evidence_v3"
        completed_at = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    }
    $ev | ConvertTo-Json -Depth 6 | Set-Content $EvFile -Encoding utf8
    Copy-Item $EvFile (Join-Path $OutRoot "acceptance_evidence.json") -Force
    Touch-RunLock
}

# ---- run lock (M7, release-freeze round): the ops-vs-tests mutex -----------
# A long critical stage (a live update stalling on the vendor) can hold
# the run for a long time with zero file writes — mtime-based active-run
# detection goes blind exactly there. The lock is created before any
# operational stage and heartbeat-touched at every stage/evidence
# boundary. It is NEVER deleted: staleness (>30 min without a heartbeat)
# is what marks the run idle. (2026-12-15 §2: the publication wait that
# used to park a run for hours is gone — a same-day pre-close firing
# exits NO_OP; the evening trigger owns the D-0 decision.)
# Task-vs-task overlap stays covered by the scheduler's IgnoreNew; this
# lock covers run-vs-testsuite (tests/conftest.py refuses to start a
# pytest session while the lock is fresh — tests/helpers_production_guard.py).
$LockFile = Join-Path $OutRoot "active_run.lock"
function Touch-RunLock {
    New-Item -ItemType Directory -Force $OutRoot | Out-Null
    [ordered]@{
        pid = $PID
        host = $env:COMPUTERNAME
        started_utc = $ExecutionStartedAt
        heartbeat_utc = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    } | ConvertTo-Json | Set-Content $LockFile -Encoding utf8
}

function Add-Stage {
    param([string]$Name, $Exit, [bool]$Optional, [string]$Reason = "")
    $entry = @{ exit = $Exit; optional = $Optional
                log = (Join-Path $LogDir "$Name.log") }
    if ($Reason) { $entry.reason = $Reason }
    $S.stages[$Name] = $entry
    Touch-RunLock
}

# ConvertFrom-Json auto-converts ISO-8601 strings into [datetime] and
# re-renders them in the machine's LOCAL timezone — a silent frame shift
# for asof values. Strings that cross into argv/evidence are extracted
# VERBATIM from the raw JSON text instead.
function Get-JsonStringField {
    param([string]$Text, [string]$Key)
    $m = [regex]::Match($Text, '"' + $Key + '"\s*:\s*"([^"]*)"')
    if ($m.Success) { return $m.Groups[1].Value }
    $m = [regex]::Match($Text, '"' + $Key + '"\s*:\s*(-?\d+(?:\.\d+)?)')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Invoke-Stage {
    param([string]$Name, [bool]$Optional, [string[]]$StageArgv)
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    Touch-RunLock   # stage START: a long stage must not blind the §7 gate
    & $Python @StageArgv *> (Join-Path $LogDir "$Name.log")
    $rc = $LASTEXITCODE
    Add-Stage $Name $rc $Optional
    return $rc
}

function Abort {
    param([string]$Stage, $Exit, [string]$Reason)
    Add-Stage $Stage $Exit $false $Reason
    $S.status = "ABORTED"; $S.exit = 6
    Write-Evidence
    Write-Host "[production] ABORTED at $Stage ($Reason) — evidence: $EvFile"
    exit 6
}

# ---- value-blind authorization binding (§2) -------------------------------
# Reads ONLY the record's structure (kind / symbols / window / budgets /
# authorization_ref) — never any key material, and the reason is echoed
# without record values.
function Test-AuthorizationScope {
    param([datetime]$TargetDate)
    if (-not (Test-Path $AUTH_RECORD)) {
        return @{ ok = $false; reason = "AUTHORIZATION_RECORD_MISSING" }
    }
    try {
        $rec = Get-Content $AUTH_RECORD -Raw | ConvertFrom-Json
    } catch {
        return @{ ok = $false; reason = "AUTHORIZATION_RECORD_UNREADABLE" }
    }
    if ("$($rec.kind)" -ne "continuous_trading_days") {
        return @{ ok = $false; reason = "AUTH_KIND_NOT_CONTINUOUS" }
    }
    $scope = $rec.scope
    foreach ($s in $SYMBOLS) {
        if (@($scope.symbols) -notcontains $s) {
            return @{ ok = $false; reason = "AUTH_SYMBOLS_NOT_COVERED" }
        }
    }
    try {
        $start = [datetime]::Parse("$($scope.start)").Date
        $end = [datetime]::Parse("$($scope.end)").Date
    } catch {
        return @{ ok = $false; reason = "AUTH_SCOPE_DATES_UNPARSEABLE" }
    }
    if ($TargetDate -lt $start -or $TargetDate -gt $end) {
        return @{ ok = $false; reason = "AUTH_SCOPE_NOT_COVERED" }
    }
    $perDay = 0
    $parsed = [int]::TryParse("$($scope.per_trading_day_budget)", [ref]$perDay)
    if (-not $parsed -or $perDay -lt $BUDGET) {
        return @{ ok = $false; reason = "AUTH_BUDGET_INSUFFICIENT" }
    }
    return @{ ok = $true; ref = "$($rec.authorization_ref)" }
}

# ---- resolve the latest merged view as the base ----------------------------
# pick by the manifest's actual window end (name sort is wrong —
# "research_window..." > "forward_...")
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
if (-not $base) { $base = Join-Path $DataRoot "merged\research_window_2020-07-27_2026-11-27" }

# ---- derive the target session from real state -----------------------------
$derivOut = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
    --snapshot-dir $base --calendar-config $CalendarConfig
if ($LASTEXITCODE -ne 0 -or -not $derivOut) {
    Write-Host "[production] REFUSED: cannot derive next session"
    exit 5
}
try { $next = $derivOut | ConvertFrom-Json } catch {
    Write-Host "[production] REFUSED: derivation output unparsable"
    exit 5
}
if (-not $next.next_session) {
    Write-Host "[production] REFUSED: cannot derive next session"
    exit 5
}
$Target = [datetime]::Parse($next.next_session).Date
$TargetIso = $Target.ToString("yyyy-MM-dd")
$S.target = $TargetIso

# ---- preflight (-VerifyOnly): the full unattended environment, NO network --
# verifies the authorization scope too (§2) and invokes NO stage.
if ($VerifyOnly) {
    $freezeShaOk = $null
    $freezeCleanOk = $null
    if ($ExpectedRepoSha) {
        $freezeSha = ""
        $freezeStatus = @()
        try {
            $freezeSha = (& git -C $RepoRoot rev-parse --short HEAD 2>$null)
            if ($LASTEXITCODE -ne 0) { $freezeSha = "" }
            $freezeStatus = @(& git -C $RepoRoot status --porcelain 2>$null)
            if ($LASTEXITCODE -ne 0) { $freezeStatus = @("GIT_FAILED") }
        } catch { $freezeStatus = @("GIT_FAILED") }
        $freezeShaOk = ($freezeSha -eq $ExpectedRepoSha)
        $freezeCleanOk = ($freezeStatus.Count -eq 0)
    }
    $checks = [ordered]@{
        creds_env_names = ((Test-Path Env:APCA_API_KEY_ID) -and (Test-Path Env:APCA_API_SECRET_KEY))
        creds_file = (Test-Path (Join-Path $SecretsDir "alpaca.env.ps1"))
        python = (Test-Path $Python)
        base_snapshot = (Test-Path "$base\collection_manifest.json")
        auth_a_record = (Test-Path $AUTH_RECORD)
        auth_b_activation = (Test-Path $ACTIVATION)
        calendar = (Test-Path $CalendarConfig)
        llm_state_dir_writable = $true
        git_sha = (& git -C $RepoRoot rev-parse --short HEAD)
    }
    if ($null -ne $freezeShaOk) {
        $checks.repo_sha_match = [bool]$freezeShaOk
        $checks.repo_worktree_clean = [bool]$freezeCleanOk
    }
    $auth = Test-AuthorizationScope $Target
    $checks.auth_scope_covers_target = [bool]$auth.ok
    foreach ($k in $checks.Keys) { Write-Host "[preflight] $k = $($checks[$k])" }
    if (-not $auth.ok) { Write-Host "[preflight] auth reason = $($auth.reason)" }
    if ($checks.Values -contains $false) { exit 5 }
    Write-Host "[preflight] PASS — target session: $TargetIso; no network sent"
    exit 0
}

# the lock exists only for OPERATIONAL runs — a -VerifyOnly check is not
# a run and must leave zero writes behind
Touch-RunLock

# ---- freeze gate (M9, release-freeze round) --------------------------------
# When -ExpectedRepoSha is set, the run refuses unless RepoRoot is the
# FROZEN release: HEAD equals the approved short SHA and the worktree is
# CLEAN (git status --porcelain empty). Any drift — a pull, a checkout,
# an edit left by Claude Code / Codex — BLOCKs before any stage runs:
# formal operations run the approved code, never whatever the tree
# happens to hold right now. (2026-12-15 §2: the wrapper no longer
# parks unattended — the single pre-stage gate invocation covers the
# whole run.)
function Test-FreezeGate {
    if (-not $ExpectedRepoSha) { return }
    $freezeHead = ""
    $freezeStatus = @()
    $freezeGitOk = $true
    try {
        $freezeHead = (& git -C $RepoRoot rev-parse --short HEAD 2>$null)
        if ($LASTEXITCODE -ne 0) { $freezeGitOk = $false }
        $freezeStatus = @(& git -C $RepoRoot status --porcelain 2>$null)
        if ($LASTEXITCODE -ne 0) { $freezeGitOk = $false }
    } catch { $freezeGitOk = $false }
    $freezeShaOk = ($freezeHead -eq $ExpectedRepoSha)
    $freezeCleanOk = ($freezeStatus.Count -eq 0)
    if (-not ($freezeGitOk -and $freezeShaOk -and $freezeCleanOk)) {
        $freezeReason = if (-not $freezeGitOk) { "REPO_UNREADABLE" }
                        elseif (-not $freezeShaOk) { "REPO_SHA_MISMATCH" }
                        else { "REPO_WORKTREE_DIRTY" }
        Add-Stage "freeze_check" 5 $false $freezeReason
        $S.status = "BLOCKED"; $S.exit = 5
        Write-Evidence
        Write-Host "[production] BLOCKED at freeze_check ($freezeReason; HEAD=$freezeHead expected=$ExpectedRepoSha) — evidence: $EvFile"
        exit 5
    }
    Add-Stage "freeze_check" 0 $false
}
Test-FreezeGate

# ---- authorization gate BEFORE anything runs (§2) --------------------------
$auth = Test-AuthorizationScope $Target
if (-not $auth.ok) {
    Add-Stage "authorization" 5 $false $auth.reason
    $S.status = "BLOCKED"; $S.exit = 5
    Write-Evidence
    Write-Host "[production] BLOCKED: $($auth.reason) — evidence: $EvFile"
    exit 5
}
$S.auth_ref = $auth.ref
# ONLY NOW is the current-data environment signed (the update stage's own
# gate still requires the record + exact scope match — neither substitutes
# for the other)
$env:CURRENT_DATA_AUTHORIZED = "SIGNED"

# the update must run when the target session's data is actually published:
# after 21:15 UTC on the target day (16:00 ET close + vendor publication).
$targetCloseUtc = [datetime]::Parse(($Target.ToString("yyyy-MM-dd") + "T21:15:00Z"),
    [System.Globalization.CultureInfo]::InvariantCulture,
    [System.Globalization.DateTimeStyles]::AdjustToUniversal)
# FUTURE-target guard: the scheduler fires every day; when the derived
# target is not today but a FUTURE session (weekend before a Monday
# target), exit 0 cleanly — the next firing re-derives.
if ((UtcNow).Date -lt $Target) {
    $S.status = "NO_OP"; $S.exit = 0; $S.run_mode = "NO_OP"
    Add-Stage "no_op" 0 $false ("target {0} is in the future (today {1})" -f $TargetIso, (UtcNow).ToString("yyyy-MM-dd"))
    Write-Evidence
    Write-Host "[production] target session $TargetIso is in the future (today $((UtcNow).ToString('yyyy-MM-dd'))) — nothing to do (no-op)"
    exit 0
}
# PAST target (a missed session): fall through and run the catch-up NOW —
# its close+publication moment has long passed. run_mode is provisionally
# CATCHUP here (an early abort must not report NORMAL) and is
# RE-DERIVED after the merge from the decision target (review M-5).
if ((UtcNow).Date -gt $Target) { $S.run_mode = "CATCHUP" }

# SAME-DAY PRE-CLOSE guard (directive 2026-12-15 §2): the 06:30 morning
# trigger only checks/backfills COMPLETED sessions — it must NOT wait
# for today's close. When the target is TODAY and the close+publication
# instant has not passed, exit NO_OP: the 23:30 evening trigger owns the
# D-0 decision. 错窗补跑 (a PAST target), the trading calendar and the
# PIT constraints are unchanged. The wait loop this replaces parked the
# morning instance for hours and IgnoreNew-refused the evening trigger.
if ((UtcNow).Date -eq $Target -and (UtcNow) -lt $targetCloseUtc) {
    $S.status = "NO_OP"; $S.exit = 0; $S.run_mode = "NO_OP"
    Add-Stage "no_op" 0 $false ("target {0} is today but close+publication ({1} UTC) has not passed — the evening trigger owns the D-0 decision (no same-day waiting)" -f $TargetIso, $targetCloseUtc.ToString("yyyy-MM-dd HH:mm"))
    Write-Evidence
    Write-Host "[production] target session $TargetIso is today but its close+publication has not passed — nothing to do (the evening trigger owns the D-0 decision)"
    exit 0
}

# initial evidence BEFORE any stage: a crash during a stage still leaves
# the run identity + stages-so-far (§5 per-cycle evidence)
Write-Evidence

# ---- collection-range END (R11 wave-2 §5) ----------------------------------
# The newest session whose close+publication has passed AT the (possibly
# waited-through) now. The update below collects [anchor..end] in ONE
# range request per symbol (AUTH-A budget unchanged); a behind chain
# therefore jumps current in a single run instead of one session/night.
$todayPubUtc = [datetime]::Parse(((UtcNow).Date.ToString("yyyy-MM-dd") +
    "T21:15:00Z"),
    [System.Globalization.CultureInfo]::InvariantCulture,
    [System.Globalization.DateTimeStyles]::AdjustToUniversal)
$rawEndDay = if ((UtcNow) -ge $todayPubUtc) { (UtcNow).Date }
             else { (UtcNow).Date.AddDays(-1) }
$collOut = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
    --calendar-config $CalendarConfig `
    --last-session-on-or-before ($rawEndDay.ToString("yyyy-MM-dd"))
if ($LASTEXITCODE -ne 0 -or -not $collOut) {
    Abort "collect_end" $LASTEXITCODE "COLLECT_END_FAILED"
}
$collEndStr = Get-JsonStringField "$collOut" "session"
if (-not $collEndStr) {
    Abort "collect_end" 2 "NO_PUBLISHED_SESSION_IN_SUPPLY"
}
$CollectEnd = [datetime]::Parse($collEndStr).Date
if ($CollectEnd -lt $Target) {
    Abort "collect_end" 2 "COLLECT_END_BEFORE_ANCHOR"
}
$CollectEndIso = $CollectEnd.ToString("yyyy-MM-dd")
$S.collect_start = $TargetIso
$S.collect_end = $CollectEndIso
# the fetched RANGE must stay inside the operator's signed window too
$authRange = Test-AuthorizationScope $CollectEnd
if (-not $authRange.ok) {
    Add-Stage "authorization_range" 5 $false $authRange.reason
    $S.status = "BLOCKED"; $S.exit = 5
    Write-Evidence
    Write-Host "[production] BLOCKED: $($authRange.reason) (range end $CollectEndIso) — evidence: $EvFile"
    exit 5
}
Write-Evidence

# ---- update (CRITICAL; AUTH-A counter; one RANGE request per symbol) -------
$UpdateDir = Join-Path $DataRoot "updates\$Stamp"
$rcUpdate = Invoke-Stage "update" $false @(
    (Join-Path $RepoRoot "scripts\update_market_data.py"),
    "--transport", "live",
    "--symbol", "SPY", "--symbol", "QQQ",
    "--start", $TargetIso, "--end", $CollectEndIso,
    "--budget", "$BUDGET",
    "--authorization-record", $AUTH_RECORD,
    "--output-dir", $UpdateDir,
    "--calendar-config", $CalendarConfig)
if ($rcUpdate -ne 0) { Abort "update" $rcUpdate "UPDATE_FAILED" }

# data-not-published honesty (§3.5/§4): the vendor answered OK but
# delivered ZERO rows across the WHOLE collected range — abort before
# anything downstream consumes an unchanged view as if it were fresh.
# A PARTIAL range (some sessions missing) is honest: the merged view
# ends at the newest actually-delivered session and the decision target
# re-derivation below keeps every consumer truthful about it.
$mPath = Join-Path $UpdateDir "update_manifest.json"
if (Test-Path $mPath) {
    $mRaw = Get-Content $mPath -Raw
    $rowCount = 0
    foreach ($m in [regex]::Matches($mRaw, '"row_count"\s*:\s*(\d+)')) {
        $rowCount += [int]$m.Groups[1].Value
    }
    if ($rowCount -eq 0) { Abort "update" 0 "NO_BARS_FOR_TARGET_SESSION" }
}

# ---- verified merge (CRITICAL) ---------------------------------------------
$MergedDir = Join-Path $DataRoot "merged\production_$Stamp"
$rcMerge = Invoke-Stage "merge" $false @(
    (Join-Path $RepoRoot "scripts\merge_market_data.py"),
    "--base", $base,
    "--update", (Join-Path $UpdateDir "historical_research"),
    "--output-dir", $MergedDir,
    "--calendar-config", $CalendarConfig)
if ($rcMerge -ne 0) { Abort "merge" $rcMerge "MERGE_FAILED" }

# ---- decision target: re-derived from the MERGED view (§5) -----------------
# The merged manifest's window.end is the newest session with collected
# bars — the decision ceiling for THIS run. Every session in
# (lastProcessed, end] decides oldest-first below. Evidence target_session
# is THIS value (what was actually decided through), never the pre-update
# collect anchor.
$MergedManifest = Join-Path $MergedDir "collection_manifest.json"
try {
    $mDoc = Get-Content $MergedManifest -Raw | ConvertFrom-Json
    $DecisionTarget = [datetime]::Parse("$($mDoc.window.end)").Date
} catch {
    Abort "merge" 2 "MERGED_MANIFEST_UNREADABLE"
}
if ($DecisionTarget -lt $Target) {
    Abort "merge" 2 "MERGED_VIEW_LOST_SESSIONS"
}
$DecisionTargetIso = $DecisionTarget.ToString("yyyy-MM-dd")
$S.target = $DecisionTargetIso
# run_mode: NORMAL only when the chain decided THROUGH today (the
# same-day evening flow, real-clock frame); anything ending behind
# today is CATCHUP (bounded frames), by definition
$S.run_mode = if ($DecisionTargetIso -eq (UtcNow).ToString("yyyy-MM-dd")) {
    "NORMAL" } else { "CATCHUP" }
# review M-4: WIRED marks the FILE PRESENCE; a catch-up run's bounded
# frames consume NO R10 influence (the bridge's validity gate refuses
# locked_at > asof) — the evidence says so explicitly
if ($S.run_mode -eq "CATCHUP" -and $S.r10_view -is [hashtable]) {
    $S.r10_view.note = "bounded catch-up frames consume no R10 " +
        "influence (bridge validity gate); WIRED marks file presence only"
}
Write-Evidence

# ---- information fetch (OPTIONAL). Each run fetches into its OWN dir —
# fetch_info_events refuses an existing events.jsonl, so a fixed shared
# dir would be stale forever (review finding #3). A successful fetch
# refreshes the shared file the cycle reads.
$InfoDir = Join-Path $OutRoot "info"
$InfoFile = Join-Path $InfoDir "events.jsonl"
$FetchDir = Join-Path $OutRoot "info\$Stamp"
$rcInfo = Invoke-Stage "fetch_info" $true @(
    (Join-Path $RepoRoot "scripts\fetch_info_events.py"),
    "--output-dir", $FetchDir, "--max-items", "1")

$InfoArgs = @()
if ($rcInfo -eq 0) {
    $freshEvents = Join-Path $FetchDir "events.jsonl"
    if (Test-Path $freshEvents) {
        New-Item -ItemType Directory -Force $InfoDir | Out-Null
        Copy-Item $freshEvents $InfoFile -Force
        $S.info_status = "FRESH"
        $InfoArgs = @("--info-file", $InfoFile)
    } else {
        Add-Stage "fetch_info" 2 $true "FETCH_PRODUCED_NO_EVENTS"
    }
}
if ($InfoArgs.Count -eq 0) {
    if (Test-Path $InfoFile) {
        $S.info_status = "STALE_REUSED_DISCLOSED"
        $InfoArgs = @("--info-file", $InfoFile)
    } else {
        $S.info_status = "NONE"
    }
}
# ---- C3 (R11 wave-2 §2.3): the R10 fused view joins EVERY decision cycle
# when the production view file exists; a missing file bridges NOTHING
# (the flag stays unset — honest degradation, disclosed in the evidence)
$R10Args = @()
if (Test-Path $R10ViewPath) {
    $R10Args = @("--r10-view-path", $R10ViewPath)
    $S.r10_view = @{ status = "WIRED"; path = $R10ViewPath }
} else {
    $S.r10_view = @{ status = "FILE_MISSING_DEGRADED"; path = $R10ViewPath }
}
# the LLM analyzer travels WITH its information file — the workflow
# refuses an activation without events, and dropping them together
# turns an information outage into a MOCK-fallback cycle instead of a
# critical abort (review finding #2)
$LlmArgs = @()
if ($InfoArgs.Count -gt 0) {
    $LlmArgs = @(
        "--llm-activation", $ACTIVATION,
        "--llm-call-log", (Join-Path $LlmStateDir "llm_calls.jsonl"),
        "--llm-cache", (Join-Path $LlmStateDir "assessment_cache.jsonl"))
}

# ---- session list + business progress (§5): data progress = the merged
# manifest, business progress = the workflow state — tracked independently
$targetSummaryDir = $null
$allSessions = @()
$sessionAsof = @{}
$listOut = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
    --snapshot-dir $MergedDir --calendar-config $CalendarConfig --list-sessions
$listExit = $LASTEXITCODE
if ($listExit -eq 0) {
    try { $allSessions = @(($listOut | ConvertFrom-Json).sessions) } catch {}
}
if ($listExit -ne 0 -and $S.run_mode -eq "CATCHUP") {
    Abort "list_sessions" $listExit "LIST_SESSIONS_FAILED"
}
$lastProcessed = $null
$mainProcessed = @()
$stateFile = Join-Path $StateDir "daily_state.json"
if (Test-Path $stateFile) {
    try {
        $st = Get-Content $stateFile -Raw | ConvertFrom-Json
        if ($st.processed_sessions) {
            $mainProcessed = @($st.processed_sessions)
            $lastProcessed = ($mainProcessed |
                ForEach-Object { [datetime]::Parse($_).Date } |
                Measure-Object -Maximum).Maximum
        }
    } catch { $lastProcessed = $null; $mainProcessed = @() }
}

# ---- decision cycles: ONE unified backfill loop in EVERY mode (review
# finding #1). Every unprocessed session in (lastProcessed, DecisionTarget]
# decides oldest-first; a missed session from an earlier failed night is
# recovered at its BOUNDED frame while the decision target in NORMAL mode
# (decided through today) keeps the real UtcNow frame.
foreach ($sIso in @($allSessions)) {
    $sDate = [datetime]::Parse($sIso).Date
    if ($lastProcessed -and $sDate -le $lastProcessed) { continue }
    if ($sDate -gt $DecisionTarget) { break }
    $sOut = Join-Path $RunDir "sessions\$sIso"
    if ($sIso -eq $DecisionTargetIso -and $S.run_mode -eq "NORMAL") {
        $asofS = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        $S.information_available_at = $asofS
        $S.availability_basis = "real_clock"
    } else {
        $boundedOut = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
            --snapshot-dir $MergedDir --calendar-config $CalendarConfig --session $sIso
        if ($LASTEXITCODE -ne 0) { Abort "bounded_asof_$sIso" $LASTEXITCODE "BOUNDED_ASOF_FAILED" }
        $asofS = Get-JsonStringField "$boundedOut" "decision_asof_utc"
        if (-not $asofS) { Abort "bounded_asof_$sIso" 2 "BOUNDED_ASOF_UNPARSABLE" }
        if ($sIso -eq $DecisionTargetIso) {
            $S.information_available_at = Get-JsonStringField "$boundedOut" "information_available_at"
            $S.availability_basis = Get-JsonStringField "$boundedOut" "availability_basis"
        }
    }
    $cycleArgv = @(
        (Join-Path $RepoRoot "scripts\run_business_mvp.py"),
        "--mode", "daily", "--asof", $asofS,
        "--snapshot-dir", $MergedDir,
        "--state-dir", $StateDir, "--output-dir", $sOut
    ) + $InfoArgs + $LlmArgs + $R10Args
    $rcCycle = Invoke-Stage "daily_cycle_$sIso" $false $cycleArgv
    if ($rcCycle -ne 0) { Abort "daily_cycle_$sIso" $rcCycle "CYCLE_FAILED" }
    $S.sessions_decided += $sIso
    $sessionAsof[$sIso] = $asofS
    if ($sIso -eq $DecisionTargetIso) {
        $S.decision_asof = $asofS
        $targetSummaryDir = $sOut
    }
}
if (-not $targetSummaryDir) {
    if ($S.run_mode -eq "NORMAL" -and @($allSessions).Count -eq 0) {
        # list-sessions unavailable on a normal night: legacy single-cycle
        # fallback for the target at the real clock (honest, no backfill)
        $asofS = (UtcNow).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        $S.information_available_at = $asofS
        $S.availability_basis = "real_clock"
        $sOut = Join-Path $RunDir "sessions\$DecisionTargetIso"
        $cycleArgv = @(
            (Join-Path $RepoRoot "scripts\run_business_mvp.py"),
            "--mode", "daily", "--asof", $asofS,
            "--snapshot-dir", $MergedDir,
            "--state-dir", $StateDir, "--output-dir", $sOut
        ) + $InfoArgs + $LlmArgs + $R10Args
        $rcCycle = Invoke-Stage "daily_cycle_$DecisionTargetIso" $false $cycleArgv
        if ($rcCycle -ne 0) { Abort "daily_cycle_$DecisionTargetIso" $rcCycle "CYCLE_FAILED" }
        $S.sessions_decided += $DecisionTargetIso
        $sessionAsof[$DecisionTargetIso] = $asofS
        $S.decision_asof = $asofS
        $targetSummaryDir = $sOut
    } else {
        Abort "daily_cycle" 2 "TARGET_SESSION_NOT_IN_MERGED_SESSIONS"
    }
}

# ---- business result from the target session's summary (§4) ----------------
$summaryPath = Join-Path $targetSummaryDir "summary.json"
if (Test-Path $summaryPath) {
    try {
        $sumRaw = Get-Content $summaryPath -Raw
        $cutBlock = [regex]::Match($sumRaw,
            '"data_cut_utc"\s*:\s*\{[^}]*\}').Value
        $cut = Get-JsonStringField $cutBlock "SPY"
        if (-not $cut) { $cut = Get-JsonStringField $cutBlock "QQQ" }
        $S.market_data_cutoff = $cut
        $aiProvider = "REAL:DEEPSEEK"
        if ($LlmArgs.Count -eq 0) { $aiProvider = "MOCK_FALLBACK_NO_INFO" }
        $S.business_result = @{
            cycle_id = (Get-JsonStringField $sumRaw "cycle_id")
            action = (Get-JsonStringField $sumRaw "action")
            decision_status = (Get-JsonStringField $sumRaw "decision_status")
            session_date = (Get-JsonStringField $sumRaw "session_date")
            pending_open = (Get-JsonStringField $sumRaw "pending_open")
            ai_provider = $aiProvider
        }
        Copy-Item $summaryPath (Join-Path $RunDir "summary.json") -Force
    } catch {
        $S.business_result = @{ error = "SUMMARY_UNPARSABLE" }
    }
}
# a PENDING decision names its fill session: the next snapshot session
# strictly after the decision session (the workflow executes it there)
$decisionStatus = [string]$S.business_result.decision_status
if ($decisionStatus -eq "PENDING" -and @($allSessions).Count -gt 0) {
    $nextFill = @($allSessions |
        Where-Object { [datetime]::Parse($_).Date -gt $DecisionTarget } |
        Select-Object -First 1)
    $S.pending_execution_session = if ($nextFill) { [string]$nextFill[0] } else { $null }
}
Write-Evidence

# ---- book recovery candidates (D, release-freeze round) --------------------
# The main account's decided sessions (its processed list, all runs) plus
# this run's decisions; bounded to the merged session list and the target.
# Recovery candidates are bounded by REAL main-account progress — never
# the snapshot's full history.
function Get-BookStateSessions {
    param([string]$BookDir)
    $f = Join-Path $BookDir "daily_state.json"
    if (Test-Path $f) {
        try {
            $b = Get-Content $f -Raw | ConvertFrom-Json
            if ($b.processed_sessions) { return @($b.processed_sessions) }
        } catch { return @() }
    }
    return @()
}
$candidates = @(@($mainProcessed) + @($S.sessions_decided) |
    Sort-Object -Unique)
if (@($allSessions).Count -gt 0) {
    $candidates = @($candidates | Where-Object {
        @($allSessions) -contains $_ -and
        ([datetime]::Parse($_).Date) -le $DecisionTarget })
} else {
    $candidates = @($candidates | Where-Object {
        ([datetime]::Parse($_).Date) -le $DecisionTarget })
}
# bounded asof per recovery candidate (reuse the cycle loop's
# derivations). NON-ABORTING by design (final-review finding): a
# candidate whose asof cannot be derived — e.g. a calendar revision
# reclassified an already-decided session — is skipped for that stage
# this night and disclosed; a hard abort here would wedge every later
# night at ABORTED(6) (the book never gains the session) AFTER the
# night's critical budget was spent. The OPTIONAL-stage failure
# machinery (PARTIAL) carries the disclosure instead.
$script:RecoveryAsofFailed = @()
function Complete-SessionAsof {
    param([string[]]$Needed)
    $ok = @()
    foreach ($cIso in @($Needed)) {
        if (-not $sessionAsof.ContainsKey($cIso)) {
            $boundedOut = & $Python (Join-Path $RepoRoot "scripts\next_trading_day.py") `
                --snapshot-dir $MergedDir --calendar-config $CalendarConfig --session $cIso
            if ($LASTEXITCODE -ne 0) {
                $script:RecoveryAsofFailed += $cIso
                Write-Host "[production] recovery asof for $cIso unavailable (exit $LASTEXITCODE) — book skips this session this night"
                continue
            }
            $asofC = Get-JsonStringField "$boundedOut" "decision_asof_utc"
            if (-not $asofC) {
                $script:RecoveryAsofFailed += $cIso
                Write-Host "[production] recovery asof for $cIso unparsable — book skips this session this night"
                continue
            }
            $sessionAsof[$cIso] = $asofC
        }
        $ok += $cIso
    }
    return $ok
}

# ---- fixed-strategy shadow accounts (OPTIONAL): invoked for every
# candidate session ANY fixed book lacks — today's decisions AND
# sessions an earlier run decided whose shadow stage failed/crashed
# (a book left behind would otherwise never catch up: today's loop used
# to cover only current-run decisions). A session present in EVERY book
# is not re-invoked; apply_decision is idempotent per session, so any
# residual overlap stays a harmless replay. In a multi-session catch-up
# the books must not skip the backfilled sessions (review finding #4).
$shadowWorst = 0
$shadowLog = Join-Path $LogDir "shadow_accounts.log"
$fixedHave = $null
$shadowRootDir = Join-Path $StateRoot "shadow"
if (Test-Path $shadowRootDir) {
    foreach ($d in Get-ChildItem $shadowRootDir -Directory) {
        if ($d.Name -eq "learning_blend" -or $d.Name -like "group_*") {
            continue   # the blend and the wave-2 group books are not
                       # fixed-strategy shadows — folding them into the
                       # have-intersection collapses it and sweeps the
                       # whole history nightly (review I-2)
        }
        $have = Get-BookStateSessions $d.FullName
        if ($null -eq $fixedHave) { $fixedHave = $have }
        else { $fixedHave = @($fixedHave | Where-Object { $have -contains $_ }) }
    }
}
if ($null -eq $fixedHave) { $fixedHave = @() }
$shadowNeeded = @($candidates | Where-Object { @($fixedHave) -notcontains $_ })
$script:RecoveryAsofFailed = @()
$shadowDerived = @(Complete-SessionAsof $shadowNeeded)
$S.shadow_sessions = $shadowDerived
foreach ($sIso in $shadowDerived) {
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    & $Python (Join-Path $RepoRoot "scripts\run_shadow_accounts.py") `
        --snapshot-dir $MergedDir --asof $sessionAsof[$sIso] `
        --state-root (Join-Path $StateRoot "shadow") `
        --output-root (Join-Path $RunDir "shadow\$sIso") *>> $shadowLog
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { $shadowWorst = $rc }
}
if ($script:RecoveryAsofFailed.Count -gt 0) {
    # an underivable recovery candidate is an optional-stage failure
    # (PARTIAL contract) — the books must not wedge the run
    $shadowWorst = 8
    Add-Stage "shadow_accounts" $shadowWorst $true `
        ("RECOVERY_ASOF_UNAVAILABLE({0})" -f ($script:RecoveryAsofFailed -join ','))
} else {
    Add-Stage "shadow_accounts" $shadowWorst $true
}

# ---- learning trigger (OPTIONAL; NOT_DUE is a legal no-op) ------------------
$rcLearning = Invoke-Stage "learning_trigger" $true @(
    (Join-Path $RepoRoot "scripts\run_learning_daily.py"),
    "--snapshot-dir", $MergedDir,
    "--today", $DecisionTargetIso,
    "--state-dir", (Join-Path $StateRoot "learning"))
# the trigger's verdict (DUE / NOT_DUE / idempotent no-op) is a business
# FACT recorded in the evidence — never a pass/fail signal by itself
$learningLog = Join-Path $LogDir "learning_trigger.log"
if (Test-Path $learningLog) {
    $m = [regex]::Match((Get-Content $learningLog -Raw),
        '"verdict"\s*:\s*"([^"]+)"')
    if ($m.Success) { $S.learning_verdict = $m.Groups[1].Value }
}

# ---- learning_blend shadow (OPTIONAL): independent book recovery, as
# above — the blend account catches up on the sessions IT lacks ----
$blendWorst = 0
$blendLog = Join-Path $LogDir "learning_blend_shadow.log"
$blendHave = Get-BookStateSessions (Join-Path $shadowRootDir "learning_blend")
$blendNeeded = @($candidates | Where-Object { @($blendHave) -notcontains $_ })
$script:RecoveryAsofFailed = @()
$blendDerived = @(Complete-SessionAsof $blendNeeded)
$S.learning_blend_sessions = $blendDerived
foreach ($sIso in $blendDerived) {
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    & $Python (Join-Path $RepoRoot "scripts\run_learning_shadow.py") `
        --snapshot-dir $MergedDir --asof $sessionAsof[$sIso] `
        --state-root (Join-Path $StateRoot "shadow") `
        --today $DecisionTargetIso *>> $blendLog
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { $blendWorst = $rc }
}
if ($script:RecoveryAsofFailed.Count -gt 0) {
    $blendWorst = 8
    Add-Stage "learning_blend_shadow" $blendWorst $true `
        ("RECOVERY_ASOF_UNAVAILABLE({0})" -f ($script:RecoveryAsofFailed -join ','))
} else {
    Add-Stage "learning_blend_shadow" $blendWorst $true
}

# ---- Group B/C books (OPTIONAL; R11 wave-2 §4): one invocation per
# session the books still LACK — this run's decisions AND any earlier
# run's session a crash left behind (review I-1). Bounded FORWARD from
# the experiment start anchor: the books accumulate from the first
# post-deployment decision point, never a historical backfill (§4
# fairness). INTERNAL_SHADOW mock accounts; a missing R10 view degrades
# Group B honestly inside the runner.
$groupWorst = 0
$groupLog = Join-Path $LogDir "group_books.log"
if (-not $GroupBooksStart) {
    $GroupBooksStart = (UtcNow).Date.ToString("yyyy-MM-dd")
}
$S.group_books_start = $GroupBooksStart
$groupHave = Get-BookStateSessions `
    (Join-Path $StateRoot "shadow\group_b_ai_fixed")
$groupNeeded = @($candidates | Where-Object {
    @($groupHave) -notcontains $_ -and $_ -ge $GroupBooksStart })
$script:RecoveryAsofFailed = @()
$groupDerived = @(Complete-SessionAsof $groupNeeded)
foreach ($sIso in $groupDerived) {
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    & $Python (Join-Path $RepoRoot "scripts\run_ai_group_books.py") `
        --snapshot-dir $MergedDir --asof $sessionAsof[$sIso] `
        --state-root (Join-Path $StateRoot "shadow") `
        --output-root (Join-Path $RunDir "groups\$sIso") `
        --r10-view-path $R10ViewPath *>> $groupLog
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { $groupWorst = $rc }
}
# §7 matched no-AI control (directive 2026-12-10): the SAME runner
# writes group_b_no_ai WITHOUT the view — Group B's exact baseline —
# so B(view) − B_no_ai is the AI influence alone (B−A is NOT: the
# Group A books run fixed rules, a different baseline). Final-review
# fixes: (1) its OWN output tree — the runner writes
# <output-root>\<session>\group_summary.json, so a shared root would
# have the twin overwrite the AI books' summary; (2) ITS OWN recovery
# set from ITS OWN daily_state.json — a twin failure must catch up the
# next night, never a permanent hole behind the AI book's progress.
$noaiHave = Get-BookStateSessions `
    (Join-Path $StateRoot "shadow\group_b_no_ai")
$noaiNeeded = @($candidates | Where-Object {
    @($noaiHave) -notcontains $_ -and $_ -ge $GroupBooksStart })
$noaiDerived = @(Complete-SessionAsof $noaiNeeded)
foreach ($sIso in $noaiDerived) {
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    & $Python (Join-Path $RepoRoot "scripts\run_ai_group_books.py") `
        --snapshot-dir $MergedDir --asof $sessionAsof[$sIso] `
        --state-root (Join-Path $StateRoot "shadow") `
        --output-root (Join-Path $RunDir "groups_noai\$sIso") `
        --b-book-name group_b_no_ai --skip-group-c *>> $groupLog
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { $groupWorst = $rc }
}
if ($script:RecoveryAsofFailed.Count -gt 0) {
    $groupWorst = 8
    Add-Stage "group_books" $groupWorst $true `
        ("RECOVERY_ASOF_UNAVAILABLE({0})" -f ($script:RecoveryAsofFailed -join ','))
} else {
    Add-Stage "group_books" $groupWorst $true
}

# ---- daily business report (OPTIONAL; R11 wave-2 §9/§10): the E4
# nine-investor-answers report regenerates EVERY night from real records
# into the ops state tree (never the frozen worktree). The schedule
# query is skipped under an injected clock (test seam — the sandbox must
# not touch the real Task Scheduler).
$CockpitOutDir = Join-Path $StateRoot "cockpit"
$ReportArgs = @(
    (Join-Path $RepoRoot "scripts\run_daily_business_report.py"),
    "--out-dir", (Join-Path $CockpitOutDir "reports"),
    "--production-root", $OutRoot,
    "--shadow-root", (Join-Path $StateRoot "shadow"),
    "--r10-state-root", (Join-Path $StateRoot "r10"),
    "--state-root", $StateRoot,
    "--cockpit-dir", $CockpitOutDir)
if ($NowUtc -ne [datetime]::MinValue) { $ReportArgs += "--no-schedule-query" }
$rcReport = Invoke-Stage "daily_business_report" $true $ReportArgs

# ---- Cockpit refresh (OPTIONAL) ---------------------------------------------
# M9: the dashboard and its schedule snapshot are OPERATIONAL OUTPUT —
# they are generated into the ops state tree (<StateRoot>\cockpit), NOT
# into the frozen worktree, whose cleanliness the freeze gate enforces.
$CockpitOutDir = Join-Path $StateRoot "cockpit"
# schedule_snapshot (OPTIONAL, 2026-12-12 defect fix): the dashboard's
# schedule panel renders cockpit/schedule_snapshot.json — a read-only query
# cache of the ShutuDailyRun task that only refresh.ps1 writes. The chain
# never ran refresh.ps1, so the snapshot had gone stale (12-07). Refresh it
# nightly via refresh.ps1 -SnapshotOnly (fail-soft, BOM-less, writes ONLY
# <OutDir>\schedule_snapshot.json; no -RepoCopy → frozen tree untouched).
# Child pwsh = the running interpreter (Store package path survives the
# task context); -NoOpen keeps the scheduled context browser-free.
# cockpit_refresh itself stays generate.py (the shimmed python stage).
$PwshExe = (Get-Process -Id $PID).Path
& $PwshExe -NoProfile -File (Join-Path $RepoRoot "cockpit\refresh.ps1") `
    -SnapshotOnly -NoOpen -OutDir $CockpitOutDir *> `
    (Join-Path $LogDir "schedule_snapshot.log")
$rcSnap = $LASTEXITCODE
Add-Stage "schedule_snapshot" $rcSnap $true
Write-Evidence

# ---- Cockpit refresh (OPTIONAL) ---------------------------------------------
# M9: the dashboard and its schedule snapshot are OPERATIONAL OUTPUT —
# they are generated into the ops state tree (<StateRoot>\cockpit), NOT
# into the frozen worktree, whose cleanliness the freeze gate enforces.
$rcCockpit = Invoke-Stage "cockpit_refresh" $true @(
    (Join-Path $RepoRoot "cockpit\generate.py"),
    "--out", (Join-Path $CockpitOutDir "index.html"),
    "--cockpit-dir", $CockpitOutDir)
Write-Evidence

# ---- idempotency replay (OPTIONAL): same target frame, same state ----------
$ReplayDir = Join-Path $RunDir "replay"
$replayArgv = @(
    (Join-Path $RepoRoot "scripts\run_business_mvp.py"),
    "--mode", "daily", "--asof", $S.decision_asof,
    "--snapshot-dir", $MergedDir,
    "--state-dir", $StateDir, "--output-dir", $ReplayDir
) + $InfoArgs + $LlmArgs + $R10Args
$rcReplay = Invoke-Stage "idempotent_replay" $true $replayArgv

# ---- final status per the declared contract (§4): never unconditional ------
# COMPLETED needs every invoked stage exit 0 AND an idempotent replay;
# any optional-stage failure (or a replay that is NOT a replay) -> PARTIAL.
$replayNotIdempotent = $false
if ($rcReplay -eq 0) {
    $replaySummary = Join-Path $ReplayDir "summary.json"
    if (Test-Path $replaySummary) {
        if ((Get-Content $replaySummary -Raw) -match '"idempotent_replay"\s*:\s*false') {
            $replayNotIdempotent = $true
        }
    } else {
        $replayNotIdempotent = $true   # a replay must produce its summary
    }
}
if ($replayNotIdempotent -and $S.stages["idempotent_replay"]) {
    $S.stages["idempotent_replay"].reason = "REPLAY_NOT_IDEMPOTENT"
}
$failedOptional = @()
foreach ($k in @($S.stages.Keys)) {
    $e = $S.stages[$k]
    if ($e.optional -and $e.exit -ne 0) { $failedOptional += $k }
}
if ($replayNotIdempotent) { $failedOptional += "idempotent_replay" }
if ($failedOptional.Count -gt 0) {
    $S.status = "PARTIAL"; $S.exit = 7
    $S.failed_optional_stages = $failedOptional
} else {
    $S.status = "COMPLETED"; $S.exit = 0
}
Write-Evidence
Write-Host "[production] DONE ($($S.status), $($S.run_mode), target $DecisionTargetIso) — evidence in $EvFile"
exit $S.exit
