r"""broker_event_seq backfill tests (12-11 morning repair).

The 12-11 06:30 run's shadow stages (exit 1 / exit 5) refused the four
PRE-FIX books exactly as the 871ca7b guard requires — the state files
carry fills but no persisted counter. The recovery is the guard's own
prescription: take the counter from the book's OWN journal. Pinned:

- the plan reads the counter from ``exec/journal.sqlite3`` events;
- books without fills skip (nothing to reconcile);
- books already carrying the field skip (idempotent);
- apply backs up, writes, and re-verifies the written file;
- a journal with no events refuses (evidence-based or nothing).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.maintenance.backfill_broker_event_seq import (  # noqa: E402
    BackfillRefused,
    apply,
    journal_max_event_seq,
    plan,
)


def _book(tmp_path: Path, name: str, *, fills: int,
          events: int | None, has_field: bool = False) -> Path:
    book = tmp_path / name
    (book / "exec").mkdir(parents=True)
    state = {
        "account_id": name,
        "exec": {"fill_log": [{"broker_event_id": f"EVT-{i + 1}"}
                              for i in range(fills)],
                 "cash": "40000"},
        "fill_log": [],
        "processed_sessions": ["2026-12-08"],
    }
    if has_field:
        state["broker_event_seq"] = 99
    (book / "daily_state.json").write_text(
        json.dumps(state), encoding="utf-8")
    if events is not None:
        con = sqlite3.connect(book / "exec" / "journal.sqlite3")
        con.execute("CREATE TABLE events (broker_event_id TEXT)")
        con.executemany("INSERT INTO events VALUES (?)",
                        [(f"EVT-{i + 1}",) for i in range(events)])
        con.commit()
        con.close()
    return book


def test_plan_reads_counter_from_the_journal(tmp_path: Path) -> None:
    book = _book(tmp_path, "core", fills=4, events=4)
    row = plan(book / "daily_state.json",
               book / "exec" / "journal.sqlite3")
    assert row == {"book": "core", "action": "BACKFILL", "fills": 4,
                   "broker_event_seq": 4}


def test_no_fills_book_skips(tmp_path: Path) -> None:
    book = _book(tmp_path, "fresh", fills=0, events=None)
    row = plan(book / "daily_state.json",
               book / "exec" / "journal.sqlite3")
    assert row["action"] == "SKIP_NO_FILLS"


def test_already_patched_book_skips(tmp_path: Path) -> None:
    book = _book(tmp_path, "done", fills=2, events=2)
    state = json.loads((book / "daily_state.json").read_text(
        encoding="utf-8"))
    state["exec"]["broker_event_seq"] = 2
    (book / "daily_state.json").write_text(json.dumps(state),
                                           encoding="utf-8")
    row = plan(book / "daily_state.json",
               book / "exec" / "journal.sqlite3")
    assert row["action"] == "SKIP_HAS_FIELD"


def test_stray_top_level_key_does_not_count_as_patched(
        tmp_path: Path) -> None:
    """A top-level broker_event_seq is invisible to restore_state
    (which reads raw['exec']) — it must NOT suppress the repair."""
    book = _book(tmp_path, "strayonly", fills=2, events=2, has_field=True)
    row = plan(book / "daily_state.json",
               book / "exec" / "journal.sqlite3")
    assert row["action"] == "BACKFILL", \
        "the stray top-level key is dead weight — the repair must run"


def test_exec_nested_field_counts_as_patched(tmp_path: Path) -> None:
    book = _book(tmp_path, "nested", fills=2, events=2)
    state = json.loads((book / "daily_state.json").read_text(
        encoding="utf-8"))
    state["exec"]["broker_event_seq"] = 2
    (book / "daily_state.json").write_text(json.dumps(state),
                                           encoding="utf-8")
    row = plan(book / "daily_state.json",
               book / "exec" / "journal.sqlite3")
    assert row["action"] == "SKIP_HAS_FIELD"


def test_apply_backs_up_writes_and_verifies(tmp_path: Path) -> None:
    book = _book(tmp_path, "core", fills=4, events=4)
    # an earlier bad attempt left a stray TOP-LEVEL key — apply must
    # land the counter INSIDE exec and clean the stray
    state = json.loads((book / "daily_state.json").read_text(
        encoding="utf-8"))
    state["broker_event_seq"] = 4
    (book / "daily_state.json").write_text(json.dumps(state),
                                           encoding="utf-8")
    backup_dir = tmp_path / "backups"
    row = apply(book / "daily_state.json",
                book / "exec" / "journal.sqlite3",
                backup_dir=backup_dir)
    assert row["broker_event_seq"] == 4
    written = json.loads((book / "daily_state.json").read_text(
        encoding="utf-8-sig"))
    assert written["exec"]["broker_event_seq"] == 4
    assert "broker_event_seq" not in written, \
        "the counter is read from raw['exec'] only — no stray top-level key"
    assert written["exec"]["fill_log"][0]["broker_event_id"] == "EVT-1"
    backup = Path(row["backup"])
    assert backup.is_file()
    pre = json.loads(backup.read_text(encoding="utf-8"))
    assert pre.get("broker_event_seq") == 4, \
        "the backup preserves the pre-repair bytes (stray key included)"
    assert pre["exec"].get("broker_event_seq") is None, \
        "the pre-repair state had NO counter where the runner reads it"


def test_journal_without_events_refuses(tmp_path: Path) -> None:
    book = _book(tmp_path, "broken", fills=1, events=0)
    with pytest.raises(BackfillRefused, match="JOURNAL_HAS_NO_EVENTS"):
        plan(book / "daily_state.json",
             book / "exec" / "journal.sqlite3")


def test_missing_journal_refuses(tmp_path: Path) -> None:
    book = _book(tmp_path, "orphan", fills=1, events=None)
    with pytest.raises(BackfillRefused, match="JOURNAL_MISSING"):
        plan(book / "daily_state.json",
             book / "exec" / "journal.sqlite3")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
