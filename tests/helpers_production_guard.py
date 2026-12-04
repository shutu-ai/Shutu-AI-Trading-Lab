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
from pathlib import Path

__all__ = ["snapshot_tree", "diff_snapshots"]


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
