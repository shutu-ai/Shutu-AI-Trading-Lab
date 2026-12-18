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

from trading_lab.business.research_execution import ResearchEngine
from trading_lab.backtest.engine import CostModel, DEFAULT_COST
from trading_lab.backtest.arms import MA_GRID

__all__ = [
    "RESEARCH_VERSION", "SIZING_BUFFER", "StampSkipper", "CurveRecorder",
    "max_affordable_qty", "run_buy_hold", "run_ma_cross_full",
    "run_binary_target", "run_return_rule", "submit_research_buy",
    "curve_metrics", "regime_buckets", "stressed_cost",
]

RESEARCH_VERSION = "research-cash-v2"
SIZING_BUFFER = Decimal("0.995")


class StampSkipper:
    """Counts curve stamps skipped because a held symbol had no mark yet
    (pre-first-availability) — disclosed, never silently dropped."""

    def __init__(self) -> None:
        self.skipped = 0


class CurveRecorder:
    """Contemporaneous equity curve: one stamp per engine step where the
    full held book is markable. Stamps carry cumulative gross traded and
    fees so SEGMENT metrics (R3 A2: fees/turnover/DD scoped to the
    scored window) are exact deltas, never whole-run values."""

    def __init__(self, eng: ResearchEngine) -> None:
        self._eng = eng
        self._stamps: list[tuple[dt.datetime, Decimal, Decimal,
                                 Decimal, Decimal]] = []
        self.skipper = StampSkipper()

    def stamp(self, ts: dt.datetime) -> None:
        if self._stamps and ts <= self._stamps[-1][0]:
            raise ValueError("equity stamps must strictly increase")
        eng = self._eng
        marks = eng.mark_prices(ts)
        held_unmarked = [s for s, q in eng.account.positions.items()
                         if q > 0 and s not in marks]
        if held_unmarked:
            self.skipper.skipped += 1
            return
        equity = eng.account.equity(marks)
        cash = eng.account.cash_available + eng.account.cash_unsettled
        gross = eng._buy_gross + eng._sell_gross
        fees = eng.account.fees_total
        self._stamps.append((ts, equity, cash, gross, fees))

    @property
    def stamps(self) -> list[tuple[dt.datetime, Decimal, Decimal,
                                   Decimal, Decimal]]:
        return list(self._stamps)


def max_affordable_qty(cash: Decimal, price: Decimal,
                       cost: CostModel) -> int:
    """Whole shares affordable under ``cost`` (commission + spread +
    slippage) with the preregistered buffer.

    This is the decision-time upper bound. An opening gap can
    exceed the buffer, so the engine independently enforces cash_limit.
    """
    if price <= 0 or cash <= cost.commission_per_trade:
        return 0
    fee_rate = cost.spread_pct + cost.slippage_pct   # FULL actual overhead
    # the buffer SHRINKS the order: budget × 0.995 leaves cash headroom
    # for the decision-close -> fill-open gap on top of the fee overhead
    # (the R2 third lesson — multiplying the rate by the buffer enlarged
    # the order and re-starved stressed fills)
    budget = ((cash - cost.commission_per_trade) * SIZING_BUFFER
              / (Decimal("1") + fee_rate))
    return int((budget / price).to_integral_value(rounding=ROUND_DOWN))


def submit_research_buy(
    eng: ResearchEngine, ts: dt.datetime, symbol: str, price: Decimal,
    allocation: Decimal, *, remaining: Decimal | None = None,
) -> bool:
    """Reserve a settled sleeve including entry cost, retaining an exit fee."""
    if eng.has_pending(symbol):
        return False
    limit = min(eng.unreserved_cash, allocation) - eng.cost.commission_per_trade
    qty = Decimal(max_affordable_qty(limit, price, eng.cost))
    if remaining is not None:
        qty = min(qty, remaining)
    if qty <= 0:
        return False
    eng.submit(decision_at=ts, symbol=symbol, side="buy", qty=qty,
               cash_limit=limit)
    return True


