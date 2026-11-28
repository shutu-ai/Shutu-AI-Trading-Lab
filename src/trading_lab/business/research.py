"""R2 restricted real-history research drivers (REAL-OPERATION R2, A-line).

Everything here executes the PRE-REGISTERED rules of
``configs/r2_research_prereg.yaml`` — registered BEFORE any research run
(git commit order is the proof). The rules are executed exactly once; no
post-hoc parameter iteration.

Key contract fixes this module carries (task A2/A3):

- A3 (curve honesty): every strategy records its equity curve DURING the
  stepwise engine walk with CONTEMPORANEOUS positions — the final
  account state is never retro-marked over history. Stamps before a held
  symbol's first availability are skipped and the skip count is
  disclosed (fail-closed availability: equity() refuses unmarked holds,
  the memory-2026-11-28 lesson).
- A2 (unified basis): one initial cash, one cost model, one sizing
  buffer (0.995) across all strategies; B1 is a 50/50 SPY+QQQ all-in
  buy-and-hold (same universe as the candidate), B2 is full-notional
  MA-cross on SPY — no fixed-share drills.

Sharpe/drawdown/utilization are descriptive statistics of the recorded
curve; with no corporate-action data nothing here may be labeled total
return or verified alpha.
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal, ROUND_DOWN
from typing import Callable, Mapping, Sequence

from trading_lab.backtest.engine import BacktestEngine, CostModel, DEFAULT_COST
from trading_lab.backtest.arms import MA_GRID

__all__ = [
    "RESEARCH_VERSION", "SIZING_BUFFER", "StampSkipper", "CurveRecorder",
    "max_affordable_qty", "run_buy_hold", "run_ma_cross_full",
    "curve_metrics", "regime_buckets", "stressed_cost",
]

RESEARCH_VERSION = "r2-research-v1"
SIZING_BUFFER = Decimal("0.995")


class StampSkipper:
    """Counts curve stamps skipped because a held symbol had no mark yet
    (pre-first-availability) — disclosed, never silently dropped."""

    def __init__(self) -> None:
        self.skipped = 0


class CurveRecorder:
    """Contemporaneous equity curve: one stamp per engine step where the
    full held book is markable."""

    def __init__(self, eng: BacktestEngine) -> None:
        self._eng = eng
        self._stamps: list[tuple[dt.datetime, Decimal, Decimal]] = []
        self.skipper = StampSkipper()

    def stamp(self, ts: dt.datetime) -> None:
        eng = self._eng
        marks = eng.mark_prices(ts)
        held_unmarked = [s for s, q in eng.account.positions.items()
                         if q > 0 and s not in marks]
        if held_unmarked:
            self.skipper.skipped += 1
            return
        equity = eng.account.equity(marks)
        cash = eng.account.cash_available + eng.account.cash_unsettled
        self._stamps.append((ts, equity, cash))

    @property
    def stamps(self) -> list[tuple[dt.datetime, Decimal, Decimal]]:
        return list(self._stamps)


def max_affordable_qty(cash: Decimal, price: Decimal,
                       cost: CostModel) -> int:
    """Whole shares affordable under ``cost`` (commission + spread +
    slippage) with the preregistered buffer.

    Sizing uses the ENGINE'S ACTUAL cost model per run: under cost stress
    the same decisions can afford fewer shares — that is the real
    economics being measured. Decisions (when to buy/sell) never depend
    on sizing; rejections for insufficient funds must not occur because
    the buffer covers the stressed overhead (R2 x2 lesson, twice: with a
    base-rate estimate the stressed fills starve; with both 50/50 legs
    sized from pre-fill cash the second leg starves — per-side half
    budgets fix the latter)."""
    if price <= 0 or cash <= 0:
        return 0
    fee_rate = cost.spread_pct + cost.slippage_pct   # FULL actual overhead
    # the buffer SHRINKS the order: budget × 0.995 leaves cash headroom
    # for the decision-close -> fill-open gap on top of the fee overhead
    # (the R2 third lesson — multiplying the rate by the buffer enlarged
    # the order and re-starved stressed fills)
    budget = ((cash - cost.commission_per_trade) * SIZING_BUFFER
              / (Decimal("1") + fee_rate))
    return int((budget / price).to_integral_value(rounding=ROUND_DOWN))


def run_buy_hold(eng: BacktestEngine, *, symbols: Sequence[str],
                 record: CurveRecorder) -> dict[str, object]:
    """B1: 50/50 all-in buy-and-hold across ``symbols`` at the first
    jointly markable stamp; curve recorded contemporaneously."""
    bought = False
    for ts in eng.timeline:
        eng.run_to(ts)
        if not bought:
            marks = eng.mark_prices(ts)
            if all(s in marks for s in symbols):
                # each side sized from the PRE-fill cash with its own half
                # budget AND the sizing buffer — the two orders fill at the
                # same next stamp, so the second must never starve (R2 x2 bug)
                cost = eng.cost
                cash = eng.account.cash_available
                for symbol in symbols:
                    price = marks[symbol]
                    side_budget = (cash * SIZING_BUFFER
                                   / Decimal(len(symbols))).quantize(
                                       Decimal("0.01"))
                    qty = max_affordable_qty(side_budget, price, cost)
                    if qty > 0:
                        eng.submit(decision_at=ts, symbol=symbol,
                                   side="buy", qty=Decimal(qty))
                bought = True
        else:
            record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"bought": bought}


def run_ma_cross_full(eng: BacktestEngine, *, symbol: str,
                      short_n: int, long_n: int,
                      record: CurveRecorder) -> dict[str, object]:
    """B2: full-notional MA-cross on ``symbol`` — same decision rule as
    arms._run_ma_cross (one declared rule), unified all-in sizing, curve
    recorded contemporaneously inside the stepwise walk."""
    decided_above: bool | None = None
    for ts in eng.timeline:
        eng.run_to(ts)
        closes = [b.close for b in eng.available_closes(symbol, ts)]
        if len(closes) < long_n:
            record.stamp(ts)
            continue
        ma_long = sum(closes[-long_n:], Decimal("0")) / long_n
        ma_short = sum(closes[-short_n:], Decimal("0")) / short_n
        above = ma_short > ma_long
        held = eng.account.positions.get(symbol, Decimal("0")) > 0
        entry = decided_above is None or above != decided_above
        if entry and above and not held:
            marks = eng.mark_prices(ts)
            price = marks.get(symbol)
            if price is not None:
                qty = max_affordable_qty(eng.account.cash_available,
                                         price, eng.cost)
                if qty > 0:
                    eng.submit(decision_at=ts, symbol=symbol,
                               side="buy", qty=Decimal(qty))
        elif entry and not above and held:
            held_qty = eng.account.positions.get(symbol, Decimal("0"))
            if held_qty > 0:
                eng.submit(decision_at=ts, symbol=symbol,
                           side="sell", qty=held_qty)
        decided_above = above
        record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"decided_above_final": decided_above}


def curve_metrics(curve: Sequence[tuple[dt.datetime, Decimal, Decimal]],
                  *, initial_cash: Decimal, eng: BacktestEngine,
                  sessions: int) -> dict[str, object]:
    """Preregistered metric set over a contemporaneous curve."""
    if not curve:
        raise ValueError("empty curve — nothing to measure")
    final_equity = curve[-1][1]
    total_return = (final_equity / initial_cash - Decimal("1"))
    cagr = None
    if sessions > 252:
        years = Decimal(sessions) / Decimal("252")
        ratio = float(final_equity / initial_cash)
        cagr = (ratio ** (1.0 / float(years)) - 1.0) * 100.0
    peak = Decimal("0")
    max_dd = Decimal("0")
    for _, equity, _cash in curve:
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
    # daily log returns on equity ratio (descriptive Sharpe, rf = 0)
    rets: list[float] = []
    for (_, e0, _), (_, e1, _) in zip(curve, curve[1:]):
        if e0 > 0 and e1 > 0:
            rets.append(math.log(float(e1) / float(e0)))
    sharpe = None
    if len(rets) > 1:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = mean / std * math.sqrt(252.0)
    cash_util = [
        (equity - cash) / equity if equity > 0 else Decimal("0")
        for _, equity, cash in curve]
    utilization = sum(cash_util, Decimal("0")) / Decimal(len(cash_util))
    return {
        "final_equity": str(final_equity.quantize(Decimal("0.01"))),
        "total_return_pct": str((total_return * 100).quantize(Decimal("0.01"))),
        "cagr_pct": None if cagr is None else str(Decimal(str(round(cagr, 2)))),
        "max_drawdown_pct": str((max_dd * 100).quantize(Decimal("0.01"))),
        "sharpe": None if sharpe is None else str(Decimal(str(round(sharpe, 3)))),
        "turnover_pct": str(((eng._buy_gross + eng._sell_gross)
                             / initial_cash * 100).quantize(Decimal("0.01"))),
        "fees_usd": str(eng.account.fees_total.quantize(Decimal("0.01"))),
        "utilization_pct": str((utilization * 100).quantize(Decimal("0.01"))),
        "curve_stamps": len(curve),
        "stamps_skipped_pre_availability": None,
    }


def regime_buckets(curve: Sequence[tuple[dt.datetime, Decimal, Decimal]],
                   spy_closes: Sequence[tuple[dt.datetime, Decimal]],
                   *, vol_window: int = 20,
                   classify: Callable[[dt.datetime], str] | None = None,
                   ) -> dict[str, dict[str, str]]:
    """Descriptive per-regime metrics over full-sample volatility
    tertiles (preregistered as DESCRIPTIVE — the tertiles are computed
    on the whole window, so this bucketing is look-ahead by construction
    and never a tradable rule)."""
    closes_by_date = {ts.date(): c for ts, c in spy_closes}
    dates = sorted(closes_by_date)
    vols: dict[dt.date, float | None] = {}
    for i, d in enumerate(dates):
        if i < vol_window:
            vols[d] = None
            continue
        window = [float(closes_by_date[x]) for x in dates[i - vol_window:i + 1]]
        rets = [math.log(b / a) for a, b in zip(window, window[1:])]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        vols[d] = math.sqrt(var) * math.sqrt(252.0)
    known = sorted(v for v in vols.values() if v is not None)
    t1 = known[int(len(known) * 1 / 3)]
    t2 = known[int(len(known) * 2 / 3)]

    def bucket(d: dt.date) -> str:
        v = vols.get(d)
        if v is None:
            return "UNKNOWN"
        return "LOW_VOL" if v <= t1 else "MID_VOL" if v <= t2 else "HIGH_VOL"

    out: dict[str, dict[str, str]] = {}
    agg: dict[str, list[float]] = {}
    first: dict[str, Decimal | None] = {}
    last: dict[str, Decimal] = {}
    dd: dict[str, Decimal] = {}
    peak: dict[str, Decimal] = {}
    for ts, equity, _cash in curve:
        b = bucket(ts.date())
        if b == "UNKNOWN":
            continue
        agg.setdefault(b, []).append(math.log(float(equity)))
        if first.get(b) is None:
            first[b] = equity
        last[b] = equity
        peak[b] = max(peak.get(b, Decimal("0")), equity)
        d = (peak[b] - equity) / peak[b] if peak[b] > 0 else Decimal("0")
        dd[b] = max(dd.get(b, Decimal("0")), d)
    for b, logs in sorted(agg.items()):
        if len(logs) < 2:
            continue
        rets = [b2 - a for a, b2 in zip(logs, logs[1:])]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1) if len(rets) > 1 else 0.0
        std = math.sqrt(var)
        out[b] = {
            "sessions": str(len(logs)),
            "period_return_pct": str(Decimal(str(round(
                (math.exp(sum(rets)) - 1.0) * 100.0, 2)))),
            "ann_vol_sharpe": str(Decimal(str(round(
                (mean / std * math.sqrt(252.0)) if std > 0 else 0.0, 3)))),
            "max_drawdown_pct": str((dd[b] * 100).quantize(Decimal("0.01"))),
        }
    out["_tertiles"] = {"t1": str(Decimal(str(round(t1, 4)))),
                        "t2": str(Decimal(str(round(t2, 4))))}
    return out


def stressed_cost(base: CostModel, factor: int) -> CostModel:
    """Preregistered cost stress: spread+slippage scaled, commission kept."""
    f = Decimal(factor)
    return CostModel(
        commission_per_trade=base.commission_per_trade,
        spread_pct=base.spread_pct * f,
        slippage_pct=base.slippage_pct * f,
    )
