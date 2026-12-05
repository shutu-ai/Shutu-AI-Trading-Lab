"""Wrapper business success semantics (readiness-gate §4, Task 5).

Status contract (declared, never lowered):
- CRITICAL stages: update, merge, every daily_cycle. Any failure ->
  ABORTED (exit 6).
- OPTIONAL stages: fetch_info, shadow_accounts, learning_trigger,
  learning_blend_shadow, cockpit_refresh, idempotent_replay. Any failure
  (or a replay that is NOT an idempotent replay) -> PARTIAL (exit 7).
- All invoked stages exit 0 -> COMPLETED (exit 0).
- BLOCKED (exit 5) / NO_OP (exit 0) as pinned in the temporal suite.
- Legal business waiting states are NOT failures: learning NOT_DUE and
  a PENDING decision are recorded as facts.
- Evidence carries the process exit code AND the actual business result
  read from the target session's summary.json; every run leaves its own
  per-stamp evidence file (no cross-run overwrite), plus the compat
  copy for discovery.
- Data not published (update collects 0 rows) is an honest critical
  abort: NO_BARS_FOR_TARGET_SESSION, nothing downstream runs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from .fixtures import (
    BOUNDED_1203,
    calls,
    cycle_summary,
    deriv,
    make_secrets,
    run_sandboxed,
    success_responses,
)
from .harness import ShimPython, available_shell

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")


def _catchup_responses(**kwargs) -> dict:
    kwargs.setdefault("deriv_ans", deriv("2026-12-03", BOUNDED_1203))
    kwargs.setdefault("cycle_session", "2026-12-03")
    kwargs.setdefault("cycle_asof", BOUNDED_1203)
    kwargs.setdefault("list_sessions", ["2026-12-03"])
    kwargs.setdefault("session_asofs", {"2026-12-03": BOUNDED_1203})
    return success_responses(**kwargs)


def _run(tmp_path: Path, shim: ShimPython, **kwargs):
    secrets = make_secrets(tmp_path)
    return run_sandboxed(tmp_path, shim, secrets, [], **kwargs)


def _with_failing(tmp_path: Path, script: str, entry: dict):
    """A success chain with ONE stage forced to the given scripted
    response; returns (shim, run)."""
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses()
    responses[script] = [entry]
    shim.configure(responses)
    return shim, _run(tmp_path, shim)


# ---------------------------------------------------------------------------
# critical failures -> ABORTED (exit 6), evidence names the stage
# ---------------------------------------------------------------------------


def _expect_critical_abort(run, output, stage):
    assert run.returncode == 6, output
    assert run.evidence["status"] == "ABORTED"
    assert run.evidence["exit_code"] == 6
    assert run.evidence["stages"][stage]["exit"] != 0


def test_update_failure_aborts(tmp_path):
    shim, run = _with_failing(
        tmp_path, "update_market_data.py",
        {"exit": 3, "stdout": "", "stderr": "transport refused"})
    _expect_critical_abort(run, run.output, "update")
    assert calls(shim, "merge_market_data.py") == [], \
        "nothing runs after a critical update failure"


def test_update_zero_rows_is_data_not_published_abort(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses()
    responses["update_market_data.py"] = [
        {"exit": 0, "stdout": '{"status": "COLLECTED"}',
         "write": {"argv_flag": "--output-dir",
                   "filename": "update_manifest.json",
                   "content": {"status": "COLLECTED", "symbols": {
                       "SPY": {"row_count": 0}, "QQQ": {"row_count": 0}}}}}]
    shim.configure(responses)
    run = _run(tmp_path, shim)
    # the update PROCESS exited 0 (vendor answered); the abort is the
    # wrapper's semantic refusal — process exit 6, reason in evidence
    assert run.returncode == 6, run.output
    assert run.evidence["status"] == "ABORTED"
    assert run.evidence["stages"]["update"]["reason"] == \
        "NO_BARS_FOR_TARGET_SESSION", \
        "data not published is honest, never a silent COMPLETED"
    assert calls(shim, "merge_market_data.py") == []


def test_merge_failure_aborts(tmp_path):
    _, run = _with_failing(
        tmp_path, "merge_market_data.py",
        {"exit": 5, "stdout": "", "stderr": "MERGE_CONFLICT"})
    _expect_critical_abort(run, run.output, "merge")


def test_cycle_failure_aborts(tmp_path):
    _, run = _with_failing(
        tmp_path, "run_business_mvp.py",
        {"exit": 4, "stdout": "", "stderr": "HALT"})
    _expect_critical_abort(run, run.output, "daily_cycle_2026-12-03")


# ---------------------------------------------------------------------------
# optional failures -> PARTIAL (exit 7); NOT_DUE / PENDING are legal
# ---------------------------------------------------------------------------


def _expect_partial(run, output, stage):
    assert run.returncode == 7, output
    assert run.evidence["status"] == "PARTIAL"
    assert run.evidence["exit_code"] == 7
    assert run.evidence["stages"][stage]["exit"] != 0
    assert run.evidence["stages"][stage]["optional"] is True


def test_fetch_info_failure_reuses_prior_file_disclosed(tmp_path):
    # a PRIOR events.jsonl exists under the shared info dir
    info_dir = tmp_path / "runs" / "production" / "info"
    info_dir.mkdir(parents=True)
    (info_dir / "events.jsonl").write_text(
        '{"event_id": "prior"}\n', encoding="utf-8")
    shim, run = _with_failing(
        tmp_path, "fetch_info_events.py",
        {"exit": 3, "stdout": "", "stderr": "network unreachable"})
    _expect_partial(run, run.output, "fetch_info")
    assert run.evidence["info_status"] == "STALE_REUSED_DISCLOSED"
    cycle = calls(shim, "run_business_mvp.py")[0]
    assert "--info-file" in cycle["argv"], \
        "the cycle still receives the stale (PIT-filtered) info file"


def test_fetch_info_failure_without_prior_runs_informationless(tmp_path):
    """No prior events file: the cycle degrades to NO_INFORMATION — and
    the LLM activation travels WITH the info file only (the workflow
    refuses an activation without events), so the critical cycle still
    succeeds (PARTIAL from the fetch, never an ABORT)."""
    shim, run = _with_failing(
        tmp_path, "fetch_info_events.py",
        {"exit": 3, "stdout": "", "stderr": "network unreachable"})
    _expect_partial(run, run.output, "fetch_info")
    assert run.evidence["info_status"] == "NONE"
    cycle = calls(shim, "run_business_mvp.py")[0]
    assert "--info-file" not in cycle["argv"], \
        "no stale file to pass: the cycle runs with NO_INFORMATION"
    assert "--llm-activation" not in cycle["argv"], \
        "the LLM analyzer is dropped with its info file (MOCK fallback)"
    assert run.evidence["stages"]["daily_cycle_2026-12-03"]["exit"] == 0, \
        "the decision cycle itself succeeds without information"
    assert run.evidence["business_result"]["ai_provider"] == \
        "MOCK_FALLBACK_NO_INFO", \
        "the honesty label follows what actually ran"


def test_fetch_uses_per_run_dir_and_refreshes_shared_file(tmp_path):
    """Review finding #3: fetch_info_events refuses an existing
    events.jsonl, so a FIXED shared fetch dir would be stale forever
    (permanent PARTIAL, frozen info). Each run fetches into its OWN
    dir; a successful fetch refreshes the shared file the cycle reads.
    Two successive runs must both be FRESH."""
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_catchup_responses())
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 0, run1.output
    assert run1.evidence["info_status"] == "FRESH"

    shim.configure(_catchup_responses())
    run2 = _run(tmp_path, shim, now="2026-12-06T04:30:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["info_status"] == "FRESH", \
        "a second nightly fetch must be FRESH, never permanently STALE"
    fetch_dirs = [c["argv"][c["argv"].index("--output-dir") + 1]
                  for c in calls(shim, "fetch_info_events.py")]
    assert len(fetch_dirs) == 2 and fetch_dirs[0] != fetch_dirs[1], \
        "each run fetches into its own directory (no refused overwrite)"
    assert fetch_dirs[0].endswith(run1.evidence["target_session"]) is False
    assert (tmp_path / "runs" / "production" / "info" / "events.jsonl") \
        .is_file(), "the shared file the cycle reads got refreshed"


def test_shadow_failure_is_partial(tmp_path):
    _, run = _with_failing(tmp_path, "run_shadow_accounts.py",
                           {"exit": 5, "stdout": "", "stderr": "boom"})
    _expect_partial(run, run.output, "shadow_accounts")


def test_learning_failure_is_partial(tmp_path):
    _, run = _with_failing(tmp_path, "run_learning_daily.py",
                           {"exit": 5, "stdout": "", "stderr": "infra"})
    _expect_partial(run, run.output, "learning_trigger")


def test_learning_blend_failure_is_partial(tmp_path):
    _, run = _with_failing(tmp_path, "run_learning_shadow.py",
                           {"exit": 5, "stdout": "", "stderr": "boom"})
    _expect_partial(run, run.output, "learning_blend_shadow")


def test_cockpit_failure_is_partial(tmp_path):
    _, run = _with_failing(tmp_path, "generate.py",
                           {"exit": 2, "stdout": "", "stderr": "boom"})
    _expect_partial(run, run.output, "cockpit_refresh")


def test_learning_not_due_is_legal_no_op(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses()
    responses["run_learning_daily.py"] = [
        {"exit": 0, "stdout": json.dumps(
            {"verdict": "NOT_DUE", "wrote_versions": 0,
             "versions_recorded": 0})}]
    shim.configure(responses)
    run = _run(tmp_path, shim)
    assert run.returncode == 0, run.output
    assert run.evidence["status"] == "COMPLETED", \
        "NOT_DUE is a legal business state, never a failure"
    assert run.evidence["learning_verdict"] == "NOT_DUE"


def test_replay_mismatch_is_partial(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses()
    responses["run_business_mvp.py"] = [
        # call 1: the decision cycle (a fresh, non-replay record)
        {"exit": 0, "stdout": "ok",
         "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                   "content": cycle_summary(idempotent_replay=False)}},
        # call 2: the idempotency replay — a fresh record again
        {"exit": 0, "stdout": "ok",
         "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                   "content": cycle_summary(idempotent_replay=False,
                                            action="NO_TRADE")}},
    ]
    shim.configure(responses)
    run = _run(tmp_path, shim)
    assert run.returncode == 7, run.output
    assert run.evidence["status"] == "PARTIAL"
    assert run.evidence["stages"]["idempotent_replay"]["reason"] == \
        "REPLAY_NOT_IDEMPOTENT"


# ---------------------------------------------------------------------------
# evidence discipline + business-result fields
# ---------------------------------------------------------------------------


def test_all_green_is_completed_zero(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_catchup_responses())
    run = _run(tmp_path, shim)
    assert run.returncode == 0, run.output
    ev = run.evidence
    assert ev["status"] == "COMPLETED" and ev["exit_code"] == 0
    assert ev["business_result"]["cycle_id"] == "dcy-fixture"
    assert ev["business_result"]["session_date"] == "2026-12-03"
    assert ev["info_status"] == "FRESH"


def test_run_lock_lifecycle_artifact(tmp_path):
    """M7: every operational run creates the run-lock (ops-vs-tests
    mutex) and keeps it heartbeat-fresh through stage boundaries; it is
    never deleted — staleness is the idle signal, so the conftest gate's
    30-minute freshness window self-expires after the run ends."""
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_catchup_responses())
    run = _run(tmp_path, shim)
    assert run.returncode == 0, run.output
    lock_path = tmp_path / "runs" / "production" / "active_run.lock"
    assert lock_path.is_file(), \
        "the run-lock must exist after a full operational run"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock["pid"], "the lock records the wrapper process identity"
    assert lock["started_utc"], "the lock records when the run started"
    assert lock["heartbeat_utc"], "the lock carries its last heartbeat"
    assert str(lock["heartbeat_utc"]) >= str(lock["started_utc"]), \
        "the heartbeat is never older than the start"


def test_each_run_leaves_its_own_evidence_file(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_catchup_responses())
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 0, run1.output
    ev_dir = tmp_path / "runs" / "production" / "evidence"
    files1 = sorted(p.name for p in ev_dir.glob("acceptance_evidence_*.json"))
    assert len(files1) == 1

    shim.configure(_catchup_responses())
    run2 = _run(tmp_path, shim, now="2026-12-05T07:00:00Z")
    assert run2.returncode == 0, run2.output
    files2 = sorted(p.name for p in ev_dir.glob("acceptance_evidence_*.json"))
    assert len(files2) == 2, "a second cycle never overwrites the first"
    assert (tmp_path / "runs" / "production" / "acceptance_evidence.json") \
        .is_file(), "compat copy present for discovery"


def test_pending_decision_records_pending_execution_session(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses(
        list_sessions=["2026-12-03", "2026-12-04"],
        summary_overrides={"record": {"decision_status": "PENDING"}})
    shim.configure(responses)
    run = _run(tmp_path, shim)
    assert run.returncode == 0, run.output
    assert run.evidence["pending_execution_session"] == "2026-12-04", \
        "a PENDING decision names the next snapshot session as its fill session"


def test_no_trade_decision_has_null_pending_execution_session(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _catchup_responses(
        summary_overrides={"record": {"decision_status": "NO_TRADE",
                                      "action": "NO_TRADE"}})
    shim.configure(responses)
    run = _run(tmp_path, shim)
    assert run.returncode == 0, run.output
    assert run.evidence["pending_execution_session"] is None
    assert run.evidence["business_result"]["decision_status"] == "NO_TRADE"
