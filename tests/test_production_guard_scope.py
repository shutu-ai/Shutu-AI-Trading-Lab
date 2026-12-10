r"""Production-guard exclusion scope (directive 2026-12-10 §2/§3/§11).

The pytest session guard fails on ANY change under ``C:\shutu``. With
the R10 runtime in authorized CONTINUOUS production (directive §3), it
legitimately writes its own state/evidence subtree and appends to the
ONE shared DeepSeek budget ledger around the clock — the guard must
tolerate exactly THAT and nothing more, keyed on the SAME constants the
production gate enforces (``trading_lab.data.production_root``), so the
two can never drift.

Covered (still fails the session): everything else under ``C:\shutu`` —
the daily chain state, shadow books, cockpit, learning state, the
legacy llm_calls.sqlite3 fragment, auth_states.json, and any unexpected
new directory.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from helpers_production_guard import is_excluded_production_path  # noqa: E402
from trading_lab.data.production_root import (  # noqa: E402
    R10_PRODUCTION_EVIDENCE_ROOT,
    R10_PRODUCTION_STATE_ROOT,
    SHARED_LEDGER_FILES,
)


def test_r10_state_subtree_excluded() -> None:
    assert is_excluded_production_path(
        R10_PRODUCTION_STATE_ROOT / "runtime" / "heartbeat.json")
    assert is_excluded_production_path(
        R10_PRODUCTION_STATE_ROOT / "sources" / "fed_press" / "x.json")


def test_r10_evidence_subtree_excluded() -> None:
    assert is_excluded_production_path(
        R10_PRODUCTION_EVIDENCE_ROOT / "evidence" / "probe_1.json")


def test_shared_ledger_files_excluded() -> None:
    for ledger_file in SHARED_LEDGER_FILES:
        assert is_excluded_production_path(ledger_file), ledger_file


def test_sibling_of_ledger_files_still_covered() -> None:
    assert not is_excluded_production_path(
        Path(r"C:\shutu\state\llm\llm_calls.sqlite3"))
    assert not is_excluded_production_path(
        Path(r"C:\shutu\state\llm\auth_states.json"))


def test_daily_chain_and_other_state_still_covered() -> None:
    for covered in (
        Path(r"C:\shutu\state\daily_r4\daily_state.json"),
        Path(r"C:\shutu\state\shadow\core_satellite_70_30\positions.json"),
        Path(r"C:\shutu\state\cockpit\index.html"),
        Path(r"C:\shutu\state\learning\weights.json"),
        Path(r"C:\shutu\runs\production\acceptance_evidence.json"),
        Path(r"C:\shutu\state\r10ish\unexpected.json"),   # prefix-lookalike
    ):
        assert not is_excluded_production_path(covered), covered


def test_case_and_separator_tolerance() -> None:
    assert is_excluded_production_path(
        Path("c:/shutu/state/r10/runtime/heartbeat.json"))
    assert is_excluded_production_path(
        Path("C:\\SHUTU\\STATE\\R10\\runtime\\heartbeat.json"))
    assert is_excluded_production_path(
        Path("c:/shutu/state/llm/BUDGET.sqlite3"))


def test_constants_are_the_single_source_of_truth() -> None:
    # the helper MUST be keyed on the gate's constants — re-derive the
    # expectation here independently and cross-check
    import trading_lab.data.production_root as pr

    assert pr.R10_PRODUCTION_WRITES == (
        pr.R10_PRODUCTION_STATE_ROOT, pr.R10_PRODUCTION_EVIDENCE_ROOT)
    assert is_excluded_production_path(pr.R10_PRODUCTION_STATE_ROOT)
    assert is_excluded_production_path(pr.R10_PRODUCTION_EVIDENCE_ROOT)
