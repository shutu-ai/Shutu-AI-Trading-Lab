r"""broker_event_seq backfill for pre-fix books (12-11 morning repair).

The 12-10 cross-process fix (871ca7b) persists the broker event-seq in
the book state; books whose state PREDATES the fix but already carry
fills cannot be resumed (the counter is unknowable from the state
alone — guessing re-mints EVT ids the journal refuses). The guard's
own message prescribes the recovery: set the field from the journal's
max EVT-n. This script does exactly that, per book:

- SKIP books without fills (nothing to reconcile);
- read the counter from the book's OWN journal (``exec/journal.sqlite3``,
  ``events.broker_event_id`` = ``EVT-n``) — evidence, not a guess;
- back up the state file next to the runs evidence tree before writing;
- refuse under pytest for production-shaped paths (writer interlock).

RED evidence: the 12-11 06:30 run's shadow_accounts (exit 1) and
learning_blend_shadow (exit 5) — both refused exactly these books.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from trading_lab.strategy_learning.runtime_isolation import (  # noqa: E402
    refuse_production_write_under_pytest,
)

LEGACY_BOOKS = (
    "B1_buy_hold_50_50",
    "core_satellite_70_30",
    "vol_target_10",
    "learning_blend",
)


class BackfillRefused(RuntimeError):
    """The repair cannot proceed safely — refuse, change nothing."""


def journal_max_event_seq(journal_path: Path) -> int:
    """The journal's max broker event number (``EVT-n``), read-only."""
    if not journal_path.is_file():
        raise BackfillRefused(f"JOURNAL_MISSING: {journal_path}")
    con = sqlite3.connect(f"file:{journal_path}?mode=ro", uri=True)
    try:
        row = con.execute(
            "SELECT MAX(CAST(substr(broker_event_id, 5) AS INTEGER)) "
            "FROM events").fetchone()
    finally:
        con.close()
    if row is None or row[0] is None:
        raise BackfillRefused(
            f"JOURNAL_HAS_NO_EVENTS: {journal_path} — the state carries "
            "fills but the journal records none; reconcile by hand")
    return int(row[0])


def _fill_log(state: dict) -> list:
    """The account's fills: nested under ``exec`` in the persisted
    workflow state (the runner's exported account state), with a
    top-level fallback for robustness."""
    nested = (state.get("exec") or {}).get("fill_log")
    if nested:
        return list(nested)
    return list(state.get("fill_log") or [])


def plan(state_path: Path, journal_path: Path) -> dict:
    """Read-only repair plan for one book (no writes)."""
    state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    # the counter lives INSIDE the exec dict — the workflow persists the
    # runner's exported account state there and restore_state reads
    # ``raw["exec"]`` (daily.py:776). A stray TOP-LEVEL key is invisible
    # to the runner and does NOT count as patched (it would only
    # suppress the repair while the book stays wedged).
    if (state.get("exec") or {}).get("broker_event_seq") is not None:
        return {"book": state_path.parent.name, "action": "SKIP_HAS_FIELD"}
    fills = _fill_log(state)
    if not fills:
        return {"book": state_path.parent.name, "action": "SKIP_NO_FILLS"}
    seq = journal_max_event_seq(journal_path)
    return {
        "book": state_path.parent.name,
        "action": "BACKFILL",
        "fills": len(fills),
        "broker_event_seq": seq,
    }


def apply(state_path: Path, journal_path: Path, *,
          backup_dir: Path) -> dict:
    """Back up the state file, then write the journal-derived counter."""
    refuse_production_write_under_pytest(
        state_path, default_path=Path(r"C:\shutu\state\shadow"),
        error=BackfillRefused, label="broker_seq_backfill")
    plan_row = plan(state_path, journal_path)
    if plan_row["action"] != "BACKFILL":
        return plan_row
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{state_path.parent.name}_daily_state.pre_broker_seq.json"
    backup.write_bytes(state_path.read_bytes())
    state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    exec_state = dict(state.get("exec") or {})
    exec_state["broker_event_seq"] = int(plan_row["broker_event_seq"])
    state["exec"] = exec_state
    # a stray TOP-LEVEL key (never read by restore_state) would only
    # confuse future audits — remove it if an earlier attempt left one
    state.pop("broker_event_seq", None)
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False),
                          encoding="utf-8")
    # verify the written file parses and carries the counter where the
    # runner actually reads it
    check = json.loads(state_path.read_text(encoding="utf-8-sig"))
    if (check.get("exec") or {}).get("broker_event_seq") \
            != plan_row["broker_event_seq"]:
        raise BackfillRefused(
            f"VERIFY_FAILED: {state_path} did not retain the counter "
            "inside exec")
    if check.get("broker_event_seq") is not None:
        raise BackfillRefused(
            f"VERIFY_FAILED: {state_path} still carries a stray "
            "top-level key")
    if len(_fill_log(check)) != plan_row["fills"]:
        raise BackfillRefused(
            f"VERIFY_FAILED: {state_path} lost fills in the rewrite")
    return {**plan_row, "backup": str(backup)}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shadow-root", default=r"C:\shutu\state\shadow")
    parser.add_argument("--backup-dir",
                        default=r"C:\shutu\runs\repair_backups",
                        help="backups land OUTSIDE runs/production: the "
                             "pytest §7 active-run ban keys on "
                             "runs/production freshness, and a backup "
                             "written there would block the suite for "
                             "30 minutes")
    parser.add_argument("--commit", action="store_true",
                        help="write the repair (default: plan only)")
    args = parser.parse_args()
    root = Path(args.shadow_root)
    rows = []
    for book in LEGACY_BOOKS:
        state_path = root / book / "daily_state.json"
        journal_path = root / book / "exec" / "journal.sqlite3"
        if not state_path.is_file():
            rows.append({"book": book, "action": "SKIP_NO_STATE"})
            continue
        if args.commit:
            rows.append(apply(state_path, journal_path,
                              backup_dir=Path(args.backup_dir)))
        else:
            rows.append(plan(state_path, journal_path))
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
