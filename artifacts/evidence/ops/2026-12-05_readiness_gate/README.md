# 2026-12-05 Readiness Gate — scheduler safety evidence (directive §2)

## What happened

- **2026-12-04T14:09Z** — pre-disable state captured: task `\ShutuDailyRun`
  **Enabled/Ready**, NextRunTime **2026-12-05 06:30 local (Saturday)**, never
  run (`LastTaskResult=267011`), action `pwsh.exe -File
  C:\shutu\runs\run_production.ps1`, InteractiveToken principal,
  StartWhenAvailable=true, ExecutionTimeLimit P1DT6H, IgnoreNew.
  Definition exported verbatim to `task_definition_before_disable.xml`
  (sha256 `139B65430691DFAA0690C717AAC3E0048E2FBFE47FDAF7F0FEE226E721197D21`).
- **2026-12-04T14:09:36Z** — task **DISABLED** via
  `Disable-ScheduledTask -TaskName "ShutuDailyRun"` with the operator's
  explicit approval (readiness-gate directive §2: formal AUTH-C approval
  record still missing and the deployed wrapper carries unresolved P0
  defects — firing Saturday 06:30 with the OLD deployed wrapper would have
  no-op'ed forever on the missed 2026-12-03 session).
- Post-disable verification (literal `schtasks /query /v` output):
  `Status: Disabled`, `Next Run Time: N/A`, `Scheduled Task State:
  Disabled`. **Task definition retained** (no delete; re-enable is one
  command after approval).

## Why disabled (basis)

1. Formal AUTH-C authorization approval record is absent from the repo
   (2026-12-04 acceptance report AUTH_C_STATUS: "INSTALLED / READY — 正式批准记录未在库").
2. Deployed wrapper `C:\shutu\runs\run_production.ps1` (sha256 `0D687D09…`)
   predates the readiness-gate P0 fixes: decision-asof/temporal semantics
   (UtcNow vs target session), business success semantics (unconditional
   COMPLETED/exit 0), per-cycle evidence, and catch-up decision recovery.
3. Readiness-gate directive §2 ordered the disable after operator approval
   (approval recorded in session 2026-12-04: "Disable now").

## Files

| file | content |
|---|---|
| `task_definition_before_disable.xml` | verbatim scheduler XML export (UTF-16) |
| `task_state_before_disable.json` | structured pre-state (Enabled/Ready, NextRunTime 12-05 06:30, hashes) |
| `task_state_after_disable.json` | structured post-state (Disabled, NextRunTime n/a, action unchanged) |
| `cleanup_plan.md` | §6 polluted-ledger cleanup plan (added by Task 7; approval-gated) |
| `ACCEPTANCE_REPORT.md` | final §11 gate matrix (added by Task 10) |

## Cockpit honesty fix shipped with this task

`cockpit/refresh.ps1` + `cockpit/blocks_data.py` now (i) normalize
LogonType to the task-XML vocabulary (`InteractiveToken`) independent of
PowerShell edition rendering, and (ii) null `next_run_*` with an
explanatory note when the task is not Enabled — the stale stored
NextRunTime previously rendered as a green "ok" next-run chip on the
dashboard. Regenerated `cockpit/schedule_snapshot.json` (status Disabled,
next_run null) + `cockpit/index.html`. Tests:
`tests/realops/test_cockpit.py` (3 new disabled/disclosure contracts) +
`tests/realops/test_scheduler_contract.py` (disabled-snapshot contract).

## Re-enable path (OPERATOR-APPROVAL GATED — not executed)

After readiness-gate P0s are fixed, deployed (hash-verified) and the
operator signs the formal AUTH-C approval record:

```powershell
Enable-ScheduledTask -TaskName "ShutuDailyRun"
Get-ScheduledTask -TaskName "ShutuDailyRun"   # expect State: Ready
```

Being Disabled is NOT a substitute decision for the formal authorization:
re-enable requires the AUTH-C formal receipt first (directive §2: "不得以
Ready 状态代替正式授权").
