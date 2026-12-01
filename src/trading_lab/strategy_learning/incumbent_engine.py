"""The incumbent's ENGINE stream (R6 B线 Phase 3): the fixed 70/30
core-satellite rule driven through the SAME backtest machinery as the
challenger's library strategies — one ``BacktestEngine`` (``DEFAULT_COST``
+ ``DEFAULT_EXECUTION``, i.e. commission/spread/slippage fees inside and
T+2 settlement), walked session by session with a contemporaneous
``CurveRecorder`` equity curve.

Rule (the preregistered incumbent — the R5 shadow account's
``core_satellite_70_30``, never re-fitted): core 35/35 SPY/QQQ held
forever from the first jointly-markable stamp, plus a 30%-of-equity SPY
satellite held while the trailing 20d (PIT ``available_closes``) annual
vol <= 25%, sold to cash when the gate flips off. The PIT closes come
from the engine's own ``available_closes`` accessor — signal logic never
touches a future bar.

This replaces the deleted cost-free rule stream: the Champion–Challenger
comparison is only legal between two ENGINE-caliber streams (see
``challenger.BASIS_ENGINE``).

Reuses ``business.research`` primitives (``CurveRecorder``,
``max_affordable_qty``, ``SIZING_BUFFER``) unmodified — the research
drivers' own sizing and recording machinery, no second implementation.
"""

from __future__ import annotations

from decimal import Decimal

from trading_lab.business.research import (
    CurveRecorder,
    SIZING_BUFFER,
    max_affordable_qty,
)
from trading_lab.strategy_learning.blend import (
    SAT_VOL_THRESHOLD,
    VOL_WINDOW,
    trailing_vol,
)

__all__ = ["CORE_SPY_WEIGHT", "CORE_QQQ_WEIGHT", "SATELLITE_WEIGHT",
           "run_core_satellite_70_30"]

#: the fixed incumbent weights (shadow.py core_satellite_70_30)
CORE_SPY_WEIGHT = Decimal("0.35")
CORE_QQQ_WEIGHT = Decimal("0.35")
SATELLITE_WEIGHT = Decimal("0.30")


def run_core_satellite_70_30(
    eng, rec, *,
    core_symbol: str = "SPY", sat_symbol: str = "SPY",
    other_symbol: str = "QQQ",
) -> dict[str, object]:
    """Drive the fixed 70/30 core-satellite rule through ``eng`` (the
    research-driver shape: called with the engine on its timeline, one
    decision per stamp, orders fill at the NEXT stamp — the engine's own
    T+2 settlement and cost model apply). Returns a summary dict; the
    equity curve accumulates on ``record``.

    The satellite leg is tracked from ACTUAL FILL/CANCEL events (one
    order in flight at a time), so partial fills can never desynchronize
    the internal satellite book from the engine's positions.
    """
    core_bought = False
    satellite_shares = Decimal("0")     # shares the satellite leg owns
    pending: dict | None = None         # the in-flight satellite order
    events_seen = 0

    def _absorb_events() -> None:
        """Sync the satellite book with the engine's own execution
        events — attributing FILLs/CANCELs to the satellite ONLY while
        a satellite order is in flight (the core leg's fills are never
        the satellite's)."""
        nonlocal satellite_shares, pending, events_seen
        for event in eng.events[events_seen:]:
            events_seen += 1
            if pending is None or event.symbol != sat_symbol:
                continue
            if event.kind == "FILL":
                signed = event.qty if pending["side"] == "buy" \
                    else -event.qty
                satellite_shares = max(Decimal("0"),
                                       satellite_shares + signed)
                pending = None
            elif event.kind == "CANCEL" or event.kind == "REJECT" \
                    or event.kind == "UNFILLED":
                pending = None

    for ts in eng.timeline:
        eng.run_to(ts)
        _absorb_events()
        marks = eng.mark_prices(ts)
        closes = [b.close for b in eng.available_closes(core_symbol, ts)]
        vol = trailing_vol(closes, VOL_WINDOW)
        invested = vol is not None and vol <= SAT_VOL_THRESHOLD
        if not core_bought:
            if all(s in marks for s in (core_symbol, other_symbol)):
                # core legs: 35/35 of the PRE-fill cash, the research
                # drivers' own sizing (buffer + engine cost model)
                cash = eng.account.cash_available
                for symbol, share in ((core_symbol, CORE_SPY_WEIGHT),
                                      (other_symbol, CORE_QQQ_WEIGHT)):
                    budget = (cash * share * SIZING_BUFFER).quantize(
                        Decimal("0.01"))
                    qty = max_affordable_qty(budget, marks[symbol], eng.cost)
                    if qty > 0:
                        eng.submit(decision_at=ts, symbol=symbol,
                                   side="buy", qty=Decimal(qty))
                core_bought = True
        elif pending is not None:
            pass   # one satellite order in flight — never double-fire
        elif invested and satellite_shares <= 0:
            # satellite entry: 30% of CURRENT EQUITY, capped by the
            # actually settled cash (never a leveraged order)
            equity = eng.account.equity(marks)
            budget = (min(equity * SATELLITE_WEIGHT,
                          eng.account.cash_available) * SIZING_BUFFER
                      ).quantize(Decimal("0.01"))
            qty = max_affordable_qty(budget, marks[sat_symbol], eng.cost)
            if qty > 0:
                eng.submit(decision_at=ts, symbol=sat_symbol,
                           side="buy", qty=Decimal(qty))
                pending = {"side": "buy", "qty": qty}
        elif not invested and satellite_shares > 0:
            eng.submit(decision_at=ts, symbol=sat_symbol,
                       side="sell", qty=satellite_shares)
            pending = {"side": "sell", "qty": satellite_shares}
        rec.stamp(ts)
    eng.run_to_end()   # the loop already stamped every timeline stamp
    return {
        "core_bought": core_bought,
        "satellite_shares_final": str(satellite_shares),
        "fees_total": str(eng.account.fees_total),
    }
