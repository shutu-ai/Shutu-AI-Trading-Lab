"""Persistent per-trading-day GET-request ledger (R5 §2) — the AUTH-A
continuous-authorization counter, hardened:

- RESERVED BEFORE the run (wire-intent semantics, like the H1 budget):
  a failed or crashed run still counts — no zero-usage bypass;
- BEGIN IMMEDIATE serializes concurrent invocations: two processes can
  never both pass the per-trading-day check;
- counting boundary: the invocation's END date (the trading day the
  request window targets), per the authorization record's terms;
- rows are never deleted: RESERVED -> COMPLETED(actual) or stays at the
  reservation (conservative). The operator may annotate rows; nothing
  is auto-erased.

Same SQLite pattern as the LLM budget ledger — deliberately not a
second budget platform: one small table, insert + status update.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import Decimal
from pathlib import Path

__all__ = ["DailyRequestLedger"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    pid INTEGER NOT NULL,
    ref TEXT NOT NULL,
    trading_day TEXT NOT NULL,
    state TEXT NOT NULL,          -- RESERVED / COMPLETED
    requested_count INTEGER NOT NULL,
    actual_spent INTEGER
);
CREATE INDEX IF NOT EXISTS idx_dr_ref_day ON daily_requests(ref, trading_day);
"""


class DailyRequestLedger:
    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self._path), timeout=30)
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def used(self, ref: str, trading_day: str) -> int:
        """Per-day usage: COMPLETED rows count their ACTUAL spend;
        unfinished rows (RESERVED = in-flight, aborted or crashed) count
        their full reservation — the conservative accounting that leaves
        no post-send undercount."""
        rows = self._db.execute(
            "SELECT state, requested_count, actual_spent FROM daily_requests "
            "WHERE ref=? AND trading_day=?", (ref, trading_day)).fetchall()
        total = 0
        for state, requested_count, actual in rows:
            total += int(actual) if state == "COMPLETED" and actual is not None \
                else int(requested_count)
        return total

    def reserve(self, *, ref: str, trading_day: str, count: int,
                day_cap: int) -> int:
        """Atomic cross-process check-and-reserve: re-reads usage under
        BEGIN IMMEDIATE and writes the reservation; raises ValueError
        when used + count would exceed the per-trading-day cap."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            used = self.used(ref, trading_day)
            if used + count > day_cap:
                raise ValueError(
                    f"PER_TRADING_DAY_BUDGET_EXCEEDED:{ref} already "
                    f"occupies {used} GET(s) on {trading_day}; "
                    f"{count} more would exceed the day cap {day_cap}")
            cur = self._db.execute(
                "INSERT INTO daily_requests(ts_utc, pid, ref, trading_day, "
                "state, requested_count) VALUES(?,?,?,?,?,?)",
                (dt.datetime.now(dt.timezone.utc).isoformat(),
                 __import__("os").getpid(), ref, trading_day,
                 "RESERVED", count))
            rid = int(cur.lastrowid)
            self._db.commit()
            return rid
        except BaseException:
            self._db.rollback()
            raise

    def complete(self, rid: int, *, actual_spent: int) -> None:
        self._db.execute(
            "UPDATE daily_requests SET state='COMPLETED', actual_spent=? "
            "WHERE id=?", (actual_spent, rid))
        self._db.commit()
