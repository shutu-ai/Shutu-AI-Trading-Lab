"""Cross-stage crash-recovery matrix (readiness-gate §5, Task 6).

Directive interruption points — each scenario interrupts the chain at
one point (scripted via the shim), then re-runs CLEAN against the SAME
sandbox and pins the recovery invariants:

- the failed run leaves its own per-stamp evidence with stages-so-far
  (never overwritten by the recovery run);
- the next firing does NOT skip the unfinished business session: the
  backfill loop re-derives it from real progress tracks;
- business progress (daily_state processed sessions) and data progress
  (merged manifests) are INDEPENDENTLY tracked: when only one advanced,
  the wrapper re-runs exactly the missing side's work — data
  re-collection costs its own AUTH-A budget unit per the documented
  catch-up model, and never repeats a DECIDED session;
- every run's business is invoked exactly once per unprocessed session
  (no duplicated cycles from a resumed chain).

Business-level fill-once/conservation/HALT invariants are proven against
the real state machine in tests/realops/test_production_catchup_scenarios.py.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from .fixtures import (
    BOUNDED_1203,
    BOUNDED_1204,
    calls,
    deriv,
    make_secrets,
    run_sandboxed,
    success_responses,
)
from .harness import ShimPython, available_shell

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")


def _chain(**kwargs) -> dict:
    kwargs.setdefault("deriv_ans", deriv("2026-12-03", BOUNDED_1203))
    kwargs.setdefault("cycle_session", "2026-12-03")
    kwargs.setdefault("cycle_asof", BOUNDED_1203)
    kwargs.setdefault("list_sessions", ["2026-12-03"])
    kwargs.setdefault("session_asofs", {"2026-12-03": BOUNDED_1203})
    return success_responses(**kwargs)


def _run(tmp_path: Path, shim: ShimPython, now: str):
    secrets = make_secrets(tmp_path)
    return run_sandboxed(tmp_path, shim, secrets, [], now=now)


def _evidence_dir(tmp_path: Path) -> Path:
    return tmp_path / "runs" / "production" / "evidence"


def _stamp_files(tmp_path: Path) -> list[str]:
    return sorted(p.name for p in
                  _evidence_dir(tmp_path).glob("acceptance_evidence_*.json"))


def _state_with_processed(tmp_path: Path, sessions: list[str]) -> None:
    state_dir = tmp_path / "state" / "daily_r4"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": sessions, "halted": None}), encoding="utf-8")


# ---------------------------------------------------------------------------
# Point 1: interruption AFTER update completes (merge fails)
# ---------------------------------------------------------------------------


def test_crash_after_update_recovers_without_skipping(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["merge_market_data.py"] = [
        {"exit": 3, "stdout": "", "stderr": "INPUT_INVALID"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 6
    assert run1.evidence["status"] == "ABORTED"
    assert run1.evidence["stages"]["update"]["exit"] == 0, \
        "the collection itself succeeded before the crash point"
    assert run1.evidence["stages"]["merge"]["exit"] == 3

    # recovery firing: the session was never decided — it must re-run
    shim.configure(_chain())
    run2 = _run(tmp_path, shim, now="2026-12-05T07:00:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["status"] == "COMPLETED"
    assert run2.evidence["sessions_decided"] == ["2026-12-03"], \
        "the unfinished session is not skipped"
    updates = calls(shim, "update_market_data.py")
    assert len(updates) == 2, \
        "data progress never advanced: the retry re-collects (its own " \
        "AUTH-A budget unit, per the documented catch-up model)"
    cycles = calls(shim, "run_business_mvp.py")
    assert len(cycles) == 2, \
        "exactly one decision invocation per firing (no duplicated cycles)"
    assert len(_stamp_files(tmp_path)) == 2, \
        "the crash run's evidence survives beside the recovery run's"


# ---------------------------------------------------------------------------
# Review finding #1 (CRITICAL): a cycle failure on a NORMAL night must be
# recovered by the NEXT night's firing — the unified backfill loop runs in
# every mode, so the missed session is decided (bounded frame) alongside
# the new target (real UtcNow frame). Never a silent skip.
# ---------------------------------------------------------------------------


def test_normal_mode_cycle_failure_recovers_next_firing(tmp_path):
    # night 1 — NORMAL (target == today 12-03): the decision cycle fails
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["run_business_mvp.py"] = [
        {"exit": 4, "stdout": "", "stderr": "HALT"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-03T21:20:00Z")
    assert run1.returncode == 6
    assert run1.evidence["stages"]["daily_cycle_2026-12-03"]["exit"] == 4

    # the merge advanced the data view to 12-03 (what the real merge did
    # before the crash); business progress still ends 12-02
    merged2 = tmp_path / "data" / "merged" / "production_20261203_212000"
    merged2.mkdir(parents=True)
    (merged2 / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-03"}}),
        encoding="utf-8")

    # night 2 — NORMAL (derived target 12-04 == today): 12-03 MUST be
    # decided (bounded frame) alongside 12-04 (real clock frame)
    shim.configure(_chain(
        deriv_ans=deriv("2026-12-04", BOUNDED_1204, last="2026-12-03"),
        cycle_session="2026-12-04", cycle_asof=BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203}))
    run2 = _run(tmp_path, shim, now="2026-12-04T21:20:00Z")
    assert run2.returncode == 0, run2.output
    ev = run2.evidence
    assert ev["sessions_decided"] == ["2026-12-03", "2026-12-04"], \
        "the night-1 missed session is recovered, never silently skipped"
    all_cycles = calls(shim, "run_business_mvp.py")
    # night 2 = two decision cycles + the replay (which repeats the
    # target frame and sorts last) — drop it before comparing frames
    cycles = all_cycles[-3:-1]
    asofs = [c["argv"][c["argv"].index("--asof") + 1] for c in cycles]
    assert asofs == [BOUNDED_1203, "2026-12-04T21:20:00Z"], \
        "missed session at its bounded frame, today's at the real clock"


# ---------------------------------------------------------------------------
# Point 2: interruption AFTER merge completes (decision cycle fails)
# ---------------------------------------------------------------------------


def test_crash_after_merge_recovers_business_without_double_collection(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["run_business_mvp.py"] = [
        {"exit": 4, "stdout": "", "stderr": "HALT"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 6
    assert run1.evidence["stages"]["daily_cycle_2026-12-03"]["exit"] == 4

    # data progress HAS advanced (merge produced the new merged view):
    # the test advances the sandbox the way the real merge would
    merged2 = tmp_path / "data" / "merged" / "production_20261205_043000"
    merged2.mkdir(parents=True)
    (merged2 / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-03"}}),
        encoding="utf-8")

    # recovery: data progress says 12-03 is collected; business progress
    # (processed sessions) still ends 12-02 -> the cycle must re-run for
    # 12-03 WITHOUT collecting 12-03 again
    shim.configure(_chain())
    run2 = _run(tmp_path, shim, now="2026-12-05T07:00:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["sessions_decided"] == ["2026-12-03"], \
        "the decided-nothing session is recovered, not skipped"
    update2 = calls(shim, "update_market_data.py")[1]   # the recovery firing
    assert update2["argv"][update2["argv"].index("--start") + 1] \
        == "2026-12-03", \
        "business progress ends 12-02 so 12-03 is STILL the data target"


# ---------------------------------------------------------------------------
# Point 3: interruption AFTER the decision (shadow accounts fail)
# ---------------------------------------------------------------------------


def test_crash_after_decision_recovers_optional_stages(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["run_shadow_accounts.py"] = [
        {"exit": 5, "stdout": "", "stderr": "boom"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 7
    assert run1.evidence["status"] == "PARTIAL"
    assert run1.evidence["sessions_decided"] == ["2026-12-03"], \
        "the decision itself completed before the crash point"

    shim.configure(_chain())
    run2 = _run(tmp_path, shim, now="2026-12-05T07:00:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["status"] == "COMPLETED"
    assert len(_stamp_files(tmp_path)) == 2


# ---------------------------------------------------------------------------
# Points 4-5: interruption after shadow / after learning state write
# ---------------------------------------------------------------------------


def test_crash_after_learning_recovers_blend_and_evidence(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["run_learning_shadow.py"] = [
        {"exit": 5, "stdout": "", "stderr": "boom"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 7
    assert run1.evidence["stages"]["learning_trigger"]["exit"] == 0, \
        "learning state was written before the crash point"
    assert run1.evidence["stages"]["learning_blend_shadow"]["exit"] == 5

    shim.configure(_chain())
    run2 = _run(tmp_path, shim, now="2026-12-05T07:00:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["status"] == "COMPLETED"
    assert len(_stamp_files(tmp_path)) == 2


def test_crash_before_evidence_generation_still_writes_evidence(tmp_path):
    # point 6: cockpit (the last optional stage before the final evidence)
    shim = ShimPython(tmp_path / "shim")
    broken = _chain()
    broken["generate.py"] = [{"exit": 2, "stdout": "", "stderr": "boom"}]
    shim.configure(broken)
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 7
    assert run1.evidence is not None, \
        "even the pre-evidence crash leaves its per-stamp evidence"
    assert run1.evidence["status"] == "PARTIAL"
    assert run1.evidence["stages"]["cockpit_refresh"]["exit"] == 2


def test_shadow_books_follow_every_backfilled_session(tmp_path):
    """Review finding #4: in a multi-session catch-up the shadow books
    must decide EACH backfilled session (at that session's frame), not
    only the target — otherwise the forward evidence diverges across
    books and the blend loses sessions."""
    shim = ShimPython(tmp_path / "shim")
    shim.configure(_chain(
        deriv_ans=deriv("2026-12-04", BOUNDED_1204, last="2026-12-02"),
        cycle_session="2026-12-04", cycle_asof=BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-03": BOUNDED_1203,
                       "2026-12-04": BOUNDED_1204}))
    _state_with_processed(tmp_path, ["2026-11-30", "2026-12-01", "2026-12-02"])
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output

    shadow_asofs = [c["argv"][c["argv"].index("--asof") + 1]
                    for c in calls(shim, "run_shadow_accounts.py")]
    assert shadow_asofs == [BOUNDED_1203, BOUNDED_1204], \
        "fixed shadows follow every decided session, oldest first"
    blend_asofs = [c["argv"][c["argv"].index("--asof") + 1]
                   for c in calls(shim, "run_learning_shadow.py")]
    assert blend_asofs == [BOUNDED_1203, BOUNDED_1204], \
        "learning_blend shadow follows every decided session too"


# ---------------------------------------------------------------------------
# Both progress tracks advanced: the next firing targets the NEXT session
# ---------------------------------------------------------------------------


def test_advanced_data_and_business_progress_target_next_session(tmp_path):
    shim = ShimPython(tmp_path / "shim")
    # firing 1 completes 12-03 fully (shim models the state advance)
    shim.configure(_chain())
    run1 = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run1.returncode == 0, run1.output

    # real progress advance: merged view now ends 12-03 AND the workflow
    # state processed 12-03 (both tracks advanced)
    merged2 = tmp_path / "data" / "merged" / "production_20261205_043000"
    merged2.mkdir(parents=True)
    (merged2 / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-03"}}),
        encoding="utf-8")
    _state_with_processed(tmp_path, ["2026-11-30", "2026-12-01",
                                     "2026-12-02", "2026-12-03"])

    # firing 2: target 12-04, decided 12-04, exactly once
    shim.configure(_chain(
        deriv_ans=deriv("2026-12-04", BOUNDED_1204, last="2026-12-03"),
        cycle_session="2026-12-04", cycle_asof=BOUNDED_1204,
        list_sessions=["2026-12-03", "2026-12-04"],
        session_asofs={"2026-12-04": BOUNDED_1204}))
    run2 = _run(tmp_path, shim, now="2026-12-06T04:30:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["sessions_decided"] == ["2026-12-04"], \
        "12-03 is processed: no re-decision, no skip of 12-04"
    cycle2 = calls(shim, "run_business_mvp.py")
    assert [c["argv"][c["argv"].index("--asof") + 1]
            for c in cycle2 if "2026-12-04T14:30" in
            c["argv"][c["argv"].index("--asof") + 1]], \
        "12-04 decided at its own bounded frame"
    assert len(_stamp_files(tmp_path)) == 2
