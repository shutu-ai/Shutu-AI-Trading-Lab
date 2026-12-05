# INCIDENT 2026-12-04T15:11:44Z — accidental cleanup execution, reverted

## What happened

During Task 7 (§6 cleanup plan, still approval-gated), the test
`test_execute_refused_under_pytest_on_production_path`
(`tests/realops/test_cleanup_plan.py`) ran the cleanup script in a
SUBPROCESS with the production default target, intending to prove the
pytest interlock refuses such a run. The interlock did NOT fire:

- root cause: the test module snapshotted `os.environ` at IMPORT time
  (collection phase — `PYTEST_CURRENT_TEST` not yet set), so the
  subprocess ran without the pytest marker and the writer-side
  interlock (`refuse_production_write_under_pytest`) passed through;
- the script then executed the §6 rewrite against the REAL ledger
  `C:\shutu\state\learning\degradation_daily.json` (removed the two
  synthetic entries, kept 2026-12-02, writer-shape top level).

## Containment (same session)

1. The script's own pre-cleanup backup was taken before the rewrite
   (by design): `degradation_daily.json.pre_cleanup_20261204T151144Z`.
2. Production tree restored from that backup, sha256 verified:
   `DB7BB67D2C9C940B1F9BAF31D79D103E4FD25F8044E641BD9E51BC0055C1DFA2`
   (== frozen evidence) — the operator approved the restore explicitly.
3. The backup now lives in THIS evidence dir; the production tree is
   byte-identical to the frozen state (only the frozen ledger file
   present under `C:\shutu\state\learning`).

## Fixes shipped with this incident (Task 7 hardening)

- test env snapshot moved to CALL time (per-invocation `{**os.environ}`);
- the cleanup script now requires `--allow-default-target` for
  `--execute` when the target IS the production default — a missing
  flag refuses EVEN IF the pytest interlock ever fails again
  (defense in depth; the operator flow documents the flag);
- the production-default refusal test now injects
  `PYTEST_CURRENT_TEST` explicitly (call-time env) so it exercises the
  interlock deterministically, and it can no longer reach the rewrite
  (no flag → refuse before any write);
- the "execute approved" test uses a tmp copy only.

## Standing decision

The §6 cleanup itself REMAINS approval-gated and NOT EXECUTED: the
ledger is back to the frozen 3-entry state; the operator's later
approval (fresh decision) is still required for the real cleanup.
