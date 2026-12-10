r"""ProductionStateRoot — the R10 production runtime's dedicated write
gate (directive 2026-12-10 §2).

The dev gate (``DevStateRoot``) refuses ``C:\shutu`` and stays
byte-untouched. The production runtime needs the OPPOSITE authorization:
write exactly its own state root (``C:\shutu\state\r10``) and nothing
else — a minimal production mode with a dedicated directory grant, not
an opening of the isolation gate. These tests pin:

- ``bind()`` refuses entirely under pytest (a test never holds a
  production-rooted gate; writer-level interlocks remain the backstop);
- the authorized root is a FIXED literal — env vars, config files and
  operator arguments can never point it anywhere else;
- ``resolve()`` containment on the FULLY RESOLVED path (``..`` traversal
  and junction redirection are refused);
- the authorized write set / shared ledger file list are exact constants
  (the ONE source of truth the pytest production guard keys its
  exclusion on — drift between the two fails this suite).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from trading_lab.data import production_root as pr
from trading_lab.data.dev_root import DevRootError


def test_bind_refuses_under_pytest() -> None:
    """The suite IS a pytest context (PYTEST_CURRENT_TEST set by the
    runner) — the production bind must refuse before any evaluation."""
    with pytest.raises(DevRootError, match="PRODUCTION_BIND_UNDER_PYTEST"):
        pr.ProductionStateRoot.bind()


def test_authorize_refuses_unauthorized_root() -> None:
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_NOT_AUTHORIZED"):
        pr._authorize(Path(r"C:\shutu\state\other"))


def test_authorize_refuses_redirected_root(
    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pr, "_is_reparse_point", lambda path: True)
    with pytest.raises(DevRootError, match="ROOT_IS_REDIRECTED"):
        pr._authorize(pr.R10_PRODUCTION_STATE_ROOT)


def test_resolve_containment_passes_inside(tmp_path: Path) -> None:
    root = pr.ProductionStateRoot._bind_for_tests(tmp_path / "state")
    resolved = root.resolve("runtime/heartbeat.json")
    assert resolved == (tmp_path / "state" / "runtime" / "heartbeat.json")


def test_resolve_refuses_traversal_escape(tmp_path: Path) -> None:
    root = pr.ProductionStateRoot._bind_for_tests(tmp_path / "state")
    with pytest.raises(DevRootError, match="OUTSIDE_AUTHORIZED_ROOT"):
        root.resolve("../escape.json")


def test_test_only_constructor_refuses_production_roots(
    tmp_path: Path,
) -> None:
    """Final-review #3: the fixture constructor is the documented test
    entry — it must NEVER hand a test a gate rooted at the real
    production tree (the session guard is blind to the r10 subtree by
    design, so a production-rooted instance in a test would have NO
    refusing layer left). Mirrors the dev gate's fixture constructor."""
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        pr.ProductionStateRoot._bind_for_tests(pr.R10_PRODUCTION_STATE_ROOT)
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        pr.ProductionStateRoot._bind_for_tests(
            pr.R10_PRODUCTION_STATE_ROOT / "runtime")


def test_bare_constructor_refuses_production_roots(tmp_path: Path) -> None:
    """Final-review #3: even the raw dataclass constructor must refuse
    a production root — no construction pathway may yield a working
    production-rooted instance."""
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        pr.ProductionStateRoot(root=pr.R10_PRODUCTION_STATE_ROOT)
    # a sandbox construction stays fine
    gate = pr.ProductionStateRoot(root=tmp_path / "sandbox")
    assert gate.root == tmp_path / "sandbox"


def test_authorized_marker_cannot_bypass_the_refusal(tmp_path: Path) -> None:
    """12-10 directive §2 (no-bypass confirmation): `authorized=True`
    through the PLAIN constructor must NOT reproduce bind()'s private
    construction — __post_init__ refuses production roots
    unconditionally, and only bind() (past __init__) assembles the real
    gate. RED on the pre-fix code, where the marker skipped the check."""
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        pr.ProductionStateRoot(root=pr.R10_PRODUCTION_STATE_ROOT,
                               authorized=True)
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        pr.ProductionStateRoot(root=Path(r"C:\shutu\state\daily_r4"),
                               authorized=True)


def test_production_root_refusal_is_platform_robust() -> None:
    """12-10 directive §2 (ubuntu CI run 48585416025 RED): the refusal
    must fire from normalized STRING containment — on a POSIX host the
    Windows-literal constants are single filenames whose backslashes
    never nest under Path semantics. Normalize both sides, compare as
    strings (mirrors the guard's exclusion matcher)."""
    refusal = pr._refuse_known_production_roots
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        refusal(pr.R10_PRODUCTION_STATE_ROOT)
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        refusal(pr.R10_PRODUCTION_STATE_ROOT / "runtime" / "heartbeat.json")
    with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
        refusal(Path(r"C:\shutu\runs\production\acceptance_evidence.json"))
    # non-production paths pass through untouched
    refusal(Path(r"D:\other\tree"))


def test_constants_exact() -> None:
    assert pr.R10_PRODUCTION_STATE_ROOT == Path(r"C:\shutu\state\r10")
    assert pr.R10_PRODUCTION_EVIDENCE_ROOT == Path(r"C:\shutu\runs\r10")
    assert pr.R10_PRODUCTION_WRITES == (
        Path(r"C:\shutu\state\r10"), Path(r"C:\shutu\runs\r10"))
    assert pr.SHARED_LEDGER_FILES == (
        Path(r"C:\shutu\state\llm\budget.sqlite3"),
        Path(r"C:\shutu\state\llm\llm_calls.jsonl"),
        Path(r"C:\shutu\state\llm\assessment_cache.jsonl"),
    )


def test_test_only_constructor_stays_off_the_public_surface() -> None:
    assert "ProductionStateRoot" in pr.__all__
    assert "_bind_for_tests" not in pr.__all__
    assert "_authorize" not in pr.__all__
