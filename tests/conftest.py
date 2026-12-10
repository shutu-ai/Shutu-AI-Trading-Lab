"""Root tests package marker: loading this conftest puts ``tests/`` on
sys.path so test modules can import the unique-named helper modules
(``helpers_security`` / ``helpers_no_lookahead`` / ``helpers_m2`` /
``helpers_production_guard``) without cross-directory ``conftest`` name
collisions. Fixtures live in the per-suite helper modules and directory
conftests.

TEST_PRODUCTION_ISOLATION_GATE (2026-12-04 repair): the suite runs on the
same machine as the official operations state (``C:\\shutu``). A
session-wide gate snapshots that tree (size + sha256 per file) before the
first test and re-walks it after the last teardown — ANY difference fails
the session. This is the enforcement backstop; the primary prevention is
the writer-level pytest interlock plus per-test tmp redirects.
"""

from pathlib import Path

import pytest

from helpers_m2 import stack  # noqa: F401  (pytest fixture re-export)
from helpers_production_guard import (
    diff_snapshots,
    is_excluded_production_path,
    production_run_active,
    snapshot_tree,
)

#: the official operations state root (read-only for the whole suite)
PRODUCTION_STATE_ROOT = Path(r"C:\shutu")


@pytest.fixture(scope="session", autouse=True)
def production_state_guard():
    """Fail the session if anything under C:\\shutu changed in-suite."""
    if not PRODUCTION_STATE_ROOT.is_dir():
        yield  # nothing to protect on this machine
        return
    # §7 active-run ban: a nightly run in flight must never overlap a
    # test session (the interlocks prevent test→production writes; this
    # prevents any interference in the other direction too)
    active, reason = production_run_active(PRODUCTION_STATE_ROOT)
    if active:
        pytest.exit(
            "TEST_PRODUCTION_ISOLATION_GATE: a nightly production run "
            f"appears ACTIVE ({reason}) — running the testsuite now is "
            "prohibited (readiness-gate §7). Re-run the tests when the "
            "scheduled run is idle.", returncode=3)
    before = snapshot_tree(PRODUCTION_STATE_ROOT)
    yield
    after = snapshot_tree(PRODUCTION_STATE_ROOT)
    diffs = diff_snapshots(before, after)
    # the R10 production runtime's AUTHORIZED write set (its state/
    # evidence roots + the shared budget ledger files) is excluded from
    # the diff: directive 2026-12-10 §3 keeps it CONTINUOUSLY live, and
    # its legitimate writes are not test contamination. Keyed on the
    # ProductionStateRoot gate's own constants — drift fails the scope
    # tests (tests/test_production_guard_scope.py). Everything else
    # under C:\shutu still fails the session.
    unauthorized = [
        line for line in diffs
        if not is_excluded_production_path(
            PRODUCTION_STATE_ROOT / _diff_relpath(line))
    ]
    if unauthorized:
        pytest.fail(
            "TEST_PRODUCTION_ISOLATION_GATE: this test session CHANGED the "
            f"official operations tree {PRODUCTION_STATE_ROOT} "
            f"({len(unauthorized)} path(s); first 20):\n  "
            + "\n  ".join(unauthorized[:20])
            + "\nA test wrote to production state — redirect it to tmp_path. "
              "(If a REAL nightly run executed concurrently, that activity "
              "shows here truthfully; re-run tests when it is idle.)",
            pytrace=False)


def _diff_relpath(line: str) -> str:
    """The relative path from a ``diff_snapshots`` line — ``ADDED <rel>``
    / ``DELETED <rel>`` / ``CHANGED <rel> (size a->b)``."""
    parts = line.split(" ", 2)
    return parts[1] if len(parts) > 1 else line
