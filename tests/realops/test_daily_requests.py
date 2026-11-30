"""R5 §2 regression: AUTH-A per-trading-day GET counter under REAL
multiprocess competition, crash injection, and failed-run accounting.

- RESERVED-before-run: an aborted or crashed invocation still occupies
  its request count (failed requests count; no post-send undercount);
- concurrent invocations serialize on the SQLite write lock — the sum
  of accepted reservations can never exceed the per-trading-day cap;
- completion records the ACTUAL spent (may be below the reservation);
- different trading days are independent counters.
"""

from __future__ import annotations

import json
import multiprocessing
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from apps.market_gateway.daily_requests import DailyRequestLedger  # noqa: E402


def _reserve_worker(db: str, ref: str, day: str, count: int, cap: int,
                    out: str) -> None:
    ledger = DailyRequestLedger(Path(db))
    try:
        rid = ledger.reserve(ref=ref, trading_day=day, count=count,
                             day_cap=cap)
        Path(out).write_text(json.dumps({"ok": True, "rid": rid}),
                             encoding="utf-8")
    except ValueError as exc:
        Path(out).write_text(json.dumps(
            {"ok": False, "reason": str(exc)}), encoding="utf-8")
    finally:
        ledger.close()


def _crash_worker(db: str, ref: str, day: str, count: int, cap: int) -> None:
    import os as _os
    ledger = DailyRequestLedger(Path(db))
    ledger.reserve(ref=ref, trading_day=day, count=count, day_cap=cap)
    ledger._db.commit()
    _os._exit(1)   # hard crash after the reservation: no completion


class TestDailyRequestLedger:
    def test_aborted_reservation_still_counts(self, tmp_path) -> None:
        """RESERVED-before-run: an invocation that aborts mid-run never
        completes its row — the count stays at the reservation."""
        db = tmp_path / "d.sqlite3"
        led = DailyRequestLedger(db)
        led.reserve(ref="AUTH-A", trading_day="2026-11-30", count=6,
                    day_cap=6)
        # NO complete() — the run aborted after sending requests
        assert led.used("AUTH-A", "2026-11-30") == 6
        led.close()

    def test_completion_records_actual_below_reservation(
            self, tmp_path) -> None:
        db = tmp_path / "d.sqlite3"
        led = DailyRequestLedger(db)
        rid = led.reserve(ref="AUTH-A", trading_day="2026-11-30", count=6,
                          day_cap=6)
        led.complete(rid, actual_spent=2)
        assert led.used("AUTH-A", "2026-11-30") == 2   # conservative max
        led.close()

    def test_trading_days_are_independent(self, tmp_path) -> None:
        db = tmp_path / "d.sqlite3"
        led = DailyRequestLedger(db)
        led.reserve(ref="AUTH-A", trading_day="2026-11-30", count=6,
                    day_cap=6)
        rid = led.reserve(ref="AUTH-A", trading_day="2026-12-01", count=6,
                          day_cap=6)
        led.complete(rid, actual_spent=6)
        assert led.used("AUTH-A", "2026-11-30") == 6
        assert led.used("AUTH-A", "2026-12-01") == 6
        led.close()

    def test_multiprocess_never_exceeds_day_cap(self, tmp_path) -> None:
        """3 real processes x 3 GETs against a 6-cap: exactly two win,
        one refuses; the ledger total never exceeds the cap."""
        db = str(tmp_path / "d.sqlite3")
        procs, outs = [], []
        for i in range(3):
            out = tmp_path / f"out_{i}.json"
            outs.append(out)
            procs.append(multiprocessing.Process(
                target=_reserve_worker,
                args=(db, "AUTH-A", "2026-12-01", 3, 6, str(out))))
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
        results = [json.loads(o.read_text(encoding="utf-8")) for o in outs]
        wins = [r for r in results if r["ok"]]
        losses = [r for r in results if not r["ok"]]
        assert len(wins) == 2 and len(losses) == 1, results
        led = DailyRequestLedger(Path(db))
        assert led.used("AUTH-A", "2026-12-01") == 6
        led.close()

    def test_crash_after_reservation_counts(self, tmp_path) -> None:
        db = str(tmp_path / "d.sqlite3")
        p = multiprocessing.Process(target=_crash_worker,
                                    args=(db, "AUTH-A", "2026-11-30", 6, 6))
        p.start()
        p.join(timeout=60)
        assert p.exitcode == 1
        led = DailyRequestLedger(Path(db))
        assert led.used("AUTH-A", "2026-11-30") == 6   # no undercount
        led.close()
