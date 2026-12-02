# Trading Cockpit refresh entrypoint (R5-R7 D线, phase 2).
#
# One command: regenerate cockpit/index.html from the latest on-disk
# artifacts, then open it in the default browser.
#
#   pwsh -File cockpit\refresh.ps1            # regenerate + open
#   pwsh -File cockpit\refresh.ps1 -NoOpen    # regenerate only (for wiring,
#                                             # e.g. at the tail of a daily run)
#
# Read-only: generation only READS C:\shutu artifacts (SQLite via mode=ro)
# and writes exactly one file — cockpit\index.html. It never touches
# trading/ledger/authorization state. A-line wiring into daily_run.ps1 is
# owned by the mainline; this script only provides the entrypoint.
#
# EXIT CODES: 0 = report regenerated; 2 = generation failed (the old report,
# if any, is left untouched on disk).
param(
    [switch]$NoOpen,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$CockpitDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $CockpitDir
$OutFile = Join-Path $CockpitDir "index.html"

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
& $Python (Join-Path $CockpitDir "generate.py") --out $OutFile
$exit = $LASTEXITCODE
if ($exit -ne 0) {
    Write-Error "[cockpit] generation failed (exit=$exit) — previous report left untouched"
    exit 2
}
Write-Host "[cockpit] refreshed: $OutFile"

if (-not $NoOpen) {
    Start-Process $OutFile
}
exit 0
