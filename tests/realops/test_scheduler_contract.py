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


def test_cycle_exit_is_captured_for_evidence():
    code = _script_code()
    assert "$CycleExit = $LASTEXITCODE" in code
    assert "cycle_exit = $CycleExit" in code
    # and the abort path reports the captured code, not a bare status
    assert 'stage="daily_cycle"; exit=$CycleExit' in code


def test_canonical_copy_documents_deployment_target():
    src = _script_text()
    assert "C:\\shutu\\runs\\run_production.ps1" in src
    assert "Copy-Item" in src, "the sync command must be stated"


def test_refresh_ps1_captures_run_identity_settings():
    src = REFRESH.read_text(encoding="utf-8")
    for field in ("principal_id", "logon_type", "start_when_available",
                  "execution_time_limit", "trigger_start"):
        assert field in src, f"snapshot must carry {field}"
    assert "Get-ScheduledTask" in src and "schedule_snapshot.json" in src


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
