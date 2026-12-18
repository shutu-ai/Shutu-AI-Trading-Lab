"""Wrapper temporal semantics + value-blind authorization preflight
(readiness-gate §2/§3, Task 4).

These run the REAL scripts/run_production.ps1 offline through the
harness: every python stage is the recording shim, every root is inside
the tmp sandbox, and the wall clock is injected via ``-NowUtc`` (the
wrapper's only time source is the UtcNow function) so catch-up vs
same-day vs no-op are deterministic on any machine.

Pinned contracts:
- future target -> NO_OP (exit 0), zero stage invocations;
- catch-up firing (R11 wave-2 §5): the update collects the WHOLE gap in
  ONE range request [--start collect-anchor .. --end last-published]
  (same AUTH-A budget: a range fetch is one request per symbol); the
  DECISION target is re-derived from the MERGED view's window.end; every
  recovered session decides OLDEST FIRST at the helper's BOUNDED asof;
  run_mode/decision_asof/information_available_at/collect_window land
  in the evidence, per-stamp evidence file + compat copy written;
- same-day evening firing (after close+publication): the decision
  target is TODAY at the REAL clock frame — fresh info events can
  legally enter (received_at <= asof);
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

from .fixtures import (
    BOUNDED_1203,
    BOUNDED_1204,
    VALID_RECORD,
    calls as _calls,
    deriv as _deriv,
    make_secrets as _secrets,
    run_sandboxed,
    success_responses,
)
from .harness import ShimPython, available_shell

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")


def _run(tmp_path: Path, shim: ShimPython, secrets: Path,
         args: list[str], now: str = "2026-12-05T04:30:00Z"):
    return run_sandboxed(tmp_path, shim, secrets, args, now=now)


def _success_responses(deriv_ans: str, cycle_session: str, cycle_asof: str,
                       list_sessions: list[str] | None = None,
                       session_asofs: dict[str, str] | None = None,
                       **kwargs) -> dict:
    """Shared success chain (see fixtures.success_responses)."""
    return success_responses(
        deriv_ans, cycle_session, cycle_asof, list_sessions, session_asofs,
        **kwargs)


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
# Directive 2026-12-15 §2: a SAME-DAY morning firing whose close+publication
# has not passed must exit NO_OP — the 06:30 trigger only checks/backfills
# COMPLETED sessions; the 23:30 evening trigger owns the D-0 decision. The
# old behavior (a 900s wait loop parking the morning instance until 21:15Z)
# held the task Running all day and IgnoreNew-refused the evening trigger.
# ---------------------------------------------------------------------------


def test_same_day_morning_before_close_is_no_op(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-04", BOUNDED_1204)}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [],
               now="2026-12-04T04:30:00Z")   # morning firing, pre-close
    assert run.returncode == 0, run.output
    assert "evening trigger owns the D-0 decision" in run.output
    ev = run.evidence
    assert ev is not None and ev["status"] == "NO_OP"
    assert ev["run_mode"] == "NO_OP"
    assert ev["target_session"] == "2026-12-04"
    assert ev["stages"]["no_op"]["exit"] == 0
    assert _calls(shim, "update_market_data.py") == [], \
        "a pre-close morning NO_OP collects nothing (AUTH-A budget untouched)"
    assert _calls(shim, "run_business_mvp.py") == [], \
        "a pre-close morning NO_OP decides nothing (D-0 belongs to the " \
        "evening trigger)"


# ---------------------------------------------------------------------------
# CATCH-UP: Saturday firing for the missed Wednesday session
# ---------------------------------------------------------------------------


def test_catchup_binds_cycle_asof_to_bounded_target_frame(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-03", BOUNDED_1203,
        list_sessions=["2026-12-03"],
        session_asofs={"2026-12-03": BOUNDED_1203},
        collect_end="2026-12-04", merged_end="2026-12-03"))
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [],
               now="2026-12-05T04:30:00Z")   # Saturday firing
    assert run.returncode == 0, run.output

    update = _calls(shim, "update_market_data.py")
    assert len(update) == 1, "one data collection per run (AUTH-A pacing)"
    argv = update[0]["argv"]
    assert argv[argv.index("--start") + 1] == "2026-12-03"
    assert argv[argv.index("--end") + 1] == "2026-12-04", \
        "the range END is the newest PUBLISHED session (Friday), not " \
        "the collect anchor — a catch-up fills the whole gap in one run"
    assert update[0]["env"]["CURRENT_DATA_AUTHORIZED"] == "SIGNED", \
        "the stage saw the signed environment (set only after the check)"

    # I-3 (review): pin the collect-end BOUNDARY — the helper must be
    # invoked with rawEnd = today-1 on a pre-21:15Z firing (Saturday
    # 04:30Z -> 12-04), not the raw today
    helper = [c for c in _calls(shim, "next_trading_day.py")
              if "--last-session-on-or-before" in c["argv"]]
    assert len(helper) == 1, "exactly one collect-end derivation"
    assert helper[0]["argv"][
        helper[0]["argv"].index("--last-session-on-or-before") + 1] \
        == "2026-12-04", \
        "rawEnd on a Saturday-morning firing is Friday (today-1)"

    cycle = _calls(shim, "run_business_mvp.py")[0]
    assert cycle["argv"][cycle["argv"].index("--asof") + 1] == BOUNDED_1203, \
        "the catch-up decision runs at the target's BOUNDED frame"

    ev = run.evidence
    assert ev["run_mode"] == "CATCHUP"
    assert ev["target_session"] == "2026-12-03", \
        "the DECISION target is re-derived from the merged view"
    assert ev["collect_window"] == {"start": "2026-12-03",
                                    "end": "2026-12-04"}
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
        "the collect ANCHOR is the next session after the base view"
    assert update[0]["argv"][update[0]["argv"].index("--end") + 1] == "2026-12-04", \
        "the range END is the newest published session"

    cycles = _calls(shim, "run_business_mvp.py")
    asofs = [c["argv"][c["argv"].index("--asof") + 1] for c in cycles[:2]]
    assert asofs == [BOUNDED_1203, BOUNDED_1204], \
        "unprocessed sessions decided oldest-first (12-03 before 12-04)"
    assert cycles[0]["argv"][cycles[0]["argv"].index("--output-dir") + 1] \
        .endswith("2026-12-03")

    ev = run.evidence
    assert ev["sessions_decided"] == ["2026-12-03", "2026-12-04"]
    assert ev["target_session"] == "2026-12-04", \
        "the decision target is the MERGED view's end (re-derived)"
    assert ev["collect_window"] == {"start": "2026-12-04",
                                    "end": "2026-12-04"}
    assert ev["decision_asof"] == BOUNDED_1204, \
        "run-level decision frame is the TARGET session's"
    assert ev["business_result"]["session_date"] == "2026-12-04"


# ---------------------------------------------------------------------------
# R11 wave-2 §5: a far-behind chain jumps the WHOLE gap in ONE run —
# collect [anchor..last published], decide every recovered session
# oldest-first at its own bounded frame (this is the D-2 lag fix)
# ---------------------------------------------------------------------------


def test_catchup_collects_full_gap_through_last_published(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    responses = _success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-04", BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203,
                       "2026-12-04": BOUNDED_1204},
        collect_end="2026-12-04", merged_end="2026-12-04")
    shim.configure(responses)
    secrets = _secrets(tmp_path)
    # production-shaped persistent state: the chain stopped at 11-28 —
    # 12-03 AND 12-04 are both missing
    state_dir = tmp_path / "state" / "daily_r4"
    state_dir.mkdir(parents=True)
    (state_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": ["2026-11-25", "2026-11-27", "2026-11-28"],
        "halted": None}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output

    update = _calls(shim, "update_market_data.py")
    argv = update[0]["argv"]
    assert argv[argv.index("--start") + 1] == "2026-12-03"
    assert argv[argv.index("--end") + 1] == "2026-12-04", \
        "ONE range collection covers the whole gap (AUTH-A budget " \
        "unchanged: a range fetch is one request per symbol)"

    cycles = _calls(shim, "run_business_mvp.py")
    asofs = [c["argv"][c["argv"].index("--asof") + 1] for c in cycles[:2]]
    assert asofs == [BOUNDED_1203, BOUNDED_1204], \
        "both recovered sessions decided oldest-first at their own " \
        "bounded frames (no lookahead, no fabricated frame)"

    ev = run.evidence
    assert ev["run_mode"] == "CATCHUP"
    assert ev["target_session"] == "2026-12-04"
    assert ev["collect_window"] == {"start": "2026-12-03",
                                    "end": "2026-12-04"}
    assert ev["sessions_decided"] == ["2026-12-03", "2026-12-04"]
    assert ev["business_result"]["session_date"] == "2026-12-04"


# ---------------------------------------------------------------------------
# Same-day evening firing (after close+publication): the decision target
# is TODAY, decided at the REAL clock frame — fresh info events can
# legally enter (received_at <= asof)
# ---------------------------------------------------------------------------


def test_same_day_evening_decides_today_at_real_clock(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-04", BOUNDED_1204), "2026-12-04", "",
        list_sessions=["2026-12-04"],
        session_asofs={},   # empty = NORMAL real-clock-only night
        collect_end="2026-12-04", merged_end="2026-12-04"))
    secrets = _secrets(tmp_path)
    state_dir = tmp_path / "state" / "daily_r4"
    state_dir.mkdir(parents=True)
    (state_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": ["2026-11-30", "2026-12-01", "2026-12-02",
                               "2026-12-03"],
        "halted": None}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets, [],
               now="2026-12-04T21:20:00Z")   # after close+publication
    assert run.returncode == 0, run.output

    update = _calls(shim, "update_market_data.py")
    argv = update[0]["argv"]
    assert argv[argv.index("--start") + 1] == "2026-12-04"
    assert argv[argv.index("--end") + 1] == "2026-12-04"

    cycle = _calls(shim, "run_business_mvp.py")[0]
    assert cycle["argv"][cycle["argv"].index("--asof") + 1] \
        == "2026-12-04T21:20:00Z", \
        "the same-day decision runs at the REAL clock (now past the " \
        "close+publication instant) — no bounded frame tonight"

    # I-3 (review): after 21:15Z the collect-end boundary flips to TODAY
    helper = [c for c in _calls(shim, "next_trading_day.py")
              if "--last-session-on-or-before" in c["argv"]]
    assert helper[0]["argv"][
        helper[0]["argv"].index("--last-session-on-or-before") + 1] \
        == "2026-12-04", \
        "rawEnd on a post-publication same-day firing is today itself"

    ev = run.evidence
    assert ev["run_mode"] == "NORMAL"
    assert ev["target_session"] == "2026-12-04"
    assert ev["collect_window"] == {"start": "2026-12-04",
                                    "end": "2026-12-04"}
    assert ev["decision_asof"] == "2026-12-04T21:20:00Z"
    assert ev["sessions_decided"] == ["2026-12-04"]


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


# ---------------------------------------------------------------------------
# R11 wave-2 §2.3: C3 production wiring — the wrapper passes the R10
# fused view into EVERY decision cycle when the production view file
# exists, and discloses the degradation when it does not
# ---------------------------------------------------------------------------


def test_r10_view_passed_to_cycles_when_present(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-03", BOUNDED_1203,
        list_sessions=["2026-12-03"],
        session_asofs={"2026-12-03": BOUNDED_1203}))
    secrets = _secrets(tmp_path)
    state_root = tmp_path / "state"
    view = state_root / "r10" / "runtime" / "assessment_latest.json"
    view.parent.mkdir(parents=True)
    view.write_text(json.dumps({
        "assessment_id": "r10-prod-1",
        "locked_at": "2026-12-03T13:30:00+00:00",
        "asset_impacts": []}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    cycle = _calls(shim, "run_business_mvp.py")[0]
    argv = cycle["argv"]
    assert argv[argv.index("--r10-view-path") + 1] == str(view), \
        "the wired view reaches the decision cycle verbatim"
    assert run.evidence["r10_view"]["status"] == "WIRED"
    assert run.evidence["r10_view"]["path"] == str(view)


def test_r10_view_missing_degrades_and_discloses(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-03", BOUNDED_1203,
        list_sessions=["2026-12-03"],
        session_asofs={"2026-12-03": BOUNDED_1203}))
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    cycle = _calls(shim, "run_business_mvp.py")[0]
    assert "--r10-view-path" not in cycle["argv"], \
        "a missing view bridges NOTHING (the flag is not passed)"
    assert run.evidence["r10_view"]["status"] == "FILE_MISSING_DEGRADED"
    assert run.evidence["r10_view"]["path"].replace("/", "\\").endswith(
        "r10\\runtime\\assessment_latest.json")


# ---------------------------------------------------------------------------
# R11 wave-2 §9/§10: the daily business report (E4) runs as an OPTIONAL
# stage against the same sandboxed roots — the automatic daily report
# gate's evidence path
# ---------------------------------------------------------------------------


def test_daily_business_report_stage_runs_sandboxed(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-03", BOUNDED_1203), "2026-12-03", BOUNDED_1203,
        list_sessions=["2026-12-03"],
        session_asofs={"2026-12-03": BOUNDED_1203}))
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    reports = _calls(shim, "run_daily_business_report.py")
    assert len(reports) == 1, "one E4 report invocation per run"
    joined = " ".join(reports[0]["argv"])
    assert "C:\\shutu" not in joined and "C:/shutu" not in joined, \
        "the report stage writes only into the sandboxed state roots"
    assert run.evidence["stages"]["daily_business_report"]["exit"] == 0


# ---------------------------------------------------------------------------
# R11 wave-2 §4: the Group B/C books advance with the nightly chain as
# an OPTIONAL stage (fair-competition forward experiment)
# ---------------------------------------------------------------------------


def test_group_books_stage_runs_per_decided_session(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-04", BOUNDED_1204), "2026-12-04", BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203,
                       "2026-12-04": BOUNDED_1204}))
    secrets = _secrets(tmp_path)
    state_dir = tmp_path / "state" / "daily_r4"
    state_dir.mkdir(parents=True)
    (state_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": ["2026-11-30", "2026-12-01", "2026-12-02"],
        "halted": None}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets,
               ["-GroupBooksStart", "2026-12-03"],
               now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    groups = _calls(shim, "run_ai_group_books.py")
    assert len(groups) == 4, \
        "TWO invocations per session the books lack within the start " \
        "anchor (12-03, 12-04): the AI book AND its §7 matched no-AI " \
        "twin; the pre-anchor history (11-30..12-02) is NEVER backfilled"
    ai = [c for c in groups if "--r10-view-path" in c["argv"]]
    twin = [c for c in groups if "--b-book-name" in c["argv"]]
    assert len(ai) == 2 and len(twin) == 2, \
        "per session: one AI-book invocation + one no-AI twin invocation"
    # the twin must NOT share the AI invocation's output root — the
    # runner writes <output-root>\<session>\group_summary.json, so a
    # shared root would have the twin OVERWRITE the AI books' summary
    ai_roots = {c["argv"][c["argv"].index("--output-root") + 1]
                for c in ai}
    twin_roots = {c["argv"][c["argv"].index("--output-root") + 1]
                  for c in twin}
    assert ai_roots and twin_roots and not (ai_roots & twin_roots), \
        (f"twin and AI invocations must write disjoint summary trees "
         f"(ai={ai_roots}, twin={twin_roots})")
    for call in twin:
        argv = call["argv"]
        assert argv[argv.index("--b-book-name") + 1] == "group_b_no_ai"
        assert "--skip-group-c" in argv
        assert "--r10-view-path" not in argv, \
            "the twin runs the plain pipeline (no view) — the §7 control"
    for call in groups:
        asof = call["argv"][call["argv"].index("--asof") + 1]
        assert asof in (BOUNDED_1203, BOUNDED_1204)
        assert "C:\\shutu" not in " ".join(call["argv"])
    assert run.evidence["stages"]["group_books"]["exit"] == 0
    assert run.evidence["group_books_start"] == "2026-12-03"


def test_twin_recovers_on_its_own_state_not_the_ai_books(tmp_path):
    """Review fix (final review #2): the no-AI twin must be recovered
    from ITS OWN book state — if the AI invocation succeeded for a
    session but the twin's failed, the twin must still catch up the
    next night (a permanent hole in the control book would poison
    B(view) − B_no_ai). Here the AI book already HOLDS 2026-12-03; the
    twin holds nothing → the AI invocation runs 12-04 ONLY, the twin
    runs 12-03 AND 12-04, all within the start anchor."""
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_success_responses(
        _deriv("2026-12-04", BOUNDED_1204), "2026-12-04", BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203,
                       "2026-12-04": BOUNDED_1204}))
    secrets = _secrets(tmp_path)
    ai_dir = tmp_path / "state" / "shadow" / "group_b_ai_fixed"
    ai_dir.mkdir(parents=True)
    (ai_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": ["2026-11-30", "2026-12-01", "2026-12-02",
                               "2026-12-03"],
        "halted": None}), encoding="utf-8")
    run = _run(tmp_path, shim, secrets,
               ["-GroupBooksStart", "2026-12-03"],
               now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    groups = _calls(shim, "run_ai_group_books.py")
    ai = [c for c in groups if "--r10-view-path" in c["argv"]]
    twin = [c for c in groups if "--b-book-name" in c["argv"]]
    assert [c["argv"][c["argv"].index("--asof") + 1] for c in ai] == \
        [BOUNDED_1204], "the AI book recovers only what IT lacks (12-04)"
    assert sorted(c["argv"][c["argv"].index("--asof") + 1]
                  for c in twin) == [BOUNDED_1203, BOUNDED_1204], \
        "the twin recovers from ITS OWN state — 12-03 was missing there"


# ---------------------------------------------------------------------------
# I-4 (review): the new fail-closed paths MUST each have a failing test
# if deleted — collection-range end outside scope, no published session
# in supply, collect end before the anchor
# ---------------------------------------------------------------------------


def test_collect_end_outside_scope_blocks_before_update(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-03", BOUNDED_1203)},
        # the range END derives OUTSIDE the operator's signed window
        {"exit": 0, "stdout": json.dumps({"requested": "2026-12-04",
                                          "session": "2027-01-05"})}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 5, run.output
    assert run.evidence["status"] == "BLOCKED"
    assert run.evidence["stages"]["authorization_range"]["reason"] \
        == "AUTH_SCOPE_NOT_COVERED", \
        "the RANGE end is value-blind scope-checked like the anchor"
    assert _calls(shim, "update_market_data.py") == [], \
        "no collection runs when the range end is out of scope"


def test_no_published_session_in_supply_aborts(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-03", BOUNDED_1203)},
        {"exit": 0, "stdout": json.dumps({"requested": "2026-12-04",
                                          "session": None})}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 6, run.output
    assert run.evidence["status"] == "ABORTED"
    assert run.evidence["stages"]["collect_end"]["reason"] \
        == "NO_PUBLISHED_SESSION_IN_SUPPLY"
    assert _calls(shim, "update_market_data.py") == []


def test_collect_end_before_anchor_aborts(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": _deriv("2026-12-03", BOUNDED_1203)},
        {"exit": 0, "stdout": json.dumps({"requested": "2026-12-04",
                                          "session": "2026-12-02"})}]})
    secrets = _secrets(tmp_path)
    run = _run(tmp_path, shim, secrets, [], now="2026-12-05T04:30:00Z")
    assert run.returncode == 6, run.output
    assert run.evidence["stages"]["collect_end"]["reason"] \
        == "COLLECT_END_BEFORE_ANCHOR"
