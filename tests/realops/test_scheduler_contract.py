r"""AUTH-C scheduler contract pins (2026-12-04 final-acceptance repair).

P0-4 verification findings, pinned as code contracts:

1. CATCH-UP: the deployed wrapper's old weekend guard
   (``UtcNow.Date -ne $Target -> no-op``) dead-locked catch-up: with the
   snapshot window ending 2026-12-02, the derived target 2026-12-03 is a
   PAST date, so EVERY future firing (Sat 12-05 first!) exited 0 and the
   missed session could never self-heal — contradicting the AUTH-C
   package's 补采 promise. The canonical script must keep the
   future-only no-op (``-lt $Target``) and must NOT contain the old
   equality guard.
2. EVIDENCE: ``$CycleExit`` was referenced but never assigned — the real
   ``forward_run_20261202/acceptance_evidence.json`` carries
   ``"cycle_exit": null``. The canonical script must capture it.
3. SYNC: the repo copy is the canonical source for the deployed
   ``C:\shutu\runs\run_production.ps1``; the header must say so.
4. SNAPSHOT: refresh.ps1 must capture the run-identity settings the
   P0-4 verification relies on (InteractiveToken principal, lim time,
   StartWhenAvailable), and the local snapshot JSON carries them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

SCRIPT = REPO_ROOT / "scripts" / "run_production.ps1"
REFRESH = REPO_ROOT / "cockpit" / "refresh.ps1"
SNAPSHOT = REPO_ROOT / "cockpit" / "schedule_snapshot.json"


def _script_code() -> str:
    """The script with comment lines stripped (contracts bind the CODE)."""
    return "\n".join(
        ln for ln in _script_text().splitlines()
        if not ln.lstrip().startswith("#"))


def _script_text() -> str:
    assert SCRIPT.is_file(), \
        "scripts/run_production.ps1 (canonical copy) must exist"
    return SCRIPT.read_text(encoding="utf-8")


def test_catch_up_guard_replaces_equality_noop():
    code = _script_code()
    assert "-lt $Target" in code, \
        "future-target no-op must use -lt so a PAST target catches up"
    assert "-ne $Target" not in code, \
        "the old equality no-op dead-locked catch-up forever"
    assert "$targetCloseUtc = [datetime]::Parse" in code, \
        "publication wait anchor must stay defined"


def test_stage_exit_codes_are_captured_into_evidence():
    """2026-12-04 fix, restated for the readiness-gate structure: the old
    defect was $CycleExit referenced-but-never-assigned (evidence said
    cycle_exit: null). The wrapper now captures EVERY stage's exit at
    invocation (Add-Stage ... $rc) and writes the evidence at least at
    run start and at completion — the harness tests pin the behavior."""
    code = _script_code()
    assert "Add-Stage $Name $rc" in code, \
        "every stage invocation records its exit code"
    assert code.count("Write-Evidence") >= 4, \
        "evidence is written incrementally (crash leaves stages-so-far)"
    assert '"cycle_exit"' not in code.replace("cycle_exit = $CycleExit", ""), \
        "the null-prone legacy field is gone"


def test_wrapper_never_parks_and_pre_close_guard_is_no_op():
    """Directive 2026-12-15 §2 (migrated from the M7 wait-loop pin): the
    same-day publication WAIT is REMOVED — the 06:30 morning trigger only
    checks/backfills COMPLETED sessions, so a same-day firing whose
    close+publication has not passed must exit NO_OP before any stage
    (the 23:30 evening trigger owns the D-0 decision). The old loop
    parked the morning instance for hours and IgnoreNew-refused the
    evening trigger. Code contract: no Start-Sleep may exist anywhere in
    the wrapper (it must never park), the guard stays defined, and the
    run-lock heartbeat survives through the per-stage touches."""
    code = _script_code()
    assert "Start-Sleep" not in code, \
        "the wrapper must never park (no in-script sleep, directive §2)"
    guard = code.find("(UtcNow) -lt $targetCloseUtc")
    assert guard != -1, \
        "the same-day pre-close NO_OP guard must stay defined"
    assert "while ((UtcNow).Date -eq $Target" not in code, \
        "the publication-wait loop must stay removed (directive 2026-12-15 §2)"
    assert "evening trigger owns the D-0 decision" in code
    first_stage = code.find('Invoke-Stage "')
    assert first_stage != -1 and guard < first_stage, \
        "the pre-close guard runs before any stage CALL (the function " \
        "definition is not a call site)"


def test_stage_start_heartbeats_the_run_lock():
    """Final-review finding 4 (re-graded Important by effect): a single
    critical stage silently running longer than the 30-minute freshness
    window (e.g. the live update stalling on the vendor) leaves the
    run-lock stale MID-RUN — the §7 active-run test ban goes blind
    exactly while operations are in flight. Invoke-Stage must touch the
    lock at stage START (Add-Stage already covers stage completion)."""
    code = _script_code()
    start = code.find("function Invoke-Stage")
    assert start != -1, "Invoke-Stage must stay defined"
    end = code.find("\n}", start)
    body = code[start:end]
    touch = body.find("Touch-RunLock")
    invoke = body.find("& $Python @StageArgv")
    assert touch != -1 and invoke != -1
    assert touch < invoke, \
        "the lock must be touched before the stage process starts"


def test_freeze_gate_single_pre_stage_call_site():
    """Final-review finding 2, migrated (directive 2026-12-15 §2): the
    gate used to be RE-INVOKED after the same-day publication wait —
    that park no longer exists, so the wrapper keeps ONE pre-stage
    freeze-gate invocation covering the whole run."""
    code = _script_code()
    gate_calls = [m.start() for m in
                  re.finditer(r"(?<!function )Test-FreezeGate", code)]
    assert len(gate_calls) == 1, \
        "exactly one gate invocation (no unattended park to re-check)"
    first_stage = code.find('Invoke-Stage "')
    assert first_stage != -1 and gate_calls[0] < first_stage, \
        "the gate runs before any stage CALL"


def test_current_data_authorized_set_only_after_scope_check():
    """Readiness-gate §2 ordering pin: the signed environment may be set
    ONLY after the operator record's scope was verified (index of the
    scope gate < index of the env assignment, in code order)."""
    code = _script_code()
    gate = code.find("Test-AuthorizationScope $Target")
    env_set = code.find('$env:CURRENT_DATA_AUTHORIZED = "SIGNED"')
    assert gate != -1 and env_set != -1
    assert gate < env_set, \
        "CURRENT_DATA_AUTHORIZED=SIGNED must come AFTER the scope check"
    # and the VerifyOnly path (which never runs stages) must not set it:
    # between the VerifyOnly branch and the post-gate assignment the env
    # var name appears exactly once in the whole script — at the gate's
    # single assignment site AFTER it
    verify_pos = code.find("if ($VerifyOnly)")
    assert verify_pos < env_set
    assert code[verify_pos:env_set].count("CURRENT_DATA_AUTHORIZED") == 0, \
        "nothing between VerifyOnly and the gate signs the environment"


def test_canonical_copy_documents_freeze_deployment():
    """M9 (release-freeze round): formal scheduling runs a FROZEN git
    worktree — the wrapper's RepoRoot resolves script-relative (the
    frozen worktree runs its OWN copy; no machine-local path), the
    ExpectedRepoSha gate pins the accepted SHA with a clean-tree check,
    and generated cockpit artifacts land in the ops state tree so the
    frozen worktree cannot be dirtied by the run's own output."""
    src = _script_text()
    code = _script_code()
    assert "C:\\dev-projects" not in src, \
        "no machine-local repo path may remain in the wrapper"
    assert "Split-Path -Parent $PSScriptRoot" in code, \
        "RepoRoot must default script-relative (frozen worktree runs its own copy)"
    assert "ExpectedRepoSha" in code, "the freeze gate must exist"
    assert "--cockpit-dir" in code, \
        "cockpit generation must resolve its snapshot from the ops state tree"
    assert 'Join-Path $StateRoot "cockpit' in code, \
        "cockpit output must land OUTSIDE the frozen worktree"


