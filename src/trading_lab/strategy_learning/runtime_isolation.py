"""Test/production write isolation interlock (2026-12-04 repair).

Under pytest the library writers REFUSE their production default ledger
paths: the official records live under ``C:\\shutu`` and no test may ever
touch them (TEST_PRODUCTION_ISOLATION_GATE). Production entry points
never run under pytest, so the interlock is invisible to the nightly
flow — but a test that forgets its tmp redirect fails loudly AT THE SINK
instead of silently writing a synthetic entry into the official ledger
(which happened 2026-12-01..04 via
``scripts/run_learning_shadow.py``'s ``--degradation-state`` default).

This is one layer of three: per-test tmp redirects are the primary
prevention; this interlock is the sink-level backstop; the session-wide
content-hash gate in ``tests/conftest.py`` (production_state_guard) is
the suite-level tripwire that fails on ANY difference before/after.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["refuse_production_write_under_pytest"]


def refuse_production_write_under_pytest(
    state_path, *, default_path, error: type[Exception], label: str,
) -> None:
    """Raise ``error`` when ``state_path`` IS the production default and
    pytest is active. A no-op outside pytest (the real nightly entry)."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return
    try:
        same = Path(state_path).resolve() == Path(default_path).resolve()
    except OSError:
        return
    if same:
        raise error(
            f"PRODUCTION_PATH_UNDER_PYTEST: refusing to write the "
            f"{label} {Path(default_path)} from a test run — tests must "
            "redirect state_path to a temporary directory "
            "(TEST_PRODUCTION_ISOLATION_GATE)")
