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

The shared core-satellite driver owns reservations, PIT, execution,
confirmed positions and contemporaneous equity recording.
"""

from __future__ import annotations

from decimal import Decimal

from trading_lab.business.research import run_core_satellite
from trading_lab.strategy_learning.blend import SAT_VOL_THRESHOLD, VOL_WINDOW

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
    """Expose the same 70/30 driver and execution policy to both comparisons."""
    core = CORE_SPY_WEIGHT + CORE_QQQ_WEIGHT
    result = run_core_satellite(
        eng, record=rec, core_fraction=core,
        core_weights={core_symbol: CORE_SPY_WEIGHT / core,
                      other_symbol: CORE_QQQ_WEIGHT / core},
        satellite_symbol=sat_symbol, vol_symbol=core_symbol,
        vol_threshold=SAT_VOL_THRESHOLD, vol_window=VOL_WINDOW)
    return {
        "core_bought": result["core_bought"],
        "satellite_shares_final": result["satellite_confirmed_qty_at_end"],
        "fees_total": str(eng.account.fees_total),
    }
