# R10 runtime production scheduling package (minimal sign-off material)
# — R11 wave-2 §6, 2026-12-10

> Per the directive §6 ("复用现有 Windows Task Scheduler 和正式运行机制";
> "如果需要新增正式调度权限，提供最小签批材料并继续其他工作") — this file
> IS that material. The Wave-2 directive substitutes operator signatures
> (§1 clause) for authorization within existing AUTH coverage; anything
> OUTSIDE existing coverage would still need fresh signature and is
> marked as such below.

## 1. What runs

`scripts/run_r10_runtime.py` from the FROZEN ops tree (same freeze
discipline as the daily chain):

    <PS7 absolute path> -File C:\shutu\ops_repo\scripts\run_r10_runtime.ps1

with:

    -StateRoot C:\shutu\state\r10
    -ExpectedRepoSha <frozen 7-char sha>

A thin `run_r10_runtime.ps1` wrapper (to be added with the freeze) maps
to the python entry's `--state-root/--once` modes, records per-firing
evidence JSON OUTSIDE the frozen tree, and enforces the same
freeze-gate pattern (HEAD == expected, worktree clean).

## 2. Task shape (mirrors the approved AUTH-C pattern exactly)

- Name: `\ShutuR10Runtime` (ONE task; no duplicates — single-instance
  discipline; the runtime additionally holds its own claim/pid locks).
- Host: the operator-approved PS7 absolute path (12-06 rider pattern).
- Principal: same interactive user SID as \ShutuDailyRun.
- Trigger: daily 16:00 local (14:00 UTC — 30 min before the 14:30 UTC
  regular open), StartWhenAvailable=true (reboot/network recovery),
  MultipleInstances=IgnoreNew, ExecutionTimeLimit PT8H (auto-stop
  ~22:00 local, after the 21:00 UTC close + synthesis window; the
  runtime's own session lifecycle closes the stream at the terminal
  fence — "自动开盘与真停流" comes from the runtime, the time limit is
  only a backstop).
- Writes: `C:\shutu\state\r10\` (runtime state root) and
  `C:\shutu\runs\r10\` (evidence) — NEVER the frozen tree.

## 3. Effect on the daily chain (C3 consumption)

Once the runtime produces `C:\shutu\state\r10\runtime\assessment_latest.json`,
the nightly daily chain's C3 bridge consumes it automatically
(--r10-view-path WIRED in evidence). Before that file exists the chain
runs FILE_MISSING_DEGRADED (disclosed). No further wiring step.

## 4. Budget / authorization inside existing coverage

- DeepSeek: the runtime's synthesis uses the SAME activation + shared
  budget ledger (1000 calls/$20) — inside AUTH coverage as amended by
  the 12-10 AUTH-B-R7 rider pattern (directive §1).
- Stream auth: the runtime requires the stream authorization record
  already validated in R10 phase-3 acceptance (dev-tree evidence;
  DEV_PRODUCTION_ISOLATION_GATE). The production copy of that record
  must be verified value-blind at the wrapper's preflight BEFORE the
  first scheduled firing — listed as an operator step below.

## 5. Operator steps (after freeze upgrade)

1. Verify the stream auth record + DeepSeek activation resolve from
   `C:\shutu\secrets` (value-blind preflight, zero network).
2. One bounded probe: `run_r10_runtime.ps1 -Once` (a single cycle,
   time-boxed) — evidence JSON confirms synthesis + assessment_latest
   written; no recurring task yet.
3. Register `\ShutuR10Runtime` (definition above), VerifyOnly pass,
   then Ready.
4. Confirm the NEXT nightly run's evidence shows `r10_view.status =
   WIRED` and the consumed assessment id in the cycle record — that is
   the REAL_AI_CONSUMPTION production proof.

## 6. Stop conditions (inherited)

Same AUTH-C stop conditions apply (halt latch, budget exhaustion,
3 consecutive PARTIAL/ABORTED days, P0 security event). The runtime
being DOWN is a DEGRADED state for the daily chain (honest label), not
an automatic stop condition.