def test_refresh_ps1_captures_run_identity_settings():
    src = REFRESH.read_text(encoding="utf-8")
    for field in ("principal_id", "logon_type", "start_when_available",
                  "execution_time_limit", "trigger_start"):
        assert field in src, f"snapshot must carry {field}"
    assert "Get-ScheduledTask" in src and "schedule_snapshot.json" in src
    # review finding #6: Task Scheduler State values are Ready/Running/
    # Queued/Disabled/Unknown — NEVER the literal "Enabled". The stale-
    # next-run nulling must key on Disabled (the only non-firing state),
    # so a freshly re-enabled task (Ready) keeps its NextRunTime.
    assert '-notin @("Disabled"' in src, \
        "next-run nulling must key on Disabled, not on a nonexistent " \
        "'Enabled' literal (re-enablement would blank the next run)"


def test_local_schedule_snapshot_carries_identity_fields():
    """The committed snapshot is a local query cache — its VALUES change
    with the machine; the STRUCTURE (extended field set) is pinned."""
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    for field in ("principal_id", "logon_type", "run_level",
                  "start_when_available", "execution_time_limit",
                  "multiple_instances", "trigger_type", "trigger_start",
                  "query_utc", "next_run_iso"):
        assert field in snap, f"snapshot missing {field}"
    assert snap["logon_type"] == "InteractiveToken", \
        "disclosed honestly: the unattended task requires a logged-on user"
    assert snap["start_when_available"] is True
    # next_run_iso is ISO only while the task can actually fire; the
    # Disabled branch (nulls + note) is pinned by
    # test_disabled_task_snapshot_never_advertises_a_next_run
    if str(snap.get("status")) != "Disabled":
        assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$",
                        str(snap["next_run_iso"]))


def test_disabled_task_snapshot_never_advertises_a_next_run():
    """Readiness-gate §2: while the task is Disabled it never fires, so
    the snapshot must null the next-run fields (the stored value would
    be stale) and carry the explanatory note."""
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if str(snap.get("status")) != "Disabled":
        assert pytest_approx_enabled_snapshot(snap), \
            "enabled snapshot must carry a real ISO next-run"
        return
    assert snap.get("next_run_iso") is None, \
        "Disabled task: next_run_iso must be null (stale stored value)"
    assert snap.get("next_run_time") is None, \
        "Disabled task: next_run_time must be null (stale stored value)"
    assert snap.get("next_run_note"), \
        "Disabled task: snapshot must explain why the next run is null"


def pytest_approx_enabled_snapshot(snap) -> bool:
    iso = str(snap.get("next_run_iso") or "")
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$", iso))
