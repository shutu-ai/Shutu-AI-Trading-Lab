"""M6 credential isolation (release-freeze round): every test and the
harness must run the wrapper with an ISOLATED SecretsDir — production
credentials must never be LOADED, even when no network request follows.

Three layers:

1. Wrapper guard: a pytest-spawned wrapper (PYTEST_CURRENT_TEST
   propagates to child processes) that still carries any
   production-shaped root refuses BEFORE the secrets are dot-sourced.
2. Harness guard: ``run_wrapper`` refuses production-shaped root args
   before spawning (defense in depth — fails in-test, not in the
   child).
3. Text-position contract: the guard must sit before the first secret
   dot-source — the unset/default ``-SecretsDir`` case (which points at
   the REAL ``C:\\shutu\\secrets``) can never be exercised live, so it
   is pinned by code order.

The behavioral test is hermetic in BOTH phases: its -SecretsDir points
at a production-shaped path that does NOT exist, so the pre-fix wrapper
fails its dot-source without ever loading the real key file, and the
post-fix wrapper refuses before sourcing anything.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from .fixtures import make_secrets
from .harness import (
    REPO_ROOT,
    ShimPython,
    available_shell,
    build_fixture_repo,
    run_wrapper,
)

pytestmark = pytest.mark.skipif(
    available_shell() is None or sys.platform != "win32",
    reason="wrapper harness needs a Windows PowerShell")

PRODUCTION_SHAPED_SECRETS = r"C:\shutu\secrets_no_test_access"


def _run_with_secrets(tmp_path: Path, shim: ShimPython,
                      secrets_dir: str):
    """``run_sandboxed`` with an EXPLICIT -SecretsDir that is allowed to
    be production-shaped (this test exists to prove the wrapper's own
    refusal; the harness guard itself is proven separately)."""
    repo = build_fixture_repo(tmp_path)
    roots = {"data": tmp_path / "data", "state": tmp_path / "state",
             "runs": tmp_path / "runs"}
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    base_dir = roots["data"] / "merged" / "fixture_base"
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-02"}}),
        encoding="utf-8")
    args = ["-RepoRoot", str(repo),
            "-DataRoot", str(roots["data"]),
            "-StateDir", str(roots["state"] / "daily_r4"),
            "-StateRoot", str(roots["state"]),
            "-OutRoot", str(roots["runs"] / "production"),
            "-SecretsDir", secrets_dir,
            "-LlmStateDir", str(roots["state"] / "llm"),
            "-Python", shim.exe,
            "-NowUtc", "2026-12-05T04:30:00Z"]
    return run_wrapper(repo, args, sandbox=tmp_path, shim=shim,
                       allow_production_shaped=True)


def test_wrapper_refuses_production_roots_under_pytest(tmp_path):
    shim = ShimPython(tmp_path / "shim")   # deliberately UNSCRIPTED
    run = _run_with_secrets(tmp_path, shim, PRODUCTION_SHAPED_SECRETS)
    assert run.returncode == 5, run.output
    assert "TEST_CONTEXT_WITH_PRODUCTION_PATHS" in run.output, \
        "the refusal must name the test-context guard (M6)"
    assert shim.invocations() == [], \
        "the guard fires before ANY python stage (no derivation call)"
    assert run.changed == [], \
        "the refusal leaves zero writes — no lock, no evidence, no dirs"


def test_harness_refuses_production_root_args(tmp_path):
    repo = build_fixture_repo(tmp_path)
    with pytest.raises(AssertionError, match="production-shaped roots"):
        run_wrapper(
            repo,
            ["-VerifyOnly", "-RepoRoot", str(repo),
             "-SecretsDir", r"C:\shutu\secrets"],
            sandbox=tmp_path)


def test_secret_guard_precedes_secret_sourcing():
    """The unset/default -SecretsDir case points at the REAL secrets —
    it can never be exercised live, so the guard's position (before the
    first dot-source) is pinned by code contract."""
    code = "\n".join(
        ln for ln in (REPO_ROOT / "scripts" / "run_production.ps1")
        .read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith("#"))
    guard = code.find("PYTEST_CURRENT_TEST")
    first_source = code.find(". (Join-Path $SecretsDir")
    assert guard != -1, "the M6 test-context guard must exist"
    assert first_source != -1, "the secret dot-source must exist"
    assert guard < first_source, \
        "the guard must refuse BEFORE production secrets can be sourced"


def test_fixture_secrets_are_placeholder_only(tmp_path):
    """The shared fixture secrets dir carries PLACEHOLDER values only —
    the isolation suite itself never touches real key material."""
    secrets = make_secrets(tmp_path)
    body = (secrets / "alpaca.env.ps1").read_text(encoding="utf-8")
    assert "placeholder" in body, "fixture keys must be placeholders"
    assert secrets == tmp_path / "secrets", \
        "fixture secrets live inside the tmp sandbox, never at C:\\shutu"
