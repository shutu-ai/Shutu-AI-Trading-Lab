"""M9 operational version freeze (release-freeze round): formal
scheduling must run the FROZEN release — an independent git worktree at
the accepted SHA with a CLEAN worktree — never the dev worktree that
Claude Code / Codex may modify mid-flight.

Pinned here:

- ``-ExpectedRepoSha`` gate: HEAD short-SHA equality + clean
  ``git status --porcelain``; any drift BLOCKs (exit 5) with a
  ``freeze_check`` evidence stage before any stage runs;
- ``-VerifyOnly`` reports the freeze checks (repo_sha_match /
  repo_worktree_clean) and refuses on a mismatch;
- (text contracts in test_scheduler_contract.py pin the script-relative
  RepoRoot default and the cockpit output living OUTSIDE the frozen
  worktree, so the gate cannot be defeated by the run's own writes).

The behavioral tests use a REAL git repo (the fixture repo, committed
clean) — the gate's git calls run for real, offline.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .fixtures import deriv, make_secrets
from .harness import ShimPython, available_shell, build_fixture_repo, run_wrapper

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")

_GIT_ENV = {**os.environ,
            "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
            "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid"}


def _freeze_ready_repo(tmp_path: Path) -> tuple[Path, str]:
    """The fixture repo committed CLEAN (build_fixture_repo leaves its
    files untracked); returns (repo, short HEAD sha)."""
    repo = build_fixture_repo(tmp_path)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True,
                   capture_output=True, env=_GIT_ENV)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "fixture-freeze"],
                   check=True, capture_output=True, env=_GIT_ENV)
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
        check=True, capture_output=True, text=True, env=_GIT_ENV).stdout.strip()
    return repo, sha


def _sandbox_roots(tmp_path: Path) -> dict[str, Path]:
    roots = {"data": tmp_path / "data", "state": tmp_path / "state",
             "runs": tmp_path / "runs"}
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    base = roots["data"] / "merged" / "fixture_base"
    base.mkdir(parents=True, exist_ok=True)
    (base / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-02"}}),
        encoding="utf-8")
    return roots


def _run_frozen(tmp_path: Path, repo: Path, sha: str, *,
                verify_only: bool = False) -> tuple:
    """A future-target NO_OP run (minimal chain) with the freeze gate
    armed, or its -VerifyOnly shape. Returns (run, out_root)."""
    roots = _sandbox_roots(tmp_path)
    secrets = make_secrets(tmp_path)
    shim = ShimPython(tmp_path / "shim")
    # future target (12-05 > NowUtc 12-04): after derivation the wrapper
    # hits lock -> freeze gate -> auth -> NO_OP; only the derivation is shimmed
    shim.configure({"next_trading_day.py": [
        {"exit": 0, "stdout": deriv("2026-12-05", "2026-12-05T14:30:00+00:00")}]})
    args = ["-RepoRoot", str(repo),
            "-DataRoot", str(roots["data"]),
            "-StateDir", str(roots["state"] / "daily_r4"),
            "-StateRoot", str(roots["state"]),
            "-OutRoot", str(roots["runs"] / "production"),
            "-SecretsDir", str(secrets),
            "-LlmStateDir", str(roots["state"] / "llm"),
            "-Python", shim.exe,
            "-NowUtc", "2026-12-04T04:30:00Z",
            "-ExpectedRepoSha", sha]
    if verify_only:
        args.insert(0, "-VerifyOnly")
    run = run_wrapper(repo, args, sandbox=tmp_path, shim=shim)
    return run, roots["runs"] / "production"


def test_expected_sha_clean_repo_proceeds(tmp_path):
    repo, sha = _freeze_ready_repo(tmp_path)
    run, _ = _run_frozen(tmp_path, repo, sha)
    assert run.returncode == 0, run.output
    ev = run.evidence
    assert ev["run_mode"] == "NO_OP"
    assert ev["stages"]["freeze_check"]["exit"] == 0, \
        "the freeze gate passed on the expected SHA with a clean tree"


def test_sha_mismatch_blocks_with_freeze_check(tmp_path):
    repo, _sha = _freeze_ready_repo(tmp_path)
    run, _ = _run_frozen(tmp_path, repo, "0000000")
    assert run.returncode == 5, run.output
    ev = run.evidence
    assert ev["status"] == "BLOCKED"
    assert ev["stages"]["freeze_check"]["reason"] == "REPO_SHA_MISMATCH", \
        "a HEAD that moved off the approved SHA must refuse"


def test_dirty_worktree_blocks_with_freeze_check(tmp_path):
    repo, sha = _freeze_ready_repo(tmp_path)
    (repo / "configs" / "uncommitted_drift.yaml").write_text(
        "# an edit Claude Code / Codex left behind\n", encoding="utf-8")
    run, _ = _run_frozen(tmp_path, repo, sha)
    assert run.returncode == 5, run.output
    ev = run.evidence
    assert ev["status"] == "BLOCKED"
    assert ev["stages"]["freeze_check"]["reason"] == "REPO_WORKTREE_DIRTY", \
        "a dirty frozen worktree must refuse even at the right SHA"


def test_verify_only_reports_freeze_checks(tmp_path):
    repo, sha = _freeze_ready_repo(tmp_path)
    run, _ = _run_frozen(tmp_path, repo, "0000000", verify_only=True)
    assert run.returncode == 5, run.output
    assert "repo_sha_match = False" in run.output, \
        "VerifyOnly must report the freeze check explicitly"