def run_buy_hold(eng: ResearchEngine, *, symbols: Sequence[str],
                 record: CurveRecorder) -> dict[str, object]:
    """Equal, separately reserved cash sleeves across the universe."""
    if not symbols or len(set(symbols)) != len(symbols):
        raise ValueError("buy and hold requires unique symbols")
    weight = Decimal("1") / len(symbols)
    return run_weighted_buy_hold(eng, weights=dict.fromkeys(symbols, weight),
                                 record=record)


def run_binary_target(eng: ResearchEngine, *, symbol: str, record: CurveRecorder,
                      warmup: int, signal: Callable[[Sequence[Decimal],
                                                     dt.datetime], bool],
                      ) -> dict[str, object]:
    """Reconcile an all-in/cash signal with actual fills at each decision.

    Retry empty entries, liquidity-limited residuals and incomplete exits
    only while the current target warrants it. A cash resize is terminal.
    ``signal`` receives the symbol's PIT closes AND the decision stamp
    (the stamp lets pair rules pull the partner symbol's closes from the
    same engine — one engine, one execution policy)."""
    target = None
    waits = 0
    below_minimum = 0
    residual = None
    cursor = len(eng.events)
    for ts in eng.timeline:
        eng.run_to(ts)
        for event in eng.events[cursor:]:
            if event.symbol == symbol and event.kind == "CANCEL" and target:
                residual = event.qty if event.detail == "volume_cap_residual" else None
            if event.symbol == symbol and event.kind == "FILL":
                residual = None
        cursor = len(eng.events)
        closes = [b.close for b in eng.available_closes(symbol, ts)]
        if len(closes) >= warmup:
            target = signal(closes, ts)
            held = eng.account.positions.get(symbol, Decimal("0"))
            if not target:
                residual = None
            if not eng.has_pending(symbol):
                if not target and held > 0:
                    eng.submit(decision_at=ts, symbol=symbol, side="sell", qty=held)
                elif target and (not held or residual):
                    price = eng.mark_prices(ts).get(symbol)
                    if eng.account.cash_unsettled:
                        waits += 1
                    elif price is not None and not submit_research_buy(
                            eng, ts, symbol, price, eng.unreserved_cash,
                            remaining=residual):
                        below_minimum += 1
        record.stamp(ts)
    eng.run_to_end()
    return {**execution_stats(eng), "settlement_waits": waits,
            "below_minimum": below_minimum, "target_at_end": target,
            "held_at_end": eng.account.positions.get(symbol, 0) > 0}


def run_return_rule(eng: ResearchEngine, *, symbol: str, record: CurveRecorder,
                    warmup: int, should_hold: Callable[..., bool],
                    other_symbol: str | None = None,
                    ) -> dict[str, object]:
    """The same execution policy for registered factors and compiled rules.

    ``other_symbol`` (cross-asset confirmation, prereg v2): the hold
    predicate then receives BOTH the symbol's daily returns and the
    partner symbol's daily returns, both strictly PIT at the same stamp,
    both read from the SAME engine — never a second price source."""
    def signal(closes: Sequence[Decimal], ts: dt.datetime) -> bool:
        prices = list(map(float, closes))
        rets = [b / a - 1.0 for a, b in zip(prices, prices[1:])]
        if other_symbol is None:
            return should_hold(rets)
        other_closes = eng.available_closes(other_symbol, ts)
        other_prices = list(map(float, (b.close for b in other_closes)))
        other_rets = [b / a - 1.0
                      for a, b in zip(other_prices, other_prices[1:])]
        return should_hold(rets, other_rets)

    return run_binary_target(eng, symbol=symbol, record=record, warmup=warmup,
                             signal=signal)


def execution_stats(eng: ResearchEngine) -> dict[str, int]:
    """Count residual cancellations separately from outright rejections."""
    return {"decisions": sum(e.kind == "DECISION" for e in eng.events),
            "fills": sum(e.kind == "FILL" for e in eng.events),
            "rejects": sum(e.kind == "REJECT" for e in eng.events),
            "unfilled": sum(e.kind == "UNFILLED" for e in eng.events),
            "cash_resizes": sum(e.detail == "cash_limit_residual" for e in eng.events),
            "volume_residuals": sum(e.detail == "volume_cap_residual" for e in eng.events),
            "end_cancels": sum(e.detail == "end_of_data" for e in eng.events)}


