"""Harness self-tests (Task 3): the fixture repo, the recording shim,
and the real-shell wrapper runner all work — BEFORE the wrapper suites
of Tasks 4-6 rely on them.

Ruling (ledger, pre-flight): Task 3 runs the CURRENT wrapper with its
EXISTING parameter surface only (-RepoRoot/-DataRoot/...); the shim's
``-Python`` surface is exercised from Task 4 on. Here the wrapper is
proven to (a) execute under the harness shell with sandboxed params and
(b) fail closed (exit 5) when its python path is unusable; the shim is
proven directly: scripted answers served in order, invocations logged,
unscripted scripts exit 9 loudly.
"""

from __future__ import annotations

import json
import os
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


def _sandbox(tmp_path: Path) -> dict[str, Path]:
    d = tmp_path / "sandbox"
    roots = {"data": d / "data", "state": d / "state",
             "runs": d / "runs"}
    for root in roots.values():
        root.mkdir(parents=True)
    return roots


def test_wrapper_runs_under_harness_and_fails_closed_without_python(tmp_path):
    repo = build_fixture_repo(tmp_path)
    roots = _sandbox(tmp_path)
    run = run_wrapper(
        repo,
        ["-VerifyOnly",
         "-RepoRoot", str(repo),
         "-DataRoot", str(roots["data"]),
         "-StateDir", str(roots["state"] / "daily_r4"),
         "-StateRoot", str(roots["state"]),
         "-OutRoot", str(roots["runs"] / "production"),
         # M6: every root isolated — the production defaults for
         # -SecretsDir/-LlmStateDir are exactly what the wrapper now
         # refuses under pytest
         "-SecretsDir", str(roots["state"] / "secrets"),
         "-LlmStateDir", str(roots["state"] / "llm")],
        sandbox=tmp_path)
    assert run.returncode in (0, 5), run.output
    assert run.changed == [], "VerifyOnly writes nothing"
    if run.returncode == 5:
        assert "REFUSED" in run.output


def test_wrapper_bad_repo_fails_cleanly(tmp_path):
    repo = build_fixture_repo(tmp_path)
    roots = _sandbox(tmp_path)
    run = run_wrapper(
        repo,
        ["-VerifyOnly",
         "-RepoRoot", str(tmp_path / "nonexistent-repo"),
         "-DataRoot", str(roots["data"]),
         "-StateDir", str(roots["state"] / "daily_r4"),
         "-StateRoot", str(roots["state"]),
         "-OutRoot", str(roots["runs"] / "production"),
         "-SecretsDir", str(roots["state"] / "secrets"),
         "-LlmStateDir", str(roots["state"] / "llm")],
        sandbox=tmp_path)
    assert run.returncode == 5, run.output
    assert run.changed == []


def test_shim_records_invocations_and_serves_scripted_answers(tmp_path):
    shim = ShimPython(tmp_path)
    shim.configure({"update_market_data.py": [
        {"stdout": json.dumps({"status": "COLLECTED"}), "exit": 0},
        {"stdout": "", "exit": 6},
    ]})
    env = {**os.environ, "SHUTU_SHIM_DIR": str(shim.dir)}

    def _call(argv: list[str]) -> tuple[int, str]:
        proc = subprocess.run([shim.exe, *argv], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              env=env, timeout=60)
        return proc.returncode, proc.stdout + proc.stderr

    rc1, out1 = _call(["update_market_data.py", "--start", "2026-12-03"])
    assert rc1 == 0, out1
    assert '"status": "COLLECTED"' in out1
    rc2, _ = _call(["update_market_data.py", "--start", "2026-12-03"])
    assert rc2 == 6, "second queued answer served"
    rc3, out3 = _call(["update_market_data.py"])
    assert rc3 == 9, "exhausted queue is loud, not silent"
    assert "SHIM" in out3
    rc4, out4 = _call(["never_scripted.py"])
    assert rc4 == 9
    assert "unscripted" in out4

    calls = shim.invocations()
    assert ([c["script"] for c in calls]
            == ["update_market_data.py"] * 3 + ["never_scripted.py"])
    assert calls[0]["argv"] == ["--start", "2026-12-03"]
    assert calls[0]["seq"] == 0 and calls[3]["seq"] == 3


def test_shim_writes_outputs_next_to_argv_flag_and_logs_env(tmp_path):
    """Stage shims must be able to produce the artifacts the wrapper
    reads back (e.g. the cycle summary written next to --output-dir),
    and the log must carry the env facts tests assert on (which env
    NAMES were visible to the stage — values of secrets never are)."""
    shim = ShimPython(tmp_path)
    shim.configure({"run_business_mvp.py": [
        {"stdout": "ok", "exit": 0,
         "write": {"argv_flag": "--output-dir", "filename": "summary.json",
                   "content": {"action": "PENDING"}}},
    ]})
    env = {**os.environ, "SHUTU_SHIM_DIR": str(shim.dir),
           "CURRENT_DATA_AUTHORIZED": "SIGNED"}
    out_dir = tmp_path / "runs" / "daily_cycle_x"
    proc = subprocess.run(
        [shim.exe, "run_business_mvp.py", "--output-dir", str(out_dir),
         "--asof", "2026-12-03T14:30:00+00:00"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    written = json.loads(
        (out_dir / "summary.json").read_text(encoding="utf-8"))
    assert written == {"action": "PENDING"}
    call = shim.invocations()[0]
    assert call["env"]["CURRENT_DATA_AUTHORIZED"] == "SIGNED"
    assert call["argv"] == ["--output-dir", str(out_dir),
                            "--asof", "2026-12-03T14:30:00+00:00"]


def test_fixture_repo_is_a_real_git_repo(tmp_path):
    repo = build_fixture_repo(tmp_path)
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0
    assert len(proc.stdout.strip()) == 7
    assert (repo / "configs" / "current_calendar.yaml").is_file()
    assert (repo / "cockpit" / "generate.py").is_file()
    assert (repo / "cockpit" / "refresh.ps1").is_file()
