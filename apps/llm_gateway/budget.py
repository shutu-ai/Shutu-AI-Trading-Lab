"""Persistent LLM budget transactions (R4 T1.2).

One SQLite database IS the budget ledger: every real or attempted call
is an insert-first transaction, so a crashed process can never erase
consumption and a concurrent process always re-reads the latest state
under SQLite's own write lock (BEGIN IMMEDIATE) — no O_EXCL lock file
with stale-lock bypass risk.

Row states (insert-only + status update, never delete):

  PENDING          reservation written BEFORE the API call; occupies the
                   conservative estimate — a crash leaves it here
  COMMITTED        API answered with a usage block: actual cost recorded
                   (actual is charged in full even above the estimate)
  FAILED_ESTIMATED transport/API raised after the request went out: the
                   estimate is booked — unknown vendor-side consumption
                   never bypasses the budget
  UNKNOWN          no usage block / malformed response / crashed-process
                   orphan (pid no longer alive at reconciliation): keeps
                   occupying the estimate until operator reconciliation

Enforced caps (simultaneously): total budget, per-calendar-month cap
(optional), call-count cap. Reconciliation never deletes rows; an
operator resolving an UNKNOWN may annotate it (RECONCILED status keeps
the row and the conservative charge unless the operator explicitly
writes a refund row — a human act, never automatic).
"""

from __future__ import annotations

import datetime as dt
import ctypes
import os
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Mapping

__all__ = ["BudgetTransaction", "BudgetExceeded", "BudgetLedger"]


def _pid_alive(pid: int) -> bool:
    """Windows-safe liveness probe. os.kill(pid, 0) is NOT a probe on
    Windows — non-CTRL signals invoke TerminateProcess, so a naive check
    would KILL the process whose reservation it is inspecting. Use
    OpenProcess + GetExitCodeProcess there; POSIX keeps kill(pid, 0)."""
    if pid == os.getpid():
        return True
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # access-denied (5) means it exists; anything else: treat as gone
        return k32.GetLastError() == 5
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True   # cannot tell: assume alive (conservative)
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS budget_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    pid INTEGER NOT NULL,
    model TEXT NOT NULL,
    state TEXT NOT NULL,            -- PENDING/COMMITTED/FAILED_ESTIMATED/UNKNOWN
    est_cost_usd TEXT NOT NULL,
    actual_cost_usd TEXT,           -- set on COMMITTED
    input_tokens INTEGER,
    output_tokens INTEGER,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_budget_rows_state ON budget_rows(state);
