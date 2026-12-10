"""``scripts/run_r10_runtime.ps1`` — the R10 production wrapper
(directive 2026-12-10 §2/§3).

Pinned here (offline, hermetic — the real wrapper under a real
PowerShell, python shimmed):

- ``-VerifyOnly``: value-blind preflight green path exits 0 with ZERO
  writes; a missing/structurally-invalid stream auth record fails
  (exit 5); a LIVE single-instance pid lock fails (exit 5);
- ``-Once`` (the bounded probe): evidence JSON schema
  ``r10_runtime_evidence_v1`` written under ``<RunsRoot>\\evidence`` with
  the tick fields parsed from the python stdout, assessment/heartbeat
  facts, and mode PROBE; argv carries ``--production``;
- the freeze gate blocks an operational run on a SHA mismatch
  (exit 5, REPO_SHA_MISMATCH) before python is invoked;
- the M6 test-context guard refuses production-shaped roots (exit 5).

Secret values never appear anywhere: the preflight reads key NAMES only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .fixtures import make_secrets
from .harness import (
    ShimPython,
    available_shell,
    build_fixture_repo,
    run_wrapper,
)

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")

_GIT_ENV = {**os.environ,
            "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
            "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid"}

WRAPPER = Path(__file__).resolve().parents[3] / "scripts" / "run_r10_runtime.ps1"

_STREAM_RECORD = {
    "authorization_ref": "AUTH-A-RT-TEST",
    "attested_by": "test",
    "attested_at": "2026-12-10",
    "scope": {"start": "2026-12-08", "end": "2027-03-08",
              "symbols": ["SPY", "QQQ"], "feed": "iex", "timeframe": "1Min"},
}


def _fixture_repo(tmp_path: Path) -> Path:
    repo = build_fixture_repo(tmp_path)
    (repo / "configs" / "provider_activation_r10.yaml").write_text(
        "# fixture activation (structure validated by the python side)\n"
        "llm:\n  budget_usd: 20\n  max_calls: 1000\n",
        encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True,
                   capture_output=True, env=_GIT_ENV)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "fixture-r10"],
                   check=True, capture_output=True, env=_GIT_ENV)
    return repo


def _state_root(tmp_path: Path, *, with_record: bool = True) -> Path:
    state = tmp_path / "state"
    (state / "auth" / "sources").mkdir(parents=True, exist_ok=True)
    if with_record:
        (state / "auth" / "stream_auth_a_rt_batch2_record.json").write_text(
            json.dumps(_STREAM_RECORD), encoding="utf-8")
    return state


def _args(repo: Path, state: Path, runs: Path, shim: ShimPython | None,
          *extra: str, secrets: Path | None = None) -> list[str]:
    argv = ["-RepoRoot", str(repo), "-StateRoot", str(state),
            "-RunsRoot", str(runs),
            "-Python", shim.exe if shim else sys.executable]
    if secrets is not None:
        argv += ["-SecretsDir", str(secrets)]
    return argv + list(extra)


def test_verify_only_green_writes_nothing(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    proc = run_wrapper(repo, _args(repo, state, runs, None, "-VerifyOnly",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 0, proc.output
    assert "VERIFY_ONLY: PASS" in proc.output
    assert proc.changed == [], (
        f"VerifyOnly must leave ZERO writes, changed: {proc.changed}")
    assert "stream_auth_record_structure = True" in proc.output


def test_verify_only_missing_record_fails(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path, with_record=False)
    runs = tmp_path / "runs"
    runs.mkdir()
    proc = run_wrapper(repo, _args(repo, state, runs, None, "-VerifyOnly",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 5
    assert "stream_auth_record_present = False" in proc.output


def test_verify_only_live_pid_lock_fails(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    (state / "runtime").mkdir(parents=True, exist_ok=True)
    (state / "runtime" / "runtime.pid").write_text(
        str(os.getpid()), encoding="utf-8")   # THIS pytest process is live
    runs = tmp_path / "runs"
    runs.mkdir()
    proc = run_wrapper(repo, _args(repo, state, runs, None, "-VerifyOnly",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 5
    assert "ALREADY_RUNNING" in proc.output


def test_once_probe_writes_evidence_v1(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    (state / "runtime").mkdir(parents=True, exist_ok=True)
    assessment = state / "runtime" / "assessment_latest.json"
    assessment.write_text('{"assessment_id": "T-1"}', encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    shim = ShimPython(tmp_path)
    shim.configure({"run_r10_runtime.py": [{
        "stdout": json.dumps({
            "phase": "MARKET_OPEN", "stream_state": "CONNECTED",
            "analyses_triggered": 1, "tick_index": 1, "stops": []}),
        "exit": 0}]})
    proc = run_wrapper(repo, _args(repo, state, runs, shim, "-Once",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=shim, wrapper=WRAPPER)
    assert proc.returncode == 0, proc.output
    invocations = shim.invocations()
    assert len(invocations) == 1
    assert "--production" in invocations[0]["argv"]
    assert "--once" in invocations[0]["argv"]
    ev = json.loads(
        (runs / "evidence" / "r10_runtime_evidence.json").read_text(
            encoding="utf-8"))
    assert ev["wrapper_schema"] == "r10_runtime_evidence_v1"
    assert ev["mode"] == "PROBE"
    assert ev["exit_code"] == 0
    assert ev["tick"]["phase"] == "MARKET_OPEN"
    assert ev["tick"]["stream_state"] == "CONNECTED"
    assert ev["assessment_latest"]["present"] is True
    assert ev["assessment_latest"]["sha256"]
    assert ev["heartbeat"]["present"] is False


def test_once_probe_unparsable_stdout_records_null_tick(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    shim = ShimPython(tmp_path)
    shim.configure({"run_r10_runtime.py": [{"stdout": "", "exit": 0}]})
    proc = run_wrapper(repo, _args(repo, state, runs, shim, "-Once",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=shim, wrapper=WRAPPER)
    assert proc.returncode == 0
    ev = json.loads(
        (runs / "evidence" / "r10_runtime_evidence.json").read_text(
            encoding="utf-8"))
    assert "tick" not in ev or ev.get("tick") in (None, {}), ev.get("tick")


def test_freeze_gate_blocks_sha_mismatch_before_python(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    shim = ShimPython(tmp_path)   # would exit 9 if invoked — must NOT be
    proc = run_wrapper(
        repo,
        _args(repo, state, runs, shim, "-Once", "-ExpectedRepoSha",
              "deadbee", secrets=make_secrets(tmp_path)),
        sandbox=tmp_path, shim=shim, wrapper=WRAPPER)
    assert proc.returncode == 5
    assert "REPO_SHA_MISMATCH" in proc.output
    assert shim.invocations() == [], "python must not run past a freeze block"


def test_m6_guard_refuses_production_shaped_roots(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    proc = run_wrapper(
        repo,
        ["-VerifyOnly", "-RepoRoot", str(repo),
         "-StateRoot", "C:\\shutu\\state\\r10",
         "-RunsRoot", str(tmp_path / "runs"), "-Python", "x"],
        sandbox=tmp_path, allow_production_shaped=True,
        wrapper=WRAPPER)
    assert proc.returncode == 5
    assert "TEST_CONTEXT_WITH_PRODUCTION_PATHS" in proc.output


def test_verify_only_accepts_batch2_record_shape(tmp_path: Path) -> None:
    """The AUTH-A-RT batch-2 record has NO flat scope.symbols — the
    symbol list lives in scope.existing/scope.added (value-blind: key
    NAMES only). The production record IS batch-2; the preflight must
    accept both shapes (the python parser validates the real scope)."""
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path, with_record=False)
    # the REAL production record shape (mirrored from the migrated
    # batch-2 record — top level carries schema/batch/approval keys, NOT
    # authorization_ref; value-blind: key names only)
    batch2 = {
        "schema": "auth_a_rt_batch2_record_v1", "batch": 2,
        "approved_by": "owner", "approved_at_utc": "2026-12-09",
        "activation": {"kind": "STREAM"},
        "separation": {"note": "test"},
        "scope": {"start": "2026-12-09", "end": "2027-03-08",
                  "feed": "iex", "timeframe": "1Min", "limit": 1,
                  "existing": ["SPY", "QQQ"], "added": ["XLF"],
                  "subscription_total": 3},
    }
    (state / "auth" / "stream_auth_a_rt_batch2_record.json").write_text(
        json.dumps(batch2), encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    proc = run_wrapper(repo, _args(repo, state, runs, None, "-VerifyOnly",
                       secrets=make_secrets(tmp_path)),
                       sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 0, proc.output
    assert "stream_auth_record_structure = True" in proc.output


def test_credentials_resolve_from_secrets_dir_value_blind(tmp_path):
    """The runtime process reads credentials from ENVIRONMENT VARIABLES
    only; scheduled tasks get a bare environment — the wrapper must
    dot-source the secrets loaders (values never printed) and the
    preflight must report their PRESENCE (names only)."""
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    secrets = make_secrets(tmp_path)
    proc = run_wrapper(
        repo,
        ["-VerifyOnly", "-RepoRoot", str(repo), "-StateRoot", str(state),
         "-RunsRoot", str(runs), "-Python", sys.executable,
         "-SecretsDir", str(secrets)],
        sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 0, proc.output
    assert "alpaca_creds_env_names = True" in proc.output
    assert "deepseek_creds_env_name = True" in proc.output
    # value-blind: the fixture's placeholder VALUES never reach stdout
    assert "placeholder-fixture-key-id" not in proc.output


def test_freeze_gate_fails_closed_when_git_status_fails(tmp_path):
    """Final-review #4: an operational freeze gate that reads a FAILED
    `git status --porcelain` as CLEAN is a broken lock (the daily
    wrapper fails closed with REPO_UNREADABLE). A corrupted .git/index
    makes rev-parse answer (HEAD SHA intact) while status dies with
    exit 128 — the gate must BLOCK, not run on an unverifiable tree."""
    repo = _fixture_repo(tmp_path)
    (repo / ".git" / "index").write_bytes(b"garbage")
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short",
                           "HEAD"], capture_output=True, text=True,
                          env=_GIT_ENV).stdout.strip()
    assert head, "fixture repo must answer rev-parse despite the index"
    status_rc = subprocess.run(["git", "-C", str(repo), "status",
                                "--porcelain"], capture_output=True,
                               env=_GIT_ENV).returncode
    assert status_rc != 0, "scenario precondition: status must fail"
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    shim = ShimPython(tmp_path)   # would exit 9 if invoked — must NOT be
    proc = run_wrapper(
        repo,
        _args(repo, state, runs, shim, "-Once", "-ExpectedRepoSha", head,
              secrets=make_secrets(tmp_path)),
        sandbox=tmp_path, shim=shim, wrapper=WRAPPER)
    assert proc.returncode == 5, proc.output
    assert "REPO_UNREADABLE" in proc.output
    assert shim.invocations() == [], "python must not run past a broken git"


def test_missing_secrets_dir_fails_preflight(tmp_path):
    repo = _fixture_repo(tmp_path)
    state = _state_root(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    proc = run_wrapper(
        repo,
        ["-VerifyOnly", "-RepoRoot", str(repo), "-StateRoot", str(state),
         "-RunsRoot", str(runs), "-Python", sys.executable,
         "-SecretsDir", str(tmp_path / "no_such_secrets")],
        sandbox=tmp_path, shim=None, wrapper=WRAPPER)
    assert proc.returncode == 5
    assert "alpaca_creds_env_names = False" in proc.output


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
