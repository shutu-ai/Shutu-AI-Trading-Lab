# Trading Cockpit post-run refresh entrypoint (R5-R7 D线, phase 3).
#
# Thin wiring wrapper that REUSES the phase-2 refresh entrypoint
# (cockpit/refresh.ps1). Delivered for the A-line owner to call at the tail
# of daily_run.ps1; this directory never edits A-line files itself.
#
#   pwsh -File cockpit\post_run_refresh.ps1            # regenerate only
#                                                      # (no browser window)
#   pwsh -File cockpit\post_run_refresh.ps1 -Open      # also open the page
#   pwsh -File cockpit\post_run_refresh.ps1 -Python <path-to-python>
#
# Wiring (A-line daily_run.ps1 owner; NOT wired from here):
#   at the very end of the daily flow, after all artifacts are written:
#       pwsh -File cockpit\post_run_refresh.ps1
#   Exit codes are inherited from refresh.ps1: 0 = report regenerated,
#   2 = generation failed (the old report stays untouched). The call is
#   fail-soft by design: a cockpit refresh failure must not fail the
#   daily run — wrap it if the A-line contract requires that.
#
# Read-only boundary unchanged: generation only READS C:\shutu artifacts
# (SQLite via mode=ro) and writes exactly one file — cockpit\index.html.
param(
    [switch]$Open,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$CockpitDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Refresh = Join-Path $CockpitDir "refresh.ps1"

if (-not (Test-Path $Refresh)) {
    Write-Error "[cockpit] refresh entrypoint not found: $Refresh"
    exit 2
}

Write-Host "[cockpit] post-run refresh (reuse refresh.ps1, NoOpen=$( -not $Open))"
if ($Open) {
    & $Refresh -Python $Python
} else {
    & $Refresh -NoOpen -Python $Python
}
$exit = $LASTEXITCODE
if ($exit -ne 0) {
    Write-Error "[cockpit] post-run refresh failed (exit=$exit)"
}
exit $exit
