"""Wrapper temporal semantics + value-blind authorization preflight
(readiness-gate §2/§3, Task 4).

These run the REAL scripts/run_production.ps1 offline through the
harness: every python stage is the recording shim, every root is inside
the tmp sandbox, and the wall clock is injected via ``-NowUtc`` (the
wrapper's only time source is the UtcNow function) so catch-up vs
same-day vs no-op are deterministic on any machine.

Pinned contracts:
- future target -> NO_OP (exit 0), zero stage invocations;
- catch-up firing (Saturday for the missed Wednesday): update window is
  the TARGET session only (AUTH-A pacing), the decision cycle runs at
  the helper's BOUNDED asof, run_mode/decision_asof/
  information_available_at land in the evidence, per-stamp evidence
  file + compat copy written;
- catch-up with unprocessed sessions decides OLDEST FIRST (12-03 before
  12-04), one data collection (the target) only;
- CURRENT_DATA_AUTHORIZED is set ONLY after the operator record's scope
  is verified value-blind against the target: missing record / wrong
  kind / uncovered window / insufficient per-day budget each BLOCK
  (exit 5) with the reason in the evidence and ZERO stage invocations;
- -VerifyOnly performs the scope check too and never invokes stages.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from .harness import (
    ShimPython,
    available_shell,
    build_fixture_repo,
    run_wrapper,
)

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")

VALID_RECORD = {
    "authorization_ref": "AUTH-A-CONTINUOUS-20261130",
    "attested_by": "operator", "attested_at": "2026-11-30T00:00:00Z",
    "kind": "continuous_trading_days",
    "scope": {"symbols": ["SPY", "QQQ"], "start": "2026-11-30",
              "end": "2026-12-31", "budget": 6, "per_trading_day_budget": 6},
}

BOUNDED_1203 = "2026-12-03T14:30:00+00:00"
BOUNDED_1204 = "2026-12-04T14:30:00+00:00"


def _secrets(tmp_path: Path, record: dict | None = VALID_RECORD) -> Path:
    d = tmp_path / "secrets"
    d.mkdir(parents=True, exist_ok=True)
    (d / "alpaca.env.ps1").write_text(
        "$env:APCA_API_KEY_ID = 'fixture-id'\n"
        "$env:APCA_API_SECRET_KEY = 'fixture-secret'\n", encoding="utf-8")
    (d / "deepseek.env.ps1").write_text(
        "$env:DEEPSEEK_API_KEY = 'fixture-ds'\n", encoding="utf-8")
    (d / "provider_activation.yaml").write_text(
        "provider: fixture\n", encoding="utf-8")
    if record is not None:
        (d / "continuous_data_authorization_record.json").write_text(
            json.dumps(record), encoding="utf-8")
    return d


def _deriv(target: str, bounded: str, last: str = "2026-12-02") -> str:
    return json.dumps({
        "last_session": last, "next_session": target,
        "supply_valid_until": "2026-12-31", "target_session": target,
        "decision_asof_utc": bounded, "information_available_at": bounded,
        "availability_basis": "prev_bar_available_at"})


def _cycle_summary(action: str = "PENDING", session: str = "2026-12-03",
                   cut: str = "2026-12-02T21:00:00+00:00") -> dict:
    return {"mode": "daily", "workflow_version": "business-daily-v0.3",
            "idempotent_replay": False, "pending_open": 1,
            "record": {"cycle_id": "dcy-fixture", "action": action,
                       "decision_status": "PENDING",
                       "session_date": session,
                       "data": {"data_cut_utc": {"SPY": cut, "QQQ": cut}}},
            "timing": {"decision_instant_utc": "x"}}


def _success_responses(deriv: str, cycle_session: str, cycle_asof: str,
                       list_sessions: list[str] | None = None,
                       session_asofs: dict[str, str] | None = None) -> dict:
    """One full success chain for the shim (update/merge/fetch OK, one
    or several cycle calls with summaries, optional stages OK)."""
    deriv_entries: list[dict] = [{"stdout": deriv, "exit": 0}]
    if list_sessions is not None:
        deriv_entries.append({"exit": 0, "stdout": json.dumps(
            {"sessions": list_sessions})})
    for iso, asof in sorted((session_asofs or {}).items()):
        deriv_entries.append({"exit": 0, "stdout": json.dumps({
            "target_session": iso, "decision_asof_utc": asof,
            "information_available_at": asof,
            "availability_basis": "prev_bar_available_at"})})
    cycle_calls = (len(session_asofs or {}) or 1)

    def _cycle_entry(session: str) -> dict:
        return {"exit": 0, "stdout": "ok",
                "write": {"argv_flag": "--output-dir",
                          "filename": "summary.json",
                          "content": _cycle_summary(
                              session=session)}}

    return {
        "next_trading_day.py": deriv_entries,
        "update_market_data.py": [
            {"exit": 0, "stdout": '{"status": "COLLECTED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "update_manifest.json",
                       "content": {"status": "COLLECTED", "symbols": {
                           "SPY": {"row_count": 1},
                           "QQQ": {"row_count": 1}}}}}] * 1,
        "merge_market_data.py": [
            {"exit": 0, "stdout": '{"status": "MERGED"}'}],
        "fetch_info_events.py": [
            {"exit": 0, "stdout": "", "write": {
                "argv_flag": "--output-dir", "filename": "events.jsonl",
                "content": []}}],
        "run_business_mvp.py": [
            _cycle_entry(cycle_session) for _ in range(cycle_calls + 1)],
        "run_shadow_accounts.py": [{"exit": 0, "stdout": "ok"}],
        "run_learning_daily.py": [
            {"exit": 0, "stdout": json.dumps({"verdict": "NOT_DUE"})}],
        "run_learning_shadow.py": [{"exit": 0, "stdout": "ok"}],
        "generate.py": [{"exit": 0, "stdout": "ok"}],
    }


def _run(tmp_path: Path, shim: ShimPython, secrets: Path,
         args: list[str], now: str = "2026-12-05T04:30:00Z"):
    repo = build_fixture_repo(tmp_path)
    roots = {"data": tmp_path / "data", "state": tmp_path / "state",
             "runs": tmp_path / "runs"}
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    # the merged base the wrapper's own selection resolves to (its
    # preflight checks the manifest exists; python stages are shimmed)
    base_dir = roots["data"] / "merged" / "fixture_base"
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-02"}}),
        encoding="utf-8")
    all_args = ["-RepoRoot", str(repo),
                "-DataRoot", str(roots["data"]),
                "-StateDir", str(roots["state"] / "daily_r4"),
                "-StateRoot", str(roots["state"]),
                "-OutRoot", str(roots["runs"] / "production"),
                "-SecretsDir", str(secrets),
                "-LlmStateDir", str(roots["state"] / "llm"),
                "-Python", shim.exe,
                "-NowUtc", now,
                *args]
    return run_wrapper(repo, all_args, sandbox=tmp_path, shim=shim)


def _calls(shim: ShimPython, name: str) -> list[dict]:
    return [c for c in shim.invocations() if c["script"] == name]


# ---------------------------------------------------------------------------
# NO_OP: the scheduler fires on a day whose derived target is in the
# future (e.g. a weekend firing before a Monday target)
# ---------------------------------------------------------------------------


def test_future_target_is_no_op(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    # an in-scope FUTURE target (weekend firing before a late-month
    # session): the authorization gate runs first — a target outside the
    # record's scope BLOCKs even when it is a no-op (fail-closed)
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-31", "2026-12-31T14:30:00+00:00")}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [])
    assert run.returncode == 0, run.output
    assert "nothing to do" in run.output
    assert run.evidence is not None and run.evidence["status"] == "NO_OP"
    assert run.evidence["run_mode"] == "NO_OP"
    assert run.evidence["authorization_ref"] == "AUTH-A-CONTINUOUS-20261130"
    assert _calls(shim, "update_market_data.py") == [], \
        "a NO_OP firing collects nothing (AUTH-A budget untouched)"
    assert len(_calls(shim, "next_trading_day.py")) == 1


# ---------------------------------------------------------------------------
# CATCH-UP: Saturday firing for the missed Wednesday session
# ---------------------------------------------------------------------------


def test_catchup_binds_cycle_asof_to_bounded_target_frame(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-03", BOUNDED_1203,
        list_sessions=["2026-12-03"],
        session_asofs={"2026-12-03": BOUNDED_1203}))
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [],
               now="2026-12-05T04:30:00Z")   # Saturday firing
    assert run.returncode == 0, run.output

    update = _calls(shim, "update_market_data.py")
    assert len(update) == 1, "one data collection per run (AUTH-A pacing)"
    argv = update[0]["argv"]
    assert argv[argv.index("--start") + 1] == "2026-12-03"
    assert argv[argv.index("--end") + 1] == "2026-12-03"
    assert update[0]["env"]["CURRENT_DATA_AUTHORIZED"] == "SIGNED", \
        "the stage saw the signed environment (set only after the check)"

    cycle = _calls(shim, "run_business_mvp.py")[0]
    assert cycle["argv"][cycle["argv"].index("--asof") + 1] == BOUNDED_1203, \
        "the catch-up decision runs at the target's BOUNDED frame"

    ev = run.evidence
    assert ev["run_mode"] == "CATCHUP"
    assert ev["target_session"] == "2026-12-03"
    assert ev["decision_asof"] == BOUNDED_1203
    assert ev["information_available_at"] == BOUNDED_1203
    assert ev["authorization_ref"] == "AUTH-A-CONTINUOUS-20261130"
    assert ev["market_data_cutoff"] == "2026-12-02T21:00:00+00:00"
    assert ev["sessions_decided"] == ["2026-12-03"]
    assert ev["execution_started_at"].startswith("2026-12-05T")
    assert ev["business_result"]["session_date"] == "2026-12-03"


# ---------------------------------------------------------------------------
# CATCH-UP with a multi-session gap: oldest-first decision backfill
# ---------------------------------------------------------------------------


def test_catchup_backfill_loop_decides_oldest_first(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _success_responses(
        _deriv("2026-12-04", BOUNDED_1204), "2026-12-04", BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203,
                       "2026-12-04": BOUNDED_1204})
    shim.configure(responses)
    secrets = _secrets(tmp_path)
    # production-shaped persistent state: processed through 12-02
    state_dir = tmp_path / "state" / "daily_r4"
    state_dir.mkdir(parents=True)
    (state_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": ["2026-11-30", "2026-12-01", "2026-12-02"],
        "halted": None}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output

    update = _calls(shim, "update_market_data.py")
    assert update[0]["argv"][update[0]["argv"].index("--start") + 1] == "2026-12-04", \
        "only the TARGET session is collected (12-03 already merged)"

    cycles = _calls(shim, "run_business_mvp.py")
    asofs = [c["argv"][c["argv"].index("--asof") + 1] for c in cycles[:2]]
    assert asofs == [BOUNDED_1203, BOUNDED_1204], \
        "unprocessed sessions decided oldest-first (12-03 before 12-04)"
    assert cycles[0]["argv"][cycles[0]["argv"].index("--output-dir") + 1] \
        .endswith("2026-12-03")

    ev = run.evidence
    assert ev["sessions_decided"] == ["2026-12-03", "2026-12-04"]
    assert ev["decision_asof"] == BOUNDED_1204, \
        "run-level decision frame is the TARGET session's"
    assert ev["business_result"]["session_date"] == "2026-12-04"


# ---------------------------------------------------------------------------
# Authorization preflight (value-blind, BEFORE the env var is set)
# ---------------------------------------------------------------------------


def _blocked_case(tmp_path, record, expect_reason):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-03", BOUNDED_1203)}]})
    secrets = _secrets(tmp_path, record=record)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 5, run.output
    assert run.evidence is not None
    assert run.evidence["status"] == "BLOCKED"
    assert run.evidence["stages"]["authorization"]["reason"] == expect_reason
    assert _calls(shim, "update_market_data.py") == [], \
        "no stage runs without a verified authorization scope"


def test_auth_record_missing_blocks(tmp_path):
    _blocked_case(tmp_path, None, "AUTHORIZATION_RECORD_MISSING")


def test_auth_scope_not_covering_target_blocks(tmp_path):
    record = json.loads(json.dumps(VALID_RECORD))
    record["scope"]["start"] = "2027-01-01"
    record["scope"]["end"] = "2027-12-31"
    _blocked_case(tmp_path, record, "AUTH_SCOPE_NOT_COVERED")


def test_auth_kind_not_continuous_blocks(tmp_path):
    record = json.loads(json.dumps(VALID_RECORD))
    record["kind"] = "single_window"
    _blocked_case(tmp_path, record, "AUTH_KIND_NOT_CONTINUOUS")


def test_auth_budget_insufficient_blocks(tmp_path):
    record = json.loads(json.dumps(VALID_RECORD))
    record["scope"]["per_trading_day_budget"] = 3
    _blocked_case(tmp_path, record, "AUTH_BUDGET_INSUFFICIENT")


def test_auth_symbols_not_covered_blocks(tmp_path):
    record = json.loads(json.dumps(VALID_RECORD))
    record["scope"]["symbols"] = ["SPY"]
    _blocked_case(tmp_path, record, "AUTH_SYMBOLS_NOT_COVERED")


# ---------------------------------------------------------------------------
# -VerifyOnly: derivation + checks only, zero stage invocations
# ---------------------------------------------------------------------------


def test_verify_only_checks_scope_and_invokes_no_stage(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-03", BOUNDED_1203)}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, ["-VerifyOnly"])
    assert run.returncode == 0, run.output
    assert _calls(shim, "update_market_data.py") == []
    assert len(_calls(shim, "next_trading_day.py")) == 1

    # uncovered scope fails VerifyOnly too
    record = json.loads(json.dumps(VALID_RECORD))
    record["scope"]["end"] = "2026-12-02"
    secrets2 = _secrets(tmp_path, record=record)
    run2 = _run(tmp_path, shim, secrets2, ["-VerifyOnly"])
    assert run2.returncode == 5, run2.output
