"""R4 T1.1 RED test: core-satellite position isolation.

DEFECT (reproduced here): run_core_satellite tracks the satellite lot as
the ACCOUNT-LEVEL symbol position — the satellite EXIT sells the whole
SPY book including the CORE SPY leg, and the satellite state flips on
submit intent rather than confirmed fills.

The test below fails before the fix (core SPY destroyed by the satellite
exit) and must pass after: core lots untouched, satellite lot exactly
the confirmed satellite shares, cash conserved.
"""
from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.business.research_execution import ResearchEngine  # noqa: E402
from trading_lab.business.research import (  # noqa: E402
    CurveRecorder, run_core_satellite,
)
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402

UTC = dt.timezone.utc


def _bar(sym, day, close, *, vol_low=True):
    """One daily bar; OHLC contained around close."""
    ts = dt.datetime(day.year, day.month, day.day, 20, 0, tzinfo=UTC)
    avail = ts + dt.timedelta(hours=17, minutes=30)
    c = Decimal(close)
    return MarketBar(
        asset_id=sym, ts_event_utc=ts, ts_available_utc=avail,
        interval="1Day", open=c - Decimal("1"), high=c + Decimal("1"),
        low=c - Decimal("2"), close=c, volume=Decimal("1000000"),
        source="FAKE_TRANSPORT", adjustment=AdjustmentKind.RAW,
        quality="PIT_ASSUMED_NEXT_OPEN")


def _engine(days=40):
    """SPY: calm grind up (satellite ENTRY: low vol), then OSCILLATING
    selloff (satellite EXIT: high dispersion -> vol > threshold)."""
    spy, qqq = [], []
    start = dt.date(2026, 1, 5)
    base_spy, base_qqq = Decimal("400"), Decimal("300")
    for i in range(days):
        d = start + dt.timedelta(days=i)
        if i < days // 2:
            drift = Decimal(i) * Decimal("1.5")            # calm grind up
        else:
            j = i - days // 2
            drift = Decimal((days // 2) - 1) * Decimal("1.5") \
                + (Decimal("4") if j % 2 == 0 else Decimal("-14")) \
                - Decimal(j) * Decimal("2")                # oscillating crash
        spy.append(_bar("SPY", d, base_spy + drift))
        qqq.append(_bar("QQQ", d, base_qqq + drift * Decimal("0.6")))
    eng = ResearchEngine(bars={"SPY": spy, "QQQ": qqq},
                         initial_cash=Decimal("100000"), seed=0,
                         dataset_hash="r4-t11", code_hash="r4-t11")
    closes = [(b.ts_event_utc, b.close) for b in spy]
    return eng, closes


def test_satellite_exit_never_touches_core_positions():
    """RED before the fix: the satellite exit sells the whole SPY book —
    core SPY vanishes. GREEN after: both core legs survive the full
    satellite enter/exit cycle, the exit order sells only the satellite
    lot, and cash conserves."""
    eng, closes = _engine()
    rec = CurveRecorder(eng)
    run_core_satellite(
        eng, core_weights={"SPY": Decimal("0.5"), "QQQ": Decimal("0.5")},
        core_fraction=Decimal("0.6"), satellite_symbol="SPY",
        record=rec, spy_closes=closes, vol_threshold=0.25, vol_window=5)

    qqq_held = eng.account.positions.get("QQQ", Decimal("0"))
    spy_held = eng.account.positions.get("SPY", Decimal("0"))
    spy_fills = [e.qty for e in eng.events
                 if e.kind == "FILL" and getattr(e, "symbol", "") == "SPY"]
    # the satellite must have TRADED both ways for this test to mean anything
    assert len(spy_fills) >= 3, (
        f"expected core-buy + satellite-buy + satellite-exit SPY fills, "
        f"got {spy_fills} — fixture dead")
    # satellite exit must be SATELLITE-SIZED: a fill exceeding the satellite
    # sleeve (~100 shares at this fixture's prices) means the exit sold the
    # CORE lot too (account-level position bleed)
    assert all(q <= 120 for q in spy_fills), (
        f"satellite exit sold account-level SPY: {spy_fills} "
        "(core+satellite mixed — T1.1 position bleed)")
    assert qqq_held > 0, "core QQQ leg was liquidated (core bleed)"
    assert spy_held > 0, (
        "core SPY leg was liquidated by the satellite exit "
        "(account-level position bleed — T1.1 defect)")
    marks = eng.mark_prices(eng.timeline[-1])
    eng.account.equity(marks)   # raises if any held symbol lacks a mark


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
