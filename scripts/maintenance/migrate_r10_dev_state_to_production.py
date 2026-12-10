r"""Migrate the dev R10 runtime state to the production state root
(directive 2026-12-10 §2: state migration + 保留已经累积的真实证据).

Copies the accumulated dev state (worktree ``artifacts\r10_state`` —
real stream/sourced/analysed data, dedup state, auth records) into the
AUTHORIZED production root ``C:\shutu\state\r10``:

- COPY-ONLY: the dev tree keeps every byte (it is historical evidence);
- refuses a NON-EMPTY destination (``DESTINATION_NOT_EMPTY``) — a merge
  is an operator decision, never a silent one;
- refuses under pytest when the destination is production-shaped
  (``refuse_production_write_under_pytest`` — the writer-level
  interlock);
- EXCLUDES ``runtime\STOP`` / ``runtime\STOP_ALL`` stopfiles (a
  migrated STOP would silently stop the new production runtime); the
  manifest records what was excluded;
- writes a sha256 manifest next to the destination and prints a
  summary, so the deployment evidence can prove bit-exactness.

Usage (ops, OUTSIDE pytest):
  python scripts/maintenance/migrate_r10_dev_state_to_production.py \
      --src <worktree>\artifacts\r10_state --dst C:\shutu\state\r10
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from trading_lab.strategy_learning.runtime_isolation import (  # noqa: E402
    refuse_production_write_under_pytest,
)

DEFAULT_SRC = REPO_ROOT / "artifacts" / "r10_state"
DEFAULT_DST = Path(r"C:\shutu\state\r10")

#: stopfiles that must never survive the migration (a migrated STOP
#: would stop the production runtime on its first tick)
_STOPFILE_NAMES = {"STOP", "STOP_ALL"}

_LABEL = "r10_state_migration"


class MigrationRefused(RuntimeError):
    """The migration cannot proceed safely — refuse, change nothing."""


@dataclasses.dataclass(frozen=True)
class FileRecord:
    relative_path: str
    size: int
    sha256: str


@dataclasses.dataclass(frozen=True)
class MigrationPlan:
    source: Path
    destination: Path
    files: tuple[FileRecord, ...]
    excluded_stopfiles: tuple[str, ...]

    @property
    def file_count(self) -> int:
        return len(self.files)


@dataclasses.dataclass(frozen=True)
class MigrationManifest:
    path: Path
    file_count: int
    total_bytes: int


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def plan_migration(source: str | Path,
                   destination: str | Path) -> MigrationPlan:
    """Enumerate the copy set (pure — writes nothing)."""
    src = Path(source)
    files: list[FileRecord] = []
    excluded: list[str] = []
    if not src.is_dir():
        raise MigrationRefused(f"SOURCE_NOT_A_DIRECTORY: {src}")
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src).as_posix()
        parts = Path(rel).parts
        if len(parts) >= 2 and parts[0] == "runtime" \
                and parts[-1] in _STOPFILE_NAMES:
            excluded.append(rel)
            continue
        files.append(FileRecord(relative_path=rel, size=path.stat().st_size,
                                sha256=_sha256(path)))
    return MigrationPlan(source=src, destination=Path(destination),
                         files=tuple(files),
                         excluded_stopfiles=tuple(excluded))


def apply(plan: MigrationPlan) -> MigrationManifest:
    """Copy the planned files into the destination; write the manifest."""
    refuse_production_write_under_pytest(
        plan.destination, default_path=DEFAULT_DST,
        error=MigrationRefused, label=_LABEL)
    dst = plan.destination
    if dst.exists() and any(dst.iterdir()):
        raise MigrationRefused(
            f"DESTINATION_NOT_EMPTY: {dst} already holds data — a merge "
            "is an operator decision, never a silent one; move the "
            "existing content aside or choose an empty destination")
    total = 0
    for record in plan.files:
        target = dst / record.relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (plan.source / record.relative_path).read_bytes()
        if len(payload) != record.size or \
                hashlib.sha256(payload).hexdigest() != record.sha256:
            raise MigrationRefused(
                f"SOURCE_CHANGED_SINCE_PLAN: {record.relative_path} — "
                "re-plan (the runtime may still be writing this tree)")
        target.write_bytes(payload)
        total += len(payload)
    manifest_dir = dst
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "migration_manifest.json"
    doc = {
        "schema": "r10_state_migration_manifest_v1",
        "source": str(plan.source),
        "destination": str(dst),
        "migrated_at_utc": dt.datetime.now(
            dt.timezone.utc).isoformat(timespec="seconds"),
        "file_count": plan.file_count,
        "total_bytes": total,
        "excluded_stopfiles": list(plan.excluded_stopfiles),
        "files": [dataclasses.asdict(record) for record in plan.files],
    }
    manifest_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return MigrationManifest(path=manifest_path, file_count=plan.file_count,
                             total_bytes=total)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    args = parser.parse_args()
    plan = plan_migration(args.src, args.dst)
    print(f"planned: {plan.file_count} files "
          f"({plan.source} -> {plan.destination})")
    if plan.excluded_stopfiles:
        print(f"excluded stopfiles: {', '.join(plan.excluded_stopfiles)}")
    manifest = apply(plan)
    print(f"migrated {manifest.file_count} files "
          f"({manifest.total_bytes} bytes); manifest: {manifest.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