"""


class BudgetExceeded(RuntimeError):
    """A call was refused: the persisted reservation would exceed a cap."""

    def __init__(self, message: str, *, spent: Decimal, cap: Decimal) -> None:
        super().__init__(message)
        self.spent = spent
        self.cap = cap


@dataclass(frozen=True)
class Caps:
    total_usd: Decimal | None
    monthly_usd: Decimal | None
    max_calls: int


class BudgetLedger:
    """SQLite-backed append-only budget ledger with atomic reservations."""

    def __init__(self, db_path: Path, caps: Caps) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._caps = caps
        self._db = sqlite3.connect(str(self._path), timeout=30)
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def commit(self) -> None:
        """Commit pending writes (test/adjustment path; the transaction
        methods commit internally)."""
        self._db.commit()

    # -- state reads (any process, any time) -------------------------------

    def _month_prefix(self) -> str:
        return dt.datetime.now(dt.timezone.utc).isoformat()[:7]

    def occupied_usd(self) -> Decimal:
        """Every row's effective cost in the scoped window: actual for
        COMMITTED, estimate for everything else (conservative)."""
        month = self._month_prefix()
        rows = self._db.execute(
            "SELECT state, est_cost_usd, actual_cost_usd, ts_utc "
            "FROM budget_rows").fetchall()
        total = Decimal("0")
        for state, est, actual, ts in rows:
            if self._caps.monthly_usd is not None and not ts.startswith(month):
                continue
            total += Decimal(str(actual)) if state == "COMMITTED" and actual \
                else Decimal(str(est))
        return total

    def calls_in_scope(self) -> int:
        month = self._month_prefix()
        rows = self._db.execute(
            "SELECT ts_utc FROM budget_rows").fetchall()
        if self._caps.monthly_usd is not None:
            return sum(1 for (ts,) in rows if ts.startswith(month))
        return len(rows)

    def pending_orphans(self) -> int:
        """PENDING rows whose owning process is no longer alive —
        conservatively kept as UNKNOWN occupants after reconciliation."""
        month = self._month_prefix()
        rows = self._db.execute(
            "SELECT id, pid, ts_utc FROM budget_rows WHERE state='PENDING'"
        ).fetchall()
        orphans = 0
        for rid, pid, ts in rows:
            if self._caps.monthly_usd is not None and not ts.startswith(month):
                continue
            if not _pid_alive(pid):
                orphans += 1
        return orphans

    def reconcile_orphans(self) -> int:
        """Startup reconciliation: PENDING rows from dead processes move
        to UNKNOWN (conservative occupation; a human resolves them).
        Rows from LIVE processes are left alone — they are real
        in-flight reservations."""
        month = self._month_prefix()
        rows = self._db.execute(
            "SELECT id, pid, ts_utc FROM budget_rows WHERE state='PENDING'"
        ).fetchall()
        moved = 0
        for rid, pid, ts in rows:
            if self._caps.monthly_usd is not None and not ts.startswith(month):
                continue
            if _pid_alive(pid):
                continue   # owner alive: real in-flight reservation
            self._db.execute(
                "UPDATE budget_rows SET state='UNKNOWN', note="
                "'orphaned: owning process no longer alive' WHERE id=?",
                (rid,))
            moved += 1
        self._db.commit()
        return moved

    # -- the transaction (BEGIN IMMEDIATE = cross-process atomic) ----------

    def reserve(self, *, model: str, est_cost: Decimal) -> int:
        """Atomically re-read the ledger and write the persistent
        reservation; raises BudgetExceeded when any cap would break."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            month = self._month_prefix()
            rows = self._db.execute(
                "SELECT state, est_cost_usd, actual_cost_usd, ts_utc "
                "FROM budget_rows").fetchall()
            occupied = Decimal("0")
            calls = 0
            for state, est, actual, ts in rows:
                if self._caps.monthly_usd is not None \
                        and not ts.startswith(month):
                    continue
                calls += 1
                occupied += Decimal(str(actual)) \
                    if state == "COMMITTED" and actual else Decimal(str(est))
            if self._caps.max_calls and calls >= self._caps.max_calls:
                raise BudgetExceeded(
                    f"CALL_CAP_REACHED:{calls} calls already recorded",
                    spent=occupied, cap=Decimal(self._caps.max_calls))
            new_total = occupied + est_cost
            if self._caps.monthly_usd is not None \
                    and new_total > self._caps.monthly_usd:
                raise BudgetExceeded(
                    f"MONTHLY_CAP_EXCEEDED:{occupied} + {est_cost} > "
                    f"{self._caps.monthly_usd}",
                    spent=occupied, cap=self._caps.monthly_usd)
            if self._caps.total_usd is not None \
                    and new_total > self._caps.total_usd:
                raise BudgetExceeded(
                    f"TOTAL_CAP_EXCEEDED:{occupied} + {est_cost} > "
                    f"{self._caps.total_usd}",
                    spent=occupied, cap=self._caps.total_usd)
            cur = self._db.execute(
                "INSERT INTO budget_rows(ts_utc, pid, model, state, "
                "est_cost_usd) VALUES(?,?,?,?,?)",
                (dt.datetime.now(dt.timezone.utc).isoformat(),
                 os.getpid(), model, "PENDING", str(est_cost)))
            rid = int(cur.lastrowid)
            self._db.commit()
            return rid
        except BaseException:
            self._db.rollback()
            raise

    def _set_state(self, rid: int, state: str, *, actual: Decimal | None,
                   tokens: tuple[int, int] | None, note: str) -> None:
        self._db.execute(
            "UPDATE budget_rows SET state=?, actual_cost_usd=?, "
            "input_tokens=?, output_tokens=?, note=? WHERE id=?",
            (state,
             None if actual is None else str(actual),
             None if tokens is None else tokens[0],
             None if tokens is None else tokens[1],
             note, rid))
        self._db.commit()

    def commit_actual(self, rid: int, *, actual_cost: Decimal,
                      tokens: tuple[int, int],
                      note: str = "usage block confirmed") -> None:
        self._set_state(rid, "COMMITTED", actual=actual_cost,
                        tokens=tokens, note=note)

    def mark_failed_estimated(self, rid: int, *,
                              note: str) -> None:
        self._set_state(rid, "FAILED_ESTIMATED", actual=None, tokens=None,
                        note=note)

    def mark_unknown(self, rid: int, *, note: str) -> None:
        self._set_state(rid, "UNKNOWN", actual=None, tokens=None, note=note)


class BudgetTransaction:
    """The T1.2 flow around one API call:

    reserve (atomic re-read + persistent PENDING) -> call -> confirm
    actual / mark failed-estimated / mark unknown. The caller owns cache
    checks and authorization; this class owns the money state."""

    def __init__(self, ledger: BudgetLedger) -> None:
        self._ledger = ledger
        self.reservation_id: int | None = None

    def reserve(self, *, model: str, est_cost: Decimal) -> int:
        self.reservation_id = self._ledger.reserve(
            model=model, est_cost=est_cost)
        return self.reservation_id

    def confirm(self, *, actual_cost: Decimal,
                tokens: tuple[int, int]) -> None:
        assert self.reservation_id is not None
        self._ledger.commit_actual(self.reservation_id,
                                   actual_cost=actual_cost, tokens=tokens)

    def fail_estimated(self, note: str) -> None:
        assert self.reservation_id is not None
        self._ledger.mark_failed_estimated(self.reservation_id, note=note)

    def unknown(self, note: str) -> None:
        assert self.reservation_id is not None
        self._ledger.mark_unknown(self.reservation_id, note=note)
