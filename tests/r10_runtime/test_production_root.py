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
