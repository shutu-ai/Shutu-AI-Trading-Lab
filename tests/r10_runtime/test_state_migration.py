r"""R10 dev→production state migration (directive 2026-12-10 §2: 保留
已经累积的真实行情、事件、基本面、分析结果、去重状态、预算和历史证据).

The dev runtime accumulated REAL state under the worktree
``artifacts\r10_state``; the production runtime owns
``C:\shutu\state\r10``. The migration is COPY-ONLY (the dev tree keeps
every byte — it is historical evidence), refuses a non-empty
destination (an operator decision, never a silent merge), refuses under
pytest for production-shaped destinations, and leaves a sha256 manifest
so the deployment evidence can prove bit-exactness.

The dangerous details pinned here:

- a ``runtime\STOP`` stopfile in the dev state must NOT survive into
  production (it would silently stop the new runtime) — the manifest
  carries per-file records and the ops step asserts its absence;
- existing destination files are never deleted or overwritten.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.maintenance.migrate_r10_dev_state_to_production import (  # noqa: E402
    MigrationRefused,
    apply,
    plan_migration,
)


def _src_tree(tmp_path: Path) -> Path:
    src = tmp_path / "dev_r10_state"
    for rel, text in (
        ("runtime/heartbeat.json", '{"tick": 1}'),
        ("runtime/assessment_latest.json", '{"assessment_id": "A-1"}'),
        ("auth/stream_auth_a_rt_batch2_record.json",
         '{"authorization_ref": "X"}'),
        ("auth/sources/fed_press.json", '{"source_id": "fed_press"}'),
        ("sources/poll_state.json", '{"fed_press": "OK"}'),
    ):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return src


def test_plan_lists_every_file_without_writing(tmp_path: Path) -> None:
    src = _src_tree(tmp_path)
    dst = tmp_path / "prod_r10_state"
    plan = plan_migration(src, dst)
    assert plan.file_count == 5
    assert not dst.exists()   # a PLAN never writes
    assert all(rec.sha256 for rec in plan.files)


def test_apply_copies_bit_exact_and_writes_manifest(tmp_path: Path) -> None:
    src = _src_tree(tmp_path)
    dst = tmp_path / "prod_r10_state"
    plan = plan_migration(src, dst)
    manifest = apply(plan)
    copied = dst / "runtime" / "assessment_latest.json"
    assert copied.read_text(encoding="utf-8") == '{"assessment_id": "A-1"}'
    assert manifest.path.is_file()
    doc = json.loads(manifest.path.read_text(encoding="utf-8"))
    assert doc["file_count"] == 5
    assert doc["destination"] == str(dst)
    assert {rec["relative_path"] for rec in doc["files"]} == {
        "runtime/heartbeat.json",
        "runtime/assessment_latest.json",
        "auth/stream_auth_a_rt_batch2_record.json",
        "auth/sources/fed_press.json",
        "sources/poll_state.json",
    }
    # the dev source tree is untouched (copy-only)
    assert (src / "runtime" / "heartbeat.json").is_file()


def test_apply_refuses_nonempty_destination(tmp_path: Path) -> None:
    src = _src_tree(tmp_path)
    dst = tmp_path / "prod_r10_state"
    dst.mkdir(parents=True)
    (dst / "preexisting.txt").write_text("operator data", encoding="utf-8")
    with pytest.raises(MigrationRefused, match="DESTINATION_NOT_EMPTY"):
        apply(plan_migration(src, dst))
    assert (dst / "preexisting.txt").read_text(
        encoding="utf-8") == "operator data"


def test_apply_never_deletes_existing_destination_files(tmp_path: Path) -> None:
    src = _src_tree(tmp_path)
    dst = tmp_path / "prod_r10_state"
    dst.mkdir(parents=True)
    keep = dst / "runtime"
    keep.mkdir(parents=True)
    (keep / "keep_me.json").write_text("{}", encoding="utf-8")
    # destination non-empty → refused — the no-delete contract holds by
    # refusal; the empty-destination copy path never deletes (copy-only)
    with pytest.raises(MigrationRefused):
        apply(plan_migration(src, dst))
    assert (keep / "keep_me.json").is_file()


def test_empty_destination_is_accepted(tmp_path: Path) -> None:
    src = _src_tree(tmp_path)
    dst = tmp_path / "prod_r10_state"
    dst.mkdir(parents=True)   # exists but empty — fine
    manifest = apply(plan_migration(src, dst))
    assert manifest.path.is_file()


def test_manifest_stops_survival_note(tmp_path: Path) -> None:
    """A dev-tree STOP stopfile must NOT migrate — the manifest records
    its exclusion so the ops step can assert it."""
    src = _src_tree(tmp_path)
    (src / "runtime" / "STOP").write_text("", encoding="utf-8")
    plan = plan_migration(src, tmp_path / "prod")
    names = {rec.relative_path for rec in plan.files}
    assert "runtime/STOP" not in names
    assert list(plan.excluded_stopfiles) == ["runtime/STOP"]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
