"""Approval-gated cleanup of the two synthetic degradation entries
(readiness-gate §6, Task 7).

The production ledger `C:\\shutu\\state\\learning\\degradation_daily.json`
holds THREE entries: the legitimate 2026-12-02 production record and TWO
pytest-synthetic records (as_of 2024-01-02 and 2024-09-17 — full evidence
in artifacts/evidence/ops/2026-12-04_final_acceptance_repair/README.md).
The cleanup script may remove ONLY the two synthetic records, and only
when the live file still matches the frozen evidence byte-for-byte.

The EXECUTION is operator-approval gated: without --approval-note the
script refuses; under pytest it refuses the PRODUCTION path outright.
These tests exercise a tmp COPY of the frozen file only.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "maintenance" / \
    "cleanup_degradation_pollution_2026_12_05.py"
FROZEN = REPO_ROOT / "artifacts" / "evidence" / "ops" / \
    "2026-12-04_final_acceptance_repair" / \
    "degradation_daily_polluted_snapshot.json"
FROZEN_SHA = "DB7BB67D2C9C940B1F9BAF31D79D103E4FD25F8044E641BD9E51BC0055C1DFA2"

SUBPROCESS_ENV_BASE = {"PYTHONIOENCODING": "utf-8"}


def _run_script(*args: str, tmp_path: Path,
                env_extra: dict | None = None) -> tuple[int, str]:
    # env built at CALL time: a module-level snapshot would be taken at
    # collection, before pytest sets PYTEST_CURRENT_TEST — that exact
    # defect defeated the interlock in the 2026-12-04 incident
    # (INCIDENT_20261204_cleanup_execution.md) and must never return
    env = {**os.environ, **SUBPROCESS_ENV_BASE, **(env_extra or {})}
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=REPO_ROOT, timeout=120)
    return proc.returncode, proc.stdout + proc.stderr


def _frozen_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "degradation_daily.json"
    copy.write_bytes(FROZEN.read_bytes())
    return copy


def test_frozen_evidence_is_unchanged():
    assert hashlib.sha256(FROZEN.read_bytes()).hexdigest().upper() == FROZEN_SHA


def test_dry_run_plans_two_removals_and_keeps_production_record(tmp_path):
    copy = _frozen_copy(tmp_path)
    rc, out = _run_script("--file", str(copy), tmp_path=tmp_path)
    assert rc == 0, out
    assert "2024-01-02" in out and "2024-09-17" in out, \
        "both synthetic identities named for removal"
    assert "2026-12-02" in out, "the legitimate production record is kept"
    planned = json.loads(out[out.index("PLANNED_JSON_BEGIN")
                             + len("PLANNED_JSON_BEGIN"):
                             out.index("PLANNED_JSON_END")])
    assert len(planned["entries"]) == 1
    assert planned["entries"][0]["as_of"] == "2026-12-02"
    # top-level mirror follows the writer's shape (mirrors the kept entry)
    assert planned["schema"] == "learning_degradation_daily_v1"
    assert planned["as_of"] == "2026-12-02"
    assert planned["status"] == "NOT_EVALUABLE"
    assert planned["stream_source"] == "shadow_learning_blend_engine_flow"
    # dry run touches nothing
    assert hashlib.sha256(copy.read_bytes()).hexdigest().upper() == FROZEN_SHA


def test_execute_refused_without_approval_note(tmp_path):
    copy = _frozen_copy(tmp_path)
    rc, out = _run_script("--file", str(copy), "--execute",
                          tmp_path=tmp_path)
    assert rc == 2, out
    assert "APPROVAL_REQUIRED" in out
    assert hashlib.sha256(copy.read_bytes()).hexdigest().upper() == FROZEN_SHA, \
        "nothing was written without the operator's approval note"


def test_execute_with_approval_note_rewrites_atomically(tmp_path):
    copy = _frozen_copy(tmp_path)
    note = tmp_path / "approval_note.txt"
    note.write_text("APPROVED by operator jabin, 2026-12-05, session "
                    "evidence 2026-12-05_readiness_gate\n", encoding="utf-8")
    rc, out = _run_script("--file", str(copy), "--execute",
                          "--approval-note", str(note),
                          "--evidence-dir", str(tmp_path / "evidence"),
                          tmp_path=tmp_path)
    assert rc == 0, out
    cleaned = json.loads(copy.read_text(encoding="utf-8"))
    assert [e["as_of"] for e in cleaned["entries"]] == ["2026-12-02"]
    kept = cleaned["entries"][0]
    assert kept["reason"] == \
        ("shadow-account state C:\\shutu\\state\\shadow\\learning_blend\\"
         "daily_state.json holds fewer than two markable sessions — no "
         "return stream exists yet (EMPTY_SHADOW_STREAM)"), \
        "the legitimate record travels verbatim"
    assert cleaned["as_of"] == "2026-12-02"
    assert cleaned["updated_at"]  # the rewrite instant (writer shape)
    assert any(p.name.startswith("degradation_daily.json.pre_cleanup_")
               for p in copy.parent.iterdir()), "pre-cleanup backup kept"
    assert hashlib.sha256(copy.read_bytes()).hexdigest().upper() != FROZEN_SHA
    assert "before_sha256" in out and "after_sha256" in out


def test_tampered_file_stops_cleanup(tmp_path):
    copy = _frozen_copy(tmp_path)
    payload = json.loads(copy.read_text(encoding="utf-8"))
    payload["entries"][1]["status"] = "DEGRADED"   # any content drift
    copy.write_text(json.dumps(payload), encoding="utf-8")
    rc, out = _run_script("--file", str(copy), tmp_path=tmp_path)
    assert rc == 2, out
    assert "MISMATCH" in out, "cleanup refuses anything but the frozen bytes"


def test_entry_count_change_stops_cleanup(tmp_path):
    copy = _frozen_copy(tmp_path)
    payload = json.loads(copy.read_text(encoding="utf-8"))
    payload["entries"] = payload["entries"][:2]   # one entry vanished
    copy.write_text(json.dumps(payload), encoding="utf-8")
    rc, out = _run_script("--file", str(copy), tmp_path=tmp_path)
    assert rc == 2 and "MISMATCH" in out


def test_execute_refused_without_allow_default_target_flag(tmp_path):
    """Incident hardening: --execute against the PRODUCTION default is
    refused unless the operator ALSO passes --allow-default-target —
    this holds even if the pytest interlock ever fails again, so no
    test/automation can rewrite the real ledger (safe by construction:
    this invocation carries no such flag)."""
    note = tmp_path / "approval_note.txt"
    note.write_text("APPROVED\n", encoding="utf-8")
    rc, out = _run_script(
        "--execute", "--approval-note", str(note),
        env_extra={"PYTEST_CURRENT_TEST": "tests/realops/test_cleanup_plan.py::test_execute_refused_without_allow_default_target_flag"},
        tmp_path=tmp_path)   # NO --file: production default; NO flag
    assert rc == 2, out
    assert "DEFAULT_TARGET_REQUIRES_FLAG" in out


def test_execute_refused_under_pytest_on_production_path(tmp_path):
    """Second layer: with the flag supplied, the pytest interlock still
    refuses the production default under a pytest-marked environment
    (PYTEST_CURRENT_TEST injected explicitly at call time — the
    interlock's contract). Windows-only: the production default ledger
    lives at C:\\shutu, absent elsewhere."""
    if not Path(r"C:\shutu\state\learning\degradation_daily.json").is_file():
        pytest.skip(r"production default ledger (C:\shutu) is absent here")
    note = tmp_path / "approval_note.txt"
    note.write_text("APPROVED\n", encoding="utf-8")
    rc, out = _run_script(
        "--execute", "--approval-note", str(note),
        "--allow-default-target",
        env_extra={"PYTEST_CURRENT_TEST": "tests/realops/test_cleanup_plan.py::test_execute_refused_under_pytest_on_production_path"},
        tmp_path=tmp_path)   # production default + flag, under pytest
    assert rc == 2, out
    assert "PRODUCTION_PATH_UNDER_PYTEST" in out, \
        "a test session can never execute the cleanup on the real ledger"
