# ShutuOpsVerifier — deployment record (2026-12-11/12)

Deployed per operator supplementary authorization §2 (2026-12-11) and the
same-day operator directive to register immediately. Lives OUTSIDE the
frozen tree (`C:\shutu\ops_local\`); read-only on business state; writes
only under `C:\shutu\state\ops_verification\`. Deterministic — no LLM
budget consumed. **Script frozen at the hash below; any future change must
re-run the suite and re-record the hash here.**

## Files and hashes (SHA256)

| File | SHA256 |
|---|---|
| `verify_business_state.ps1` (v1.0.3, schema `ops_verification_v1`) | `8521093f7ee4500889a8005e979119ffc3e0ca3408f0eb71e9523c403478e32b` |
| `auth_expiry.json` | (updated 2026-12-12: both AUTH expires → 2027-12-31 per signed renewal; refs unchanged) |
| `tests/test_verify_business_state.py` | (suite; see git-less copy on disk) |

Hash history: `d3a71f93…` (initial deploy) → `5a71eac9…` (verbatim dates +
in-flight wait + PIT display) → `41e62dbd…` (fresh-review fix pass — ran the
12-12 00:20 first scheduled firing, 13/13 PASS) → `6d2e52f2…` (v1.0.2:
NO_OP evidence + stale-anomaly-file cleanup) → **`8521093f…` (v1.0.3:
ruling 2026-12-12 caliber + honesty lines, see below)**.

## v1.0.3 (2026-12-12 morning) — ruling §4/§5/§6 caliber unification, TDD 38/38

- **Dual budget caliber, engine authoritative** (§5): the llm_budget check
  now reports BOTH `llm_calls.jsonl` (call-level audit: 168 rows, est
  $0.144668) AND `budget.sqlite3` (engine ledger, AUTHORITATIVE for caps:
  180 rows, est $0.220134, actual $0.161356); cap breaches are checked
  against the engine ledger. Root cause of the apparent "decrease" the
  operator flagged: cross-ledger comparison — the 12-10 materials quoted
  the engine ledger (177 calls / $0.159 actual then), while E4/verifier
  report the jsonl audit. Reconciliation: engine 180 = jsonl 168 − 1
  (12-01 row jsonl-only) + 13 (12-02 rows engine-only, instrumentation-era
  wiring) — NO rows lost, NO ledger modified (ruling forbids).
- **Single-source honesty line** (§6): when the locked analysis cites <2
  sources the check states "single-source: NOT a verified multi-source
  understanding" — live in the report (current assessment cites fed_press
  only).
- **Next-open availability disclosure** (§4): the PIT check detail now
  states that quant data through the PRIOR session's close is the expected
  shape — a same-day decision timestamp does not mean same-day quant data.
- Both ledger reads use the temp-copy + `python -I` pattern; suite 38/38
  watched-failing-first; post-fix firing exit 0, overall PASS_WITH_SCOPE.

## v1.0.2 (2026-12-12 morning) — first real-world catch, fixed TDD

The 12-12 06:30 daily run lawfully emitted `status=NO_OP` (Saturday, target
2026-12-14, exit 0, no decision/view fields) — a status the verifier had
never seen, which it falsely escalated to ANOMALY (twice: evidence + r10_view
checks). Fixed TDD (34/34): NO_OP → PASS_WITH_SCOPE across the three
affected checks ("lawful NO_OP … recorded, not a failure"); plus a cleared
`ANOMALY_<date>.md` is now removed on a passing rerun (stale alarms must not
linger). Both fixes watched failing first; suite re-run green; hash
re-recorded. Post-fix verification firing: overall PASS_WITH_SCOPE, exit 0,
authorization_expiry PASS with both AUTHs at 385d (signed renewal effective).

## Fresh-context review (2026-12-12 ~00:0x local) — verdict SHIP after fixes

Independent review against the six authorization constraints: all satisfied
(read-only write-audit clean; no bypass; honesty degradations correct;
robustness + exit codes correct; ranking correct; no shared-state poisoning).
Two Important findings fixed TDD-style (each watched failing first):

1. **Post-wait staleness was reported as "in progress"**: if the daily run
   crashed while the verifier was inside its bounded wait, the soft
   PASS_WITH_SCOPE masked a dead run for 24h. Now: lock stale after the
   wait → ANOMALY "run appears DEAD"; still fresh → PASS_WITH_SCOPE.
2. **`today=` ledger stats always read 0**: ConvertFrom-Json renders
   `ts_utc` as a culture datetime, so the date-prefix `-like` never matched
   — a fabricated-looking observation. Now: `ts_utc` extracted verbatim per
   line before the date compare.

Plus one design ruling surfaced by test 1: **lock staleness is measured
against the REAL clock** (`[DateTimeOffset]::UtcNow`), not the injectable
report frame — run liveness is inherently real-time; production behavior
unchanged (no injection there). Deferred minors (recorded, not fixed):
date-only ISO fields (`expires`, `report_date`) rely on ConvertFrom-Json
not converting them (honest WARN degradation if a future pwsh changes that);
two cosmetic culture-rendered datetimes in detail strings; hardcoded
"sections 9/9" text; one display-only empty catch in shadow-book session
extraction.

## Tests

32/32 pass (TDD: written first, watched fail, then implemented):
`.venv\Scripts\python.exe -m pytest C:\shutu\ops_local\tests\test_verify_business_state.py -q`

Two behavioral hardenings after the first deployment, both TDD'd:

1. **In-flight daily run is not a failure** (operator directive): when no
   acceptance evidence exists but `active_run.lock` heartbeat is fresh
   (≤30 min — the lock is never deleted, staleness marks idle), the verifier
   waits a bounded budget (`-MaxInProgressWaitMin`, default 10) and then
   reports PASS_WITH_SCOPE "in progress — follow-up verification", never a
   false ANOMALY. Published evidence takes precedence over a fresh lock.
2. **Verbatim date extraction**: ConvertFrom-Json auto-converts ISO-8601
   strings to [datetime] and re-renders in local time (the exact frame shift
   run_production.ps1 documents). All datetime fields (completed_at,
   decision_asof, market_data_cutoff, locked_at, last_tick_utc,
   heartbeat_utc) are now extracted verbatim from raw JSON text before
   parsing — Z-suffixed timestamps previously shifted by the local offset
   (observed: 22:15Z read as 20:15Z → fake 125 min age).

## Scheduled task (registered 2026-12-11 18:27 local, pre-authorized)

| Item | Observed |
|---|---|
| Name / State | `ShutuOpsVerifier` / **Ready** |
| Trigger | Daily 00:20 local (`MSFT_TaskDailyTrigger @ 2026-12-11T00:20:00+02:00`) |
| NextRunTime | 2026-12-12 00:20 (after tonight's T4 switchover — by design) |
| Action | `C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe -NoProfile -File C:\shutu\ops_local\verify_business_state.ps1` (workdir `C:\shutu\ops_local`) |
| Principal | jabin / Interactive / Limited — mirrors ShutuDailyRun exactly |
| Settings | StartWhenAvailable=True, MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT1H, WakeToRun=False |
| Session dependency | none — Task Scheduler native, survives Claude/Codex sessions |
| Other tasks | ShutuDailyRun Ready / ShutuR10Runtime Running / ShutuR7Research Ready — untouched |
| LLM budget | zero (deterministic script) |

Known boundary: the daily trigger does not support a Delay property on this
build, so on a missed-run catch-up the verifier may start within the same
seconds as a catch-up daily run; the fresh-lock wait covers the normal
in-flight case, and a residual sub-second race before the lock exists could
yield one false ANOMALY on that rare night — recorded honestly, self-corrects
next night.

Registration verification firing (labeled as such, NOT a nightly result):
Start-ScheduledTask at 18:27:41 → finished 18:27:46, LastTaskResult=0x1
= ANOMALY, which is the correct verdict for the pre-T4 machine state:
morning run PARTIAL(7) + R10 pin-gap be31a1f≠93e889b (both pre-approved to
clear tonight); report regenerated by the then-current script.

## Production smoke run (2026-12-11 ~15:41Z, read-only)

Report: `C:\shutu\state\ops_verification\2026-12-11.json` — overall ANOMALY,
exactly the two KNOWN real anomalies of the day, nothing else:

1. `daily_run_evidence` — morning 06:30 run PARTIAL(7) (root cause repaired
   on disk 12-11 ~10:53; tonight's D-0 expected COMPLETED) + evidence
   `production_git_sha=be31a1f` vs HEAD 93e889b (sha captured at run time).
2. `freeze_version_consistency` — ShutuR10Runtime pin-gap be31a1f ≠ 93e889b
   (pre-approved to close tonight, card T4).

11 checks PASS: r10_view WIRED; analysis locked 12-10T17:01Z provenance REAL;
heartbeat 1min IN_SESSION; seven books all carry `exec.broker_event_seq`;
B/B_no_ai both latest=12-10; R6 versions=75; R7 20/40; LLM ledger 166 rows
$0.143342 within $20/1000 caps; AUTH-A 0/6 today; AUTH-A/C expire in 20d
(reminder duty until renewed); PIT ok; E4 9/9 sections.
