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
    merged2.mkdir(parents=True, exist_ok=True)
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
    merged2.mkdir(parents=True, exist_ok=True)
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
    merged2.mkdir(parents=True, exist_ok=True)
    (merged2 / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-03"}}),
        encoding="utf-8")
    _state_with_processed(tmp_path, ["2026-11-30", "2026-12-01",
                                     "2026-12-02", "2026-12-03"])

    # firing 2: target 12-04, decided 12-04, exactly once. The books are
    # caught up through 12-03 (D semantics: they hold every main-decided
    # session), so both stages run the target session only.
    _book_state(tmp_path, "B1_buy_hold_50_50",
                ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "learning_blend",
                ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"])
    _recovery_chain(shim,
                    sessions=["2026-12-03", "2026-12-04"],
                    asof_order=[("2026-12-04", BOUNDED_1204)],
                    n_shadow=1, n_blend=1)
    run2 = _run(tmp_path, shim, now="2026-12-06T04:30:00Z")
    assert run2.returncode == 0, run2.output
    assert run2.evidence["sessions_decided"] == ["2026-12-04"], \
        "12-03 is processed: no re-decision, no skip of 12-04"
    cycle2 = calls(shim, "run_business_mvp.py")
    assert [c["argv"][c["argv"].index("--asof") + 1]
            for c in cycle2 if "2026-12-04T14:30" in
            c["argv"][c["argv"].index("--asof") + 1]], \
        "12-04 decided at its own bounded frame"
    assert _asofs_of(shim, "run_shadow_accounts.py") == \
        [BOUNDED_1203, BOUNDED_1204], \
        "caught-up books: run 1 shadowed 12-03, run 2 shadows the target only"
    assert _asofs_of(shim, "run_learning_shadow.py") == \
        [BOUNDED_1203, BOUNDED_1204]
    assert len(_stamp_files(tmp_path)) == 2


# ---------------------------------------------------------------------------
# D (release-freeze round): cross-run book recovery — the main account
# decided a session in an earlier run whose shadow/learning_blend stage
# failed or crashed; the NEXT run's books must independently discover
# and recover it. Recovery candidates are bounded by the MAIN account's
# processed_sessions (its real decided sessions) plus today's decisions
# — never the snapshot's full history. A book is invoked for a session
# it lacks; a session present in EVERY fixed book is not re-invoked
# (DailyWorkflow.apply_decision is idempotent per session either way).
# ---------------------------------------------------------------------------

_B01 = "2026-12-01T14:30:00+00:00"
_B02 = "2026-12-02T14:30:00+00:00"
_B03 = BOUNDED_1203
_B04 = BOUNDED_1204


def _book_state(root: Path, name: str, processed: list[str]) -> None:
    d = root / "state" / "shadow" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": processed, "halted": None}), encoding="utf-8")


def _recovery_chain(shim: ShimPython, *, sessions: list[str],
                    asof_order: list[tuple[str, str]], n_shadow: int,
                    n_blend: int, last: str = "2026-12-03") -> None:
    """One success chain with an EXPLICIT next_trading_day queue order:
    [main deriv, collect-end, list-sessions, --session entries in call
    order]. The cycle's target --session call happens BEFORE the recovery
    stages' derivations, so the queue must mirror that exact order (the
    fixture helper's sorted-by-date order does not)."""
    deriv_entries = [
        {"exit": 0, "stdout": deriv("2026-12-04", _B04, last=last)},
        # --last-session-on-or-before (the collection-range END; R11 §5)
        {"exit": 0, "stdout": json.dumps({"requested": "2026-12-05",
                                          "session": "2026-12-04"})},
        {"exit": 0, "stdout": json.dumps({"sessions": sessions})},
    ]
    for iso, asof in asof_order:
        deriv_entries.append({"exit": 0, "stdout": json.dumps({
            "target_session": iso, "decision_asof_utc": asof,
            "information_available_at": asof,
            "availability_basis": "prev_bar_available_at"})})
    base = cycle_summary(session="2026-12-04")
    replay = dict(base)
    replay["idempotent_replay"] = True
    shim.configure({
        "next_trading_day.py": deriv_entries,
        "update_market_data.py": [
            {"exit": 0, "stdout": '{"status": "COLLECTED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "update_manifest.json",
                       "content": {"status": "COLLECTED", "symbols": {
                           "SPY": {"row_count": 1},
                           "QQQ": {"row_count": 1}}}}}],
        "merge_market_data.py": [
            {"exit": 0, "stdout": '{"status": "MERGED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "collection_manifest.json",
                       "content": {"schema": "collection_manifest_v1",
                                   "window": {"start": "2020-07-27",
                                              "end": "2026-12-04"}}}}],
        "fetch_info_events.py": [
            {"exit": 0, "stdout": "", "write": {
                "argv_flag": "--output-dir", "filename": "events.jsonl",
                "content": []}}],
        "run_business_mvp.py": [
            {"exit": 0, "stdout": "ok",
             "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                       "content": base}},
            {"exit": 0, "stdout": "ok",
             "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                       "content": replay}}],
        "run_shadow_accounts.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(n_shadow)],
        "run_learning_daily.py": [
            {"exit": 0, "stdout": json.dumps({"verdict": "DUE"})}],
        "run_learning_shadow.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(n_blend)],
        "run_ai_group_books.py": [
            {"exit": 0, "stdout": '{"groups": ["group_b_ai_fixed", '
                                  '"group_c_ai_adaptive"]}'}
            for _ in range(2 * max(n_shadow, n_blend, 1))],
        "run_daily_business_report.py": [
            {"exit": 0, "stdout": '{"status": "OK"}'}],
        "generate.py": [{"exit": 0, "stdout": "ok"}],
    })


def _asofs_of(shim: ShimPython, name: str) -> list[str]:
    return [c["argv"][c["argv"].index("--asof") + 1]
            for c in calls(shim, name)]


def test_books_recover_sessions_main_decided_without_them(tmp_path):
    """The brief's D scenario: main decided 12-01..12-03 (its state says
    so); the books have NO state (their stage crashed in the earlier
    run, or the blend book was deployed late). The next run (target
    12-04, CATCHUP) must invoke both books for EVERY main-decided
    session at that session's bounded frame, oldest first — not only
    today's target."""
    shim = ShimPython(tmp_path / "shim")
    _state_with_processed(tmp_path, ["2026-12-01", "2026-12-02", "2026-12-03"])
    _recovery_chain(
        shim,
        sessions=["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"],
        asof_order=[("2026-12-04", _B04),      # the cycle's own --session
                    ("2026-12-01", _B01),      # shadow recovery, oldest first
                    ("2026-12-02", _B02),
                    ("2026-12-03", _B03)],
        n_shadow=4, n_blend=4)
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    assert run.evidence["status"] == "COMPLETED"
    assert _asofs_of(shim, "run_shadow_accounts.py") == [_B01, _B02, _B03, _B04], \
        "fixed shadows recover every main-decided session at its bounded frame"
    assert _asofs_of(shim, "run_learning_shadow.py") == [_B01, _B02, _B03, _B04], \
        "learning_blend recovers the same sessions"
    assert run.evidence["shadow_sessions"] == \
        ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    assert run.evidence["learning_blend_sessions"] == \
        ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]


def test_caught_up_books_invoke_target_session_only(tmp_path):
    """Books already holding every main-decided session are NOT
    re-invoked for them — recovery adds only the gap (the target), and
    no bounded-asof derivations run for caught-up sessions."""
    shim = ShimPython(tmp_path / "shim")
    _state_with_processed(tmp_path, ["2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "B1_buy_hold_50_50",
                ["2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "learning_blend",
                ["2026-12-01", "2026-12-02", "2026-12-03"])
    _recovery_chain(shim,
                    sessions=["2026-12-01", "2026-12-02", "2026-12-03",
                              "2026-12-04"],
                    asof_order=[("2026-12-04", _B04)],
                    n_shadow=1, n_blend=1)
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    assert _asofs_of(shim, "run_shadow_accounts.py") == [_B04]
    assert _asofs_of(shim, "run_learning_shadow.py") == [_B04]
    assert run.evidence["shadow_sessions"] == ["2026-12-04"]
    derivs = calls(shim, "next_trading_day.py")
    assert len(derivs) == 4, \
        "main deriv + collect-end + list-sessions + the target bounded deriv"


def test_blend_recovers_while_fixed_shadows_are_caught_up(tmp_path):
    """Per-book independence: the fixed shadows hold everything, the
    blend book has nothing — only the blend recovers the missed
    sessions."""
    shim = ShimPython(tmp_path / "shim")
    _state_with_processed(tmp_path, ["2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "B1_buy_hold_50_50",
                ["2026-12-01", "2026-12-02", "2026-12-03"])
    _recovery_chain(
        shim,
        sessions=["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"],
        asof_order=[("2026-12-04", _B04),
                    ("2026-12-01", _B01),
                    ("2026-12-02", _B02),
                    ("2026-12-03", _B03)],
        n_shadow=1, n_blend=4)
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    assert _asofs_of(shim, "run_shadow_accounts.py") == [_B04], \
        "fixed shadows are caught up: target session only"
    assert _asofs_of(shim, "run_learning_shadow.py") == [_B01, _B02, _B03, _B04], \
        "the blend book independently recovers the missed sessions"


def test_fixed_shadow_gap_recovered_by_book_intersection(tmp_path):
    """A session missing from ANY fixed book must still be invoked (the
    lagging book recovers; the caught-up book's re-application is an
    idempotent replay). Here B1 lacks 12-03 while core_satellite has it:
    the shadow stage runs 12-03 (bounded frame) AND the target 12-04."""
    shim = ShimPython(tmp_path / "shim")
    _state_with_processed(tmp_path, ["2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "B1_buy_hold_50_50", ["2026-12-01", "2026-12-02"])
    _book_state(tmp_path, "core_satellite_70_30",
                ["2026-12-01", "2026-12-02", "2026-12-03"])
    _book_state(tmp_path, "learning_blend",
                ["2026-12-01", "2026-12-02", "2026-12-03"])
    _recovery_chain(
        shim,
        sessions=["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"],
        asof_order=[("2026-12-04", _B04),
                    ("2026-12-03", _B03)],
        n_shadow=2, n_blend=1)
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 0, run.output
    assert _asofs_of(shim, "run_shadow_accounts.py") == [_B03, _B04], \
        "the session ANY fixed book lacks is recovered (idempotent for the rest)"
    assert _asofs_of(shim, "run_learning_shadow.py") == [_B04]


def test_recovery_asof_failure_is_partial_not_abort(tmp_path):
    """Final-review finding 1: a recovery candidate whose bounded asof
    cannot be derived (e.g. a calendar revision reclassified an
    already-decided session) must degrade the OPTIONAL book stage to a
    disclosed PARTIAL — never Abort(6). A hard abort after the night's
    critical decision consumed its budget, with the book never gaining
    the session, would wedge EVERY later night at ABORTED(6) until
    manual state surgery. The unrecoverable session is skipped for that
    stage this night; the derived sessions still run."""
    shim = ShimPython(tmp_path / "shim")
    _state_with_processed(tmp_path, ["2026-12-01", "2026-12-02", "2026-12-03"])
    deriv_entries = [
        {"exit": 0, "stdout": deriv("2026-12-04", _B04, last="2026-12-03")},
        # --last-session-on-or-before (the collection-range END; R11 §5)
        {"exit": 0, "stdout": json.dumps({"requested": "2026-12-05",
                                          "session": "2026-12-04"})},
        {"exit": 0, "stdout": json.dumps(
            {"sessions": ["2026-12-01", "2026-12-02", "2026-12-03",
                          "2026-12-04"]})},
        # the cycle's own --session 12-04
        {"exit": 0, "stdout": json.dumps({
            "target_session": "2026-12-04", "decision_asof_utc": _B04,
            "information_available_at": _B04,
            "availability_basis": "prev_bar_available_at"})},
        # shadow recovery: 12-01 derives, 12-02 FAILS, 12-03 derives
        {"exit": 0, "stdout": json.dumps({
            "target_session": "2026-12-01", "decision_asof_utc": _B01,
            "information_available_at": _B01,
            "availability_basis": "prev_bar_available_at"})},
        {"exit": 1, "stdout": "", "stderr": "NOT_A_TRADING_SESSION"},
        {"exit": 0, "stdout": json.dumps({
            "target_session": "2026-12-03", "decision_asof_utc": _B03,
            "information_available_at": _B03,
            "availability_basis": "prev_bar_available_at"})},
        # blend stage re-derives 12-02 (still unmapped): fails again
        {"exit": 1, "stdout": "", "stderr": "NOT_A_TRADING_SESSION"},
    ]
    base = cycle_summary(session="2026-12-04")
    replay = dict(base)
    replay["idempotent_replay"] = True
    shim.configure({
        "next_trading_day.py": deriv_entries,
        "update_market_data.py": [
            {"exit": 0, "stdout": '{"status": "COLLECTED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "update_manifest.json",
                       "content": {"status": "COLLECTED", "symbols": {
                           "SPY": {"row_count": 1},
                           "QQQ": {"row_count": 1}}}}}],
        "merge_market_data.py": [
            {"exit": 0, "stdout": '{"status": "MERGED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "collection_manifest.json",
                       "content": {"schema": "collection_manifest_v1",
                                   "window": {"start": "2020-07-27",
                                              "end": "2026-12-04"}}}}],
        "fetch_info_events.py": [
            {"exit": 0, "stdout": "", "write": {
                "argv_flag": "--output-dir", "filename": "events.jsonl",
                "content": []}}],
        "run_business_mvp.py": [
            {"exit": 0, "stdout": "ok",
             "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                       "content": base}},
            {"exit": 0, "stdout": "ok",
             "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                       "content": replay}}],
        "run_shadow_accounts.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(3)],
        "run_learning_daily.py": [
            {"exit": 0, "stdout": json.dumps({"verdict": "DUE"})}],
        "run_learning_shadow.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(3)],
        "run_ai_group_books.py": [
            {"exit": 0, "stdout": '{"groups": ["group_b_ai_fixed", '
                                  '"group_c_ai_adaptive"]}'}
            for _ in range(6)],
        "run_daily_business_report.py": [
            {"exit": 0, "stdout": '{"status": "OK"}'}],
        "generate.py": [{"exit": 0, "stdout": "ok"}],
    })
    run = _run(tmp_path, shim, now="2026-12-05T04:30:00Z")
    assert run.returncode == 7, \
        f"a recovery-asof failure is PARTIAL, never ABORTED(6): {run.output}"
    ev = run.evidence
    assert ev["status"] == "PARTIAL"
    assert "shadow_accounts" in ev["failed_optional_stages"]
    assert "learning_blend_shadow" in ev["failed_optional_stages"]
    assert ev["stages"]["shadow_accounts"]["reason"] == \
        "RECOVERY_ASOF_UNAVAILABLE(2026-12-02)", \
        "the unrecoverable session is disclosed by name"
    assert ev["shadow_sessions"] == ["2026-12-01", "2026-12-03", "2026-12-04"], \
        "the derived sessions still run; only the failed one is skipped"
    assert ev["stages"]["learning_trigger"]["exit"] == 0, \
        "the night's remaining optional stages still ran (no abort)"
