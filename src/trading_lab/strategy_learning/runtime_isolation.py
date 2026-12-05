"""Test/production write isolation interlock (2026-12-04 repair,
hardened 2026-12-05 after the cleanup-execution incident).

Under pytest the library writers REFUSE the official operations state
(``C:\\shutu``): no test may ever touch it
(TEST_PRODUCTION_ISOLATION_GATE). Production entry points never run
under pytest, so the interlock is invisible to the nightly flow — but
a test that forgets its tmp redirect fails loudly AT THE SINK instead
of silently writing a synthetic entry into the official ledger (which
happened 2026-12-01..04 via ``scripts/run_learning_shadow.py``'s
``--degradation-state`` default).

v2 hardening (readiness-gate §7; incident
INCIDENT_20261204_cleanup_execution.md):

1. FAIL CLOSED on resolution errors — v1 returned silently when
   ``Path.resolve`` raised, letting an unresolvable path write anyway.
2. Refuse ANY resolved target under a known production ROOT, not only
   exact-equal defaults — v1 was bypassable with a sibling path
   (``C:\\shutu\\state\\learning\\variant.json``).
3. The pytest env marker propagates to child processes, so a spawned
   writer is refused too — pinned by a real subprocess test.

Three layers total: per-test tmp redirects are the primary prevention;
this interlock is the sink-level backstop; the session-wide
content-hash gate in ``tests/conftest.py`` (production_state_guard,
plus its active-run test ban) is the suite-level tripwire.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["PRODUCTION_STATE_ROOTS", "refuse_production_write_under_pytest"]

#: the official operations roots (same machine as the testsuite). Any
#: resolved write target under one of these refuses under pytest.
PRODUCTION_STATE_ROOTS = (Path(r"C:\shutu"),)


def _under_production_root(resolved: Path) -> bool:
    for root in PRODUCTION_STATE_ROOTS:
        try:
            resolved.relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def refuse_production_write_under_pytest(
    state_path, *, default_path, error: type[Exception], label: str,
) -> None:
    """Raise ``error`` when pytest is active AND ``state_path`` is the
    production default or ANY path under a production root. A no-op
    outside pytest (the real nightly entry). Resolution failures raise
    too — fail closed, never pass on a technicality."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return
    try:
        resolved = Path(state_path).resolve()
        default = Path(default_path).resolve()
        same = resolved == default
        under_root = _under_production_root(resolved)
    except Exception as exc:   # resolution must never open the gate
        raise error(
            f"PRODUCTION_PATH_RESOLUTION_FAILED: refusing to write the "
            f"{label}: the write target could not be resolved safely "
            f"({exc}) — tests must redirect state_path to a temporary "
            "directory (TEST_PRODUCTION_ISOLATION_GATE)") from exc
    if same or under_root:
        raise error(
            f"PRODUCTION_PATH_UNDER_PYTEST: refusing to write the "
            f"{label} {Path(default_path)} from a test run — tests must "
            "redirect state_path to a temporary directory "
            "(TEST_PRODUCTION_ISOLATION_GATE)")
