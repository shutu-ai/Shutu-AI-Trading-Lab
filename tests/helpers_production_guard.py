"""Production-state isolation helpers (TEST_PRODUCTION_ISOLATION_GATE).

The testsuite runs on the SAME machine as the official operations state
(``C:\\shutu``). No test may ever change that tree. These helpers build
a content snapshot (relative path -> size + sha256) of a directory tree
and diff two snapshots — the session-wide gate in ``tests/conftest.py``
walks the production root before and after the whole session and fails
loudly on any difference.

Hashes cover CONTENT only (size + sha256): filesystem mtimes are not
compared, so read-only access during tests can never produce a false
positive. Concurrency caveat (disclosed on failure): a REAL nightly run
writing the tree while pytest executes shows up as a diff — that is the
gate reporting the truth about the tree, not a false alarm.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from trading_lab.data.production_root import (
    R10_PRODUCTION_WRITES,
    SHARED_LEDGER_FILES,
)

__all__ = [
    "snapshot_tree",
    "diff_snapshots",
    "production_run_active",
    "is_excluded_production_path",
]

#: freshness windows for the §7 active-run test ban
_RUN_OUTPUT_FRESH_SECONDS = 30 * 60     # runs/production activity < 30 min
_DAILY_STATE_FRESH_SECONDS = 10 * 60    # daily_state.json touched < 10 min


def _norm_production_path(path: Path) -> str:
    """Platform-independent normalization for containment checks: the
    constants are Windows literals, and PurePath case/separator
    semantics differ per OS (the ubuntu CI caught a case-sensitive
    compare) — compare on lowercased forward-slash strings instead."""
    return str(path).lower().replace("\\", "/").rstrip("/")


def is_excluded_production_path(path: Path) -> bool:
    """True when ``path`` is inside the R10 production runtime's
    AUTHORIZED write set (its state/evidence roots — subtree level) or
    IS one of the shared DeepSeek budget ledger files (file level).

    Directive 2026-12-10 §3 keeps the runtime CONTINUOUSLY live, so its
    legitimate writes (heartbeat, poll state, assessment, budget
    appends) land in the tree while tests run; the session guard
    excludes exactly this set — keyed on the SAME constants the
    ``ProductionStateRoot`` gate enforces, so the gate's grant and the
    guard's blind spot can never drift. Everything else under
    ``C:\\shutu`` still diffs (the daily chain, shadow books, cockpit,
    and any unexpected directory).
    """
    target = _norm_production_path(path)
    for root in R10_PRODUCTION_WRITES:
        root_norm = _norm_production_path(root)
        if target == root_norm or target.startswith(root_norm + "/"):
            return True
    for ledger_file in SHARED_LEDGER_FILES:
        if target == _norm_production_path(ledger_file):
            return True
    return False


def production_run_active(root: Path, *,
                          now: float | None = None) -> tuple[bool, str]:
    """``(active, reason)``: is a nightly production run plausibly IN
    FLIGHT right now? Read-only checks:

    - ``<root>/runs/production/active_run.lock`` (M7, release-freeze
      round): the wrapper creates it before any operational stage and
      heartbeat-touches it through the publication wait and at every
      stage boundary; file mtime newer than 30 minutes means the run is
      IN FLIGHT (or ended seconds ago). This is the ONLY signal that
      stays live through the wait phase, which writes nothing else;
    - any other file under ``<root>/runs/production`` modified within
      the last 30 minutes (a run's stage logs/evidence land there);
    - ``<root>/state/daily_r4/daily_state.json`` modified within the
      last 10 minutes (the decision cycle's persistence).

    The conftest session gate refuses to even START a pytest session
    while this reports active (directive §7: 正式运营期间禁止并发运行
    可能影响运营状态的测试). Read-only — never touches production.
    """
    now = time.time() if now is None else now
    root = Path(root)

    lock_file = root / "runs" / "production" / "active_run.lock"
    if lock_file.is_file():
        try:
            lock_age = now - lock_file.stat().st_mtime
        except OSError:
            lock_age = None
        if lock_age is not None and lock_age < _RUN_OUTPUT_FRESH_SECONDS:
            return True, (f"active run lock heartbeat {int(lock_age)}s old "
                          "— a nightly production run is IN FLIGHT")

    newest_output: tuple[float, str] | None = None
    prod_runs = root / "runs" / "production"
    if prod_runs.is_dir():
        for path in prod_runs.rglob("*"):
            if not path.is_file():
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if newest_output is None or mtime > newest_output[0]:
                newest_output = (mtime, path.relative_to(prod_runs).as_posix())
    if newest_output is not None and \
            now - newest_output[0] < _RUN_OUTPUT_FRESH_SECONDS:
        return True, (f"fresh nightly-run output under runs/production "
                      f"({newest_output[1]}, "
                      f"{int(now - newest_output[0])}s old)")

    state_file = root / "state" / "daily_r4" / "daily_state.json"
    if state_file.is_file():
        try:
            age = now - state_file.stat().st_mtime
        except OSError:
            return False, ""
        if age < _DAILY_STATE_FRESH_SECONDS:
            return True, (f"daily_state.json freshly written "
                          f"({int(age)}s old)")
    return False, ""


def _file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    """Every file under ``root`` -> ``{relpath: (size, sha256)}``.

    Missing root -> empty snapshot (nothing to protect). Unreadable
    entries are recorded as ``(size=-1, sha256="")`` so a permission
    change between the two walks is itself visible in the diff instead
    of silently passing.
    """
    root = Path(root)
    out: dict[str, tuple[int, str]] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        try:
            out[rel] = (path.stat().st_size, _file_digest(path))
        except OSError:
            out[rel] = (-1, "")
    return out


def diff_snapshots(before: dict[str, tuple[int, str]],
                   after: dict[str, tuple[int, str]]) -> list[str]:
    """Human-readable list of differences between two tree snapshots."""
    lines: list[str] = []
    for rel in sorted(set(before) | set(after)):
        b, a = before.get(rel), after.get(rel)
        if b is None:
            lines.append(f"ADDED {rel}")
        elif a is None:
            lines.append(f"DELETED {rel}")
        elif b != a:
            lines.append(f"CHANGED {rel} (size {b[0]}->{a[0]})")
    return lines
