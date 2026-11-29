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
    full held book is markable. Stamps carry cumulative gross traded and
    fees so SEGMENT metrics (R3 A2: fees/turnover/DD scoped to the
    scored window) are exact deltas, never whole-run values."""

    def __init__(self, eng: BacktestEngine) -> None:
        self._eng = eng
        self._stamps: list[tuple[dt.datetime, Decimal, Decimal,
                                 Decimal, Decimal]] = []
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


def curve_metrics(curve: Sequence[tuple[dt.datetime, Decimal, Decimal,
                                        Decimal, Decimal]],
                  *, initial_cash: Decimal, eng: BacktestEngine | None = None,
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


def _spy_trailing_vol(spy_closes: Sequence[tuple[dt.datetime, Decimal]],
                      d: dt.date, window: int) -> float | None:
    by_date = {ts.date(): c for ts, c in spy_closes}
    dates = [x for x in sorted(by_date) if x <= d]
    if len(dates) < window + 1:
        return None
    window_closes = [float(by_date[x]) for x in dates[-(window + 1):]]
    rets = [math.log(b / a) for a, b in zip(window_closes, window_closes[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def run_weighted_buy_hold(eng: BacktestEngine, *,
                          weights: Mapping[str, Decimal],
                          record: CurveRecorder) -> dict[str, object]:
    """Generalized B1: all-in at the first jointly markable stamp with
    fixed per-symbol weights (50/50, 60/40, 70/30 core sleeves)."""
    bought = False
    for ts in eng.timeline:
        eng.run_to(ts)
        if not bought:
            marks = eng.mark_prices(ts)
            if all(s in marks for s in weights):
                cash = eng.account.cash_available
                for symbol, weight in sorted(weights.items()):
                    side = (cash * weight * SIZING_BUFFER).quantize(
                        Decimal("0.01"))
                    qty = max_affordable_qty(side, marks[symbol], eng.cost)
                    if qty > 0:
                        eng.submit(decision_at=ts, symbol=symbol,
                                   side="buy", qty=Decimal(qty))
                bought = True
        else:
            record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"bought": bought}


def run_core_satellite(eng: BacktestEngine, *,
                       core_weights: Mapping[str, Decimal],
                       core_fraction: Decimal,
                       satellite_symbol: str,
                       record: CurveRecorder,
                       spy_closes: Sequence[tuple[dt.datetime, Decimal]],
                       vol_threshold: float = SAT_VOL_THRESHOLD,
                       vol_window: int = 20) -> dict[str, object]:
    """Core sleeve = weighted buy&hold of core_fraction; satellite sleeve
    = the remainder in ``satellite_symbol``, held while trailing 20d SPY
    vol is at/below the FIXED causal threshold, else cash (T+2
    settlement respected via cash_available). One declared rule, one
    run — the R3 core-satellite candidate."""
    bought_core = False
    core_spy_baseline: Decimal | None = None
    satellite_qty = Decimal("0")       # CONFIRMED satellite shares only
    satellite_entry_pending = False    # buy submitted, fill not yet confirmed
    satellite_exit_pending = False     # sell submitted, fill not yet confirmed
    for ts in eng.timeline:
        eng.run_to(ts)
        pos_spy = eng.account.positions.get(satellite_symbol, Decimal("0"))
        if not bought_core:
            marks = eng.mark_prices(ts)
            if all(s in marks for s in core_weights):
                cash = eng.account.cash_available
                for symbol, weight in sorted(core_weights.items()):
                    side = (cash * core_fraction * weight * SIZING_BUFFER) \
                        .quantize(Decimal("0.01"))
                    qty = max_affordable_qty(side, marks[symbol], eng.cost)
                    if qty > 0:
                        eng.submit(decision_at=ts, symbol=symbol,
                                   side="buy", qty=Decimal(qty))
                bought_core = True
        else:
            # R4 T1.1 fix: the satellite lot is ISOLATED from the core by
            # tracking the CONFIRMED position delta over the core baseline.
            # The core baseline is captured once the core fills are
            # observable (position first nonzero); the satellite lot exists
            # only as the confirmed delta above it — rejections confirm
            # nothing (retry while the condition holds), partial fills
            # confirm partially, and the exit sells ONLY the confirmed
            # satellite shares, never the account-level symbol position.
            if core_spy_baseline is None and pos_spy > 0:
                core_spy_baseline = pos_spy
            if core_spy_baseline is not None:
                confirmed = pos_spy - core_spy_baseline
                if confirmed <= 0:
                    confirmed = Decimal("0")
                vol = _spy_trailing_vol(spy_closes, ts.date(), vol_window)
                marks = eng.mark_prices(ts)
                price = marks.get(satellite_symbol)
                if satellite_exit_pending and confirmed <= 0:
                    satellite_exit_pending = False   # exit fill confirmed
                    satellite_qty = Decimal("0")
                if satellite_entry_pending and confirmed > 0:
                    satellite_qty = confirmed        # entry fill confirmed
                    satellite_entry_pending = False
                if satellite_qty == 0 and not satellite_entry_pending \
                        and not satellite_exit_pending:
                    # flat: (re-)enter while trailing vol is calm
                    if vol is not None and vol <= vol_threshold \
                            and price is not None:
                        equity = eng.account.equity(marks)
                        sleeve = equity * (Decimal("1") - core_fraction) \
                            * SIZING_BUFFER
                        qty = max_affordable_qty(
                            min(eng.account.cash_available,
                                sleeve).quantize(Decimal("0.01")),
                            price, eng.cost)
                        if qty > 0:
                            eng.submit(decision_at=ts,
                                       symbol=satellite_symbol,
                                       side="buy", qty=Decimal(qty))
                            satellite_entry_pending = True
                elif satellite_qty > 0 and not satellite_exit_pending:
                    # invested: exit while trailing vol is stressed —
                    # sell ONLY the confirmed satellite shares
                    if vol is not None and vol > vol_threshold:
                        eng.submit(decision_at=ts,
                                   symbol=satellite_symbol,
                                   side="sell", qty=satellite_qty)
                        satellite_exit_pending = True
            record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"satellite_open_at_end": satellite_qty > 0,
            "satellite_confirmed_qty_at_end": str(satellite_qty)}


def run_long_trend(eng: BacktestEngine, *, symbol: str, ma_n: int = 200,
                   record: CurveRecorder,
                   ) -> dict[str, object]:
    """Long-term trend candidate: full-notional in ``symbol`` while its
    close > MA(ma_n), else cash; trades only on state changes (low
    turnover by construction)."""
    held = False
    for ts in eng.timeline:
        eng.run_to(ts)
        closes = [b.close for b in eng.available_closes(symbol, ts)]
        if len(closes) < ma_n:
            record.stamp(ts)
            continue
        ma = sum(closes[-ma_n:], Decimal("0")) / ma_n
        above = closes[-1] > ma
        marks = eng.mark_prices(ts)
        price = marks.get(symbol)
        held_qty = eng.account.positions.get(symbol, Decimal("0"))
        if above and not held and price is not None:
            qty = max_affordable_qty(eng.account.cash_available, price,
                                     eng.cost)
            if qty > 0:
                eng.submit(decision_at=ts, symbol=symbol, side="buy",
                           qty=Decimal(qty))
                held = True
        elif not above and held and held_qty > 0:
            eng.submit(decision_at=ts, symbol=symbol, side="sell",
                       qty=held_qty)
            held = False
        record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"held_at_end": held}


def run_vol_target(eng: BacktestEngine, *, symbol: str,
                   target_vol: float = 0.10, vol_window: int = 20,
                   rebalance_gap: Decimal = Decimal("0.10"),
                   record: CurveRecorder,
                   spy_closes: Sequence[tuple[dt.datetime, Decimal]],
                   ) -> dict[str, object]:
    """Volatility-target candidate: exposure = min(1, target/vol20);
    rebalanced only when |target - current| exceeds the gap (low
    turnover); current exposure read from the account truth."""
    last_weight = Decimal("0")
    last_rebalance: dt.date | None = None
    for ts in eng.timeline:
        eng.run_to(ts)
        vol = _spy_trailing_vol(spy_closes, ts.date(), vol_window)
        marks = eng.mark_prices(ts)
        price = marks.get(symbol)
        if vol is None or price is None:
            record.stamp(ts)
            continue
        target = Decimal(str(min(1.0, target_vol / vol)))
        held_qty = eng.account.positions.get(symbol, Decimal("0"))
        equity = eng.account.equity(marks)
        current = (held_qty * price / equity) if equity > 0 else Decimal("0")
        week_passed = (last_rebalance is None
                       or (ts.date() - last_rebalance).days >= 5)
        if week_passed and abs(target - current) >= rebalance_gap:
            if target > current:
                add_notional = (target - current) * equity * SIZING_BUFFER
                qty = max_affordable_qty(
                    min(eng.account.cash_available,
                        add_notional).quantize(Decimal("0.01")),
                    price, eng.cost)
                if qty > 0:
                    eng.submit(decision_at=ts, symbol=symbol, side="buy",
                               qty=Decimal(qty))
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
    record.stamp(eng.timeline[-1])
    return {"last_target_weight": str(last_weight)}
