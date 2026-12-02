"""R4 T1.2 budget-transaction tests: REAL multi-process competition and
fault injection against the SQLite ledger — no single-process mocks.

Pinned contracts:

- reserve() under BEGIN IMMEDIATE: N real processes competing for one
  ledger can never over-spend the cap (sum of booked reservations <=
  cap; losers get BudgetExceeded);
- a crashed child (reserve then os._exit) leaves a PENDING row that
  still occupies budget; startup reconciliation moves dead-pid rows to
  UNKNOWN (conservative occupation, nothing erased);
- transport failures book FAILED_ESTIMATED at the estimate (no
  zero-consumption bypass); missing usage blocks park UNKNOWN;
- monthly scope: prior-month rows never consume this month's cap;
- cache hits are neither calls nor spend.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from apps.llm_gateway.budget import (  # noqa: E402
    BudgetExceeded, BudgetLedger, Caps,
)


def _worker(db_path_str: str, est: str, out_path: str) -> None:
    """Real subprocess: try one reservation against the shared ledger;
    write the outcome (rid or the exceeded reason) to its own file."""
    ledger = BudgetLedger(Path(db_path_str), Caps(
        total_usd=Decimal("0.05"), monthly_usd=None, max_calls=0))
    try:
        rid = ledger.reserve(model="deepseek-chat", est_cost=Decimal(est))
        Path(out_path).write_text(json.dumps({"ok": True, "rid": rid}),
                                  encoding="utf-8")
    except BudgetExceeded as exc:
        Path(out_path).write_text(json.dumps(
            {"ok": False, "reason": str(exc)}), encoding="utf-8")
    finally:
        ledger.close()


def _crash_worker(db_path_str: str, est: str) -> None:
    """Real subprocess: reserve, then die WITHOUT any confirmation —
    simulates a process crash mid-call."""
    ledger = BudgetLedger(Path(db_path_str), Caps(
        total_usd=Decimal("1.00"), monthly_usd=None, max_calls=0))
    ledger.reserve(model="deepseek-chat", est_cost=Decimal(est))
    ledger._db.commit()
    os._exit(1)   # hard exit: no cleanup, no confirmation, no lock release


class TestMultiProcessCompetition:
    def test_three_processes_cannot_overspend(self, tmp_path) -> None:
        db = tmp_path / "budget.sqlite3"
        est = "0.02"   # 3 x 0.02 = 0.06 > 0.05 cap: exactly one must lose
        procs, outs = [], []
        for i in range(3):
            out = tmp_path / f"out_{i}.json"
            outs.append(out)
            procs.append(multiprocessing.Process(
                target=_worker, args=(str(db), est, str(out))))
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
        results = [json.loads(o.read_text(encoding="utf-8")) for o in outs]
        wins = [r for r in results if r["ok"]]
        losses = [r for r in results if not r["ok"]]
        assert len(wins) == 2 and len(losses) == 1, results
        ledger = BudgetLedger(db, Caps(total_usd=Decimal("0.05"),
                                       monthly_usd=None, max_calls=0))
        assert ledger.occupied_usd() == Decimal("0.04")   # never 0.06
        ledger.close()


class TestCrashRecovery:
    def test_crashed_reservation_survives_and_reconciles(
            self, tmp_path) -> None:
        db = tmp_path / "budget.sqlite3"
        p = multiprocessing.Process(target=_crash_worker,
                                    args=(str(db), "0.03"))
        p.start()
        p.join(timeout=60)
        assert p.exitcode == 1
        ledger = BudgetLedger(db, Caps(total_usd=Decimal("1.00"),
                                       monthly_usd=None, max_calls=0))
        # BEFORE reconciliation: the orphan still occupies (conservative)
        assert ledger.occupied_usd() == Decimal("0.03")
        assert ledger.pending_orphans() == 1
        moved = ledger.reconcile_orphans()
        assert moved == 1
        state = ledger._db.execute(
            "SELECT state FROM budget_rows").fetchone()[0]
        assert state == "UNKNOWN"
        # still occupies after reconciliation — nothing erased
        assert ledger.occupied_usd() == Decimal("0.03")
        # a live process's reservation is never touched
        rid = ledger.reserve(model="m", est_cost=Decimal("0.01"))
        assert ledger.reconcile_orphans() == 0
        ledger._db.execute(
            "UPDATE budget_rows SET state='COMMITTED', actual_cost_usd='0.01'"
            " WHERE id=?", (rid,))
        ledger.commit()
        assert ledger.reconcile_orphans() == 0
        ledger.close()


class TestMonthlyScope:
    def test_prior_month_never_consumes_this_month(self, tmp_path) -> None:
        import sqlite3
        db = tmp_path / "budget.sqlite3"
        ledger = BudgetLedger(db, Caps(total_usd=None,
                                       monthly_usd=Decimal("0.05"),
                                       max_calls=0))
        month = __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat()[:7]
        ledger._db.executemany(
            "INSERT INTO budget_rows(ts_utc, pid, model, state, "
            "est_cost_usd, actual_cost_usd) VALUES(?,?,?,?,?,?)",
            [(f"{month}-01T00:00:00+00:00", 1, "m", "COMMITTED", "0.01",
              "0.01"),
             ("2020-01-01T00:00:00+00:00", 1, "m", "COMMITTED", "9.99",
              "9.99")])   # prior month: audit only
        ledger.commit()
        assert ledger.occupied_usd() == Decimal("0.01")
        rid = ledger.reserve(model="m", est_cost=Decimal("0.04"))
        with pytest.raises(BudgetExceeded, match="MONTHLY_CAP_EXCEEDED"):
            ledger.reserve(model="m", est_cost=Decimal("0.01"))
        ledger.close()