def run_ma_cross_full(eng: ResearchEngine, *, symbol: str,
                      short_n: int, long_n: int,
                      record: CurveRecorder) -> dict[str, object]:
    def above(closes: Sequence[Decimal], ts: dt.datetime) -> bool:
        return (sum(closes[-short_n:]) / short_n >
                sum(closes[-long_n:]) / long_n)

    result = run_binary_target(eng, symbol=symbol, record=record,
                               warmup=long_n, signal=above)
    return {**result, "decided_above_final": result["target_at_end"]}


def curve_metrics(curve: Sequence[tuple[dt.datetime, Decimal, Decimal,
                                        Decimal, Decimal]],
                  *, initial_cash: Decimal, eng: ResearchEngine | None = None,
                  sessions: int | None = None) -> dict[str, object]:
    """Preregistered metric set over a (segment of a) contemporaneous
    curve. R3 A2: fees/turnover are SEGMENT deltas from the cumulative
    counters carried on the stamps; the return base is the segment's
    FIRST stamp (period-start equity), never the run start."""
    if not curve:
        raise ValueError("empty curve — nothing to measure")
    final_equity = curve[-1][1]
    base_equity = curve[0][1]                       # period-start base (R3)
    total_return = (final_equity / base_equity - Decimal("1"))
    n = sessions if sessions is not None else len(curve)
    cagr = None
    if n > 252:
        years = Decimal(n) / Decimal("252")
        ratio = float(final_equity / base_equity)
        cagr = (ratio ** (1.0 / float(years)) - 1.0) * 100.0
    peak = base_equity
    max_dd = Decimal("0")
    for _, equity, _cash, _g, _f in curve:
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
    rets: list[float] = []
    for (_, e0, *_), (_, e1, *_) in zip(curve, curve[1:]):
        if e0 > 0 and e1 > 0:
            rets.append(math.log(float(e1) / float(e0)))
    sharpe = None
    if len(rets) > 1:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = mean / std * math.sqrt(252.0)
    cash_util = [(equity - cash) / equity if equity > 0 else Decimal("0")
                 for _, equity, cash, _g, _f in curve]
    utilization = sum(cash_util, Decimal("0")) / Decimal(len(cash_util))
    gross_start, fees_start = curve[0][3], curve[0][4]
    gross_end, fees_end = curve[-1][3], curve[-1][4]
    seg_gross = gross_end - gross_start
    seg_fees = fees_end - fees_start
    return {
        "period_start_equity": str(base_equity.quantize(Decimal("0.01"))),
        "final_equity": str(final_equity.quantize(Decimal("0.01"))),
        "total_return_pct": str((total_return * 100).quantize(Decimal("0.01"))),
        "cagr_pct": None if cagr is None else str(Decimal(str(round(cagr, 2)))),
        "max_drawdown_pct": str((max_dd * 100).quantize(Decimal("0.01"))),
        "sharpe": None if sharpe is None else str(Decimal(str(round(sharpe, 3)))),
        "turnover_pct": str((seg_gross / initial_cash * 100).quantize(
            Decimal("0.01"))),
        "fees_usd": str(seg_fees.quantize(Decimal("0.01"))),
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
    # R3 A3: contiguous daily log returns first (adjacent stamps only,
    # gap <= 4 calendar days), each attributed to the bucket of its END
    # date; per-bucket drawdown tracked WITHIN contiguous runs (peaks
    # reset at gaps) — equity levels are never differenced across gaps.
    rets_by: dict[str, list[float]] = {}
    dd_by: dict[str, Decimal] = {}
    peak_by: dict[str, Decimal] = {}
    prev: tuple[str, dt.date] | None = None
    for (ts0, e0, *_), (ts1, e1, *_) in zip(curve, curve[1:]):
        contiguous = (ts1.date() - ts0.date()).days <= 4
        if e0 <= 0 or e1 <= 0:
            prev = None
            continue
        b = bucket(ts1.date())
        if b == "UNKNOWN":
            prev = None
            continue
        rets_by.setdefault(b, []).append(math.log(float(e1) / float(e0)))
        if not contiguous or prev is None or prev[0] != b:
            peak_by[b] = e1
        else:
            peak_by[b] = max(peak_by.get(b, e1), e1)
            dd = ((peak_by[b] - e1) / peak_by[b]) if peak_by[b] > 0 \
                else Decimal("0")
            dd_by[b] = max(dd_by.get(b, Decimal("0")), dd)
        prev = (b, ts1.date())
    for b, rets in sorted(rets_by.items()):
        if len(rets) < 2:
            continue
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1) if len(rets) > 1 else 0.0
        std = math.sqrt(var)
        out[b] = {
            "sessions": str(len(rets)),
            "period_return_pct": str(Decimal(str(round(
                (math.exp(sum(rets)) - 1.0) * 100.0, 2)))),
            "ann_vol_sharpe": str(Decimal(str(round(
                (mean / std * math.sqrt(252.0)) if std > 0 else 0.0, 3)))),
            "max_drawdown_pct": str((dd_by.get(b, Decimal("0")) * 100)
                                    .quantize(Decimal("0.01"))),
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


# ---------------------------------------------------------------------------
# R3 candidate family (preregistered constants, one run each — no search)
# ---------------------------------------------------------------------------

#: fixed causal threshold for tradable regime rules (NOT the descriptive
#: tertiles): trailing 20d realized vol at or below this = investable
SAT_VOL_THRESHOLD = 0.25


def _spy_trailing_vol(eng: ResearchEngine, ts: dt.datetime, window: int,
                      symbol: str = "SPY") -> float | None:
    # The caller may have supplied all historical closes. Only the engine
    # knows which bars are information-available at this instant.
    visible = eng.available_closes(symbol, ts)
    if len(visible) < window + 1:
        return None
    window_closes = [float(b.close) for b in visible[-(window + 1):]]
    rets = [math.log(b / a) for a, b in zip(window_closes, window_closes[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def run_weighted_buy_hold(eng: ResearchEngine, *,
                          weights: Mapping[str, Decimal],
                          record: CurveRecorder) -> dict[str, object]:
    """Generalized B1: all-in at the first jointly markable stamp with
    fixed per-symbol weights (50/50, 60/40, 70/30 core sleeves)."""
    if (not weights or any(w < 0 for w in weights.values())
            or not 0 < sum(weights.values()) <= 1):
        raise ValueError("invalid sleeve weights")
    budgets = {s: eng.unreserved_cash * w for s, w in weights.items() if w}
    for ts in eng.timeline:
        eng.run_to(ts)
        marks = eng.mark_prices(ts)
        if budgets.keys() <= marks.keys():
            for symbol, amount in sorted(budgets.items()):
                if not eng.account.positions.get(symbol):
                    submit_research_buy(eng, ts, symbol, marks[symbol], amount)
        record.stamp(ts)
    eng.run_to_end()
    return {"bought": all(eng.account.positions.get(s) for s in budgets)}


def run_core_satellite(eng: ResearchEngine, *,
                       core_weights: Mapping[str, Decimal],
                       core_fraction: Decimal,
                       satellite_symbol: str,
                       record: CurveRecorder,
                       spy_closes: Sequence[tuple[dt.datetime, Decimal]] | None = None,
                       vol_symbol: str = "SPY",
                       vol_threshold: float = SAT_VOL_THRESHOLD,
                       vol_window: int = 20) -> dict[str, object]:
    """Core sleeve = weighted buy&hold of core_fraction; satellite sleeve
    = the remainder in ``satellite_symbol``, held while trailing 20d SPY
    vol is at/below the FIXED causal threshold, else cash (T+2
    settlement respected via cash_available). One declared rule, one
    run — the R3 core-satellite candidate. spy_closes remains accepted
    for compatibility. Prices are read through the PIT accessor."""
    if not 0 <= core_fraction <= 1 or any(w < 0 for w in core_weights.values()) \
            or sum(core_weights.values()) > 1:
        raise ValueError("invalid core weights")
    budgets = {s: eng.unreserved_cash * core_fraction * w
               for s, w in core_weights.items() if w and core_fraction}
    baseline = None
    satellite_qty = Decimal("0")
    for ts in eng.timeline:
        eng.run_to(ts)
        marks = eng.mark_prices(ts)
        positions = eng.account.positions
        pos = positions.get(satellite_symbol, Decimal("0"))
        if baseline is None and budgets.keys() <= marks.keys():
            # Start the satellite only after all core purchases are confirmed.
            if all(positions.get(s) for s in budgets):
                baseline = pos
            else:
                for s, amount in sorted(budgets.items()):
                    if not positions.get(s):
                        submit_research_buy(eng, ts, s, marks[s], amount)
        if baseline is not None:
            satellite_qty = max(Decimal("0"), pos - baseline)
            vol = _spy_trailing_vol(eng, ts, vol_window, vol_symbol)
            if vol is not None and not eng.has_pending(satellite_symbol):
                if vol > vol_threshold and satellite_qty:
                    eng.submit(decision_at=ts, symbol=satellite_symbol,
                               side="sell", qty=satellite_qty)
                elif vol <= vol_threshold and not satellite_qty and \
                        satellite_symbol in marks and not eng.account.cash_unsettled:
                    sleeve = eng.account.equity(marks) * (1 - core_fraction)
                    submit_research_buy(
                        eng, ts, satellite_symbol, marks[satellite_symbol], sleeve)
        record.stamp(ts)
    eng.run_to_end()
    return {"core_bought": baseline is not None,
            "satellite_open_at_end": satellite_qty > 0,
            "satellite_confirmed_qty_at_end": str(satellite_qty)}


def run_long_trend(eng: ResearchEngine, *, symbol: str, ma_n: int = 200,
                   record: CurveRecorder,
                   ) -> dict[str, object]:
    """Long-term trend candidate: full-notional in ``symbol`` while its
    close > MA(ma_n), else cash; trades only on state changes (low
    turnover by construction)."""
    return run_binary_target(
        eng, symbol=symbol, record=record, warmup=ma_n,
        signal=lambda closes, ts: closes[-1] > sum(closes[-ma_n:]) / ma_n)


def run_vol_target(eng: ResearchEngine, *, symbol: str,
                   target_vol: float = 0.10, vol_window: int = 20,
                   rebalance_gap: Decimal = Decimal("0.10"),
                   record: CurveRecorder,
                   spy_closes: Sequence[tuple[dt.datetime, Decimal]],
                   ) -> dict[str, object]:
    """Volatility-target candidate: exposure = min(1, target/vol20);
    rebalanced only when |target - current| exceeds the gap (low
    turnover). spy_closes remains accepted for compatibility. Prices are
    read through the PIT accessor and exposure from the account."""
    last_weight = Decimal("0")
    last_rebalance: dt.date | None = None
    for ts in eng.timeline:
        eng.run_to(ts)
        vol = _spy_trailing_vol(eng, ts, vol_window)
        marks = eng.mark_prices(ts)
        price = marks.get(symbol)
        if vol is None or price is None:
            record.stamp(ts)
            continue
        target = Decimal(str(min(1.0, target_vol / vol if vol > 0 else 1.0)))
        held_qty = eng.account.positions.get(symbol, Decimal("0"))
        equity = eng.account.equity(marks)
        current = (held_qty * price / equity) if equity > 0 else Decimal("0")
        week_passed = (last_rebalance is None
                       or (ts.date() - last_rebalance).days >= 5)
        if (week_passed and abs(target - current) >= rebalance_gap
                and not eng.has_pending(symbol)):
            if target > current:
                submit_research_buy(eng, ts, symbol, price, (target - current) * equity)
            elif held_qty > 0:
                sell_qty = ((current - target) * equity / price) \
                    .quantize(Decimal("1"), rounding=ROUND_DOWN)
                if sell_qty > 0:
                    eng.submit(decision_at=ts, symbol=symbol, side="sell",
                               qty=sell_qty)
            last_weight = target
            last_rebalance = ts.date()
        record.stamp(ts)
    eng.run_to_end()
    return {"last_target_weight": str(last_weight)}
