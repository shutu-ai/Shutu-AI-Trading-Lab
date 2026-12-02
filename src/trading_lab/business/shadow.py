"""Multi-strategy shadow accounts (R5 A线): independent forward-observation
portfolios driven by the fixed research rules, executed through the REAL
DailyWorkflow machinery (SchemaGate -> RiskEngine -> OMS -> FakeBroker),
one isolated state directory per strategy — no second OMS, no shared
book. Each account's decision is built from the SAME real snapshot the
main cycle uses; execution follows the ordinary PENDING -> next-open
semantics, so nothing fills before the market actually opens.

Rules (preregistered constants, mirroring research.py):
  B1_buy_hold_50_50   SPY 50% / QQQ 50%
  core_satellite_70_30  core 70% (35/35 SPY/QQQ) + satellite 30% in SPY
                        held while trailing 20d vol <= 25%, else cash
  vol_target_10       SPY exposure = min(1, 10% / trailing 20d vol)
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from typing import Mapping

from trading_lab.business.types import DecisionOutput
from trading_lab.contracts import AllocationItem, TargetPortfolio

__all__ = ["SHADOW_STRATEGIES", "build_shadow_decision"]

SAT_VOL_THRESHOLD = 0.25
VOL_WINDOW = 20
RISK_BUDGET_ID = "MOCK-RISK"


def _trailing_vol(closes: list[Decimal], window: int) -> float | None:
    if len(closes) < window + 1:
        return None
    rets = [math.log(float(b) / float(a))
            for a, b in zip(closes, closes[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


SHADOW_STRATEGIES: tuple[str, ...] = (
    "B1_buy_hold_50_50", "core_satellite_70_30", "vol_target_10")


def build_shadow_decision(
    strategy_id: str,
    *,
    marks: Mapping[str, Decimal],
    spy_closes: Sequence[Decimal],
    asof: dt.datetime,
    rationale_note: str = "",
) -> DecisionOutput:
    """One strategy's CURRENT target allocation from the real marks.

    ``spy_closes`` = PIT-available SPY closes (oldest..newest). Raises
    ValueError for unknown ids or missing SPY marks (fail closed — a
    shadow account never invents a target without prices)."""
    if "SPY" not in marks or "QQQ" not in marks:
        raise ValueError("SHADOW_TARGET_REFUSED:SPY/QQQ marks required")
    vol = _trailing_vol(list(spy_closes), VOL_WINDOW)
    legs: dict[str, Decimal] = {}
    reason: str
    if strategy_id == "B1_buy_hold_50_50":
        legs = {"SPY": Decimal("0.5"), "QQQ": Decimal("0.5")}
        reason = "core buy&hold 50/50 (fixed)"
    elif strategy_id == "core_satellite_70_30":
        sat = (vol is not None and vol <= SAT_VOL_THRESHOLD)
        legs = {"SPY": Decimal("0.35"), "QQQ": Decimal("0.35")}
        if sat:
            legs["SPY"] = legs["SPY"] + Decimal("0.30")
        reason = (f"core 70% + satellite 30% "
                  f"{'INVESTED' if sat else 'CASH'} "
                  f"(20d vol={None if vol is None else round(vol, 4)})")
    elif strategy_id == "vol_target_10":
        if vol is None or vol <= 0:
            raise ValueError("SHADOW_TARGET_REFUSED:vol unavailable")
        expo = min(Decimal("1"), Decimal(str(round(0.10 / vol, 4))))
        legs = {"SPY": expo}
        reason = f"vol target 10% -> exposure {expo} (20d vol={round(vol, 4)})"
    else:
        raise ValueError(f"SHADOW_TARGET_REFUSED:unknown strategy {strategy_id!r}")
    if rationale_note:
        reason = f"{reason}; {rationale_note}"
    alloc = tuple(AllocationItem(symbol=s, weight=w)
                  for s, w in sorted(legs.items()))
    cash = Decimal("1") - sum(legs.values())
    target = TargetPortfolio(
        account_id=f"SHADOW-{strategy_id}",
        allocation=alloc, cash_weight=cash,
        risk_budget_id=RISK_BUDGET_ID, timestamp=asof)
    from trading_lab.security.canonical import canonical_digest
    dh = canonical_digest({"strategy": strategy_id, "asof": asof.isoformat(),
                           "alloc": sorted(legs.items())})
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id=strategy_id, target=target,
        no_trade_reasons=(), candidate_scores={},
        rationale=f"[shadow] {reason}", decision_hash=dh)
