"""Seven-dimension research quality metrics (2026-12-13 directive §4).

Preregistered, PURE (no IO, no engine), honest zero-denominators — a
metric that cannot be computed from the inputs is ``None`` /
``INCONCLUSIVE``, never fabricated. REPORTING ONLY: none of these
values enter the three-valued verdict inputs (``validate.evaluate_verdict``
is untouched); the scope label on every report is HIST-EXP-UNVERIFIED.

Regime bucketing deliberately mirrors ``business.research.regime_buckets``
(full-window vol tertiles — DESCRIPTIVE, look-ahead by construction and
disclosed); the two stay separate because that function returns per-
bucket aggregate metrics over engine curves while this module maps
single days to buckets for arbitrary callers. One method, two shapes.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from typing import Mapping, Sequence

__all__ = [
    "FAMILY_BONFERRONI", "MIN_MONTHS_FOR_SIGN_TEST", "MIN_TRADES",
    "TRADE_WINDOW_DAYS", "ai_incremental", "cost_sensitivity",
    "max_drawdown_pct", "paired_months", "regime_stability",
    "risk_adjusted_summary", "seven_dimension_report",
    "trade_sample_stats", "vol_regime_by_day",
]

#: the fixed family size the exploratory sign test corrects for — every
#: flagged month test in this module pays the same ×20 multiplicity cost
FAMILY_BONFERRONI = 20
MIN_MONTHS_FOR_SIGN_TEST = 12
MIN_TRADES = 30
TRADE_WINDOW_DAYS = 400

HIST_EXP_LABEL = "HIST-EXP-UNVERIFIED"


def max_drawdown_pct(daily_log_returns: Sequence[float]) -> float | None:
    """Max peak-to-trough drawdown (%) reconstructed from adjacent daily
    log returns (equity starts at 1). Empty/insufficient -> None."""
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    seen = 0
    for r in daily_log_returns:
        if not math.isfinite(r):
            return None
        equity *= math.exp(r)
        if equity <= 0:
            return None
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak)
        seen += 1
    return max_dd * 100.0 if seen else None


def risk_adjusted_summary(
        daily: Sequence[tuple[dt.date, float]]) -> dict[str, float | None]:
    """Sharpe (annualized), annualized vol, cumulative return. Zero
    dispersion or an empty window -> None, never a fabricated ratio."""
    if not daily:
        return {"sharpe": None, "annualized_vol": None,
                "cumulative_return_pct": None, "n_days": 0}
    rets = [r for _, r in daily]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1) \
        if len(rets) > 1 else 0.0
    std = math.sqrt(var)
    cumulative = math.exp(sum(rets)) - 1.0
    return {
        "sharpe": (mean / std * math.sqrt(252.0)) if std > 0 else None,
        "annualized_vol": std * math.sqrt(252.0) if std > 0 else None,
        "cumulative_return_pct": cumulative * 100.0,
        "n_days": len(rets),
    }


def vol_regime_by_day(
        spy_closes: Sequence[tuple[dt.date, Decimal]],
        vol_window: int = 20) -> dict[dt.date, str]:
    """Day -> volatility-regime bucket (LOW_VOL/MID_VOL/HIGH_VOL/UNKNOWN).

    Full-window tertiles of the trailing ``vol_window`` annualized vol —
    the DESCRIPTIVE regime_buckets method (disclosed look-ahead; never a
    tradable rule). Days inside the vol warmup are UNKNOWN."""
    closes_by_date = {d: c for d, c in spy_closes}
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
    if len(known) < 3:
        return {d: "UNKNOWN" for d in dates}
    t1 = known[int(len(known) * 1 / 3)]
    t2 = known[int(len(known) * 2 / 3)]
    out: dict[dt.date, str] = {}
    for d in dates:
        v = vols[d]
        out[d] = "UNKNOWN" if v is None else (
            "LOW_VOL" if v <= t1 else "MID_VOL" if v <= t2 else "HIGH_VOL")
    return out


def regime_stability(
        daily: Sequence[tuple[dt.date, float]],
        regime_by_day: Mapping[dt.date, str]) -> dict[str, dict[str, float | None]]:
    """Per-regime mean daily return and Sharpe. A bucket with fewer than
    two observations reports None — never a one-day 'stability' claim."""
    buckets: dict[str, list[float]] = defaultdict(list)
    for d, r in daily:
        buckets[regime_by_day.get(d, "UNKNOWN")].append(r)
    out: dict[str, dict[str, float | None]] = {}
    for label in ("LOW_VOL", "MID_VOL", "HIGH_VOL", "UNKNOWN"):
        rets = buckets.get(label, [])
        if len(rets) < 2:
            out[label] = {"n_days": len(rets), "mean_daily_return": None,
                          "sharpe": None}
            continue
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        out[label] = {
            "n_days": len(rets),
            "mean_daily_return": mean,
            "sharpe": (mean / std * math.sqrt(252.0)) if std > 0 else None,
        }
    return out


def cost_sensitivity(
        total_return_by_level: Mapping[int, float]) -> dict[str, float | None]:
    """Return decay across the preregistered cost multipliers plus a
    monotonicity flag (returns should fall as costs rise)."""
    x1 = total_return_by_level.get(1)
    x3 = total_return_by_level.get(3)
    levels = sorted(total_return_by_level)
    values = [total_return_by_level[k] for k in levels]
    monotonic = all(values[i] >= values[i + 1]
                    for i in range(len(values) - 1))
    return {
        "x1_total_return_pct": x1,
        "x3_total_return_pct": x3,
        "decay_ratio_x3_over_x1": (x3 / x1) if x1 is not None and x3 is not None
        and x1 != 0 else None,
        "monotonic": monotonic if len(values) >= 2 else None,
    }


def trade_sample_stats(trade_returns: Sequence[float]) -> dict[str, object]:
    """Sample-size, win rate and mean per-trade return. Below
    ``MIN_TRADES`` the sample is flagged insufficient — no significance
    is claimed from a handful of fills."""
    n = len(trade_returns)
    wins = sum(1 for r in trade_returns if r > 0)
    mean = sum(trade_returns) / n if n else None
    return {
        "n_trades": n,
        "win_rate": (wins / n) if n else None,
        "mean_trade_return": mean,
        "insufficient": n < MIN_TRADES,
    }


def paired_months(candidate: Mapping[dt.date, float],
                  benchmark: Mapping[dt.date, float]) -> dict[str, object]:
    """Exploratory one-sided sign test on paired calendar-month return
    differences, Bonferroni-corrected across the fixed family. Moved here
    verbatim from scripts/replay_research_cash.py (single implementation;
    the replay script imports this)."""
    unknown: dict[str, object] = {"status": "INCONCLUSIVE",
                                  "adjusted_p": None}
    if not candidate or candidate.keys() != benchmark.keys():
        return unknown
    months: dict[str, float] = defaultdict(float)
    for day in sorted(candidate):
        delta = candidate[day] - benchmark[day]
        if not math.isfinite(delta):
            return unknown
        months[day.strftime("%Y-%m")] += delta
    wins = sum(1 for d in months.values() if d > 0)
    n = sum(1 for d in months.values() if d != 0)
    if n < MIN_MONTHS_FOR_SIGN_TEST:
        return {**unknown, "wins": wins, "months": n}
    upper = sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n
    p = min(1.0, upper * FAMILY_BONFERRONI)
    return {"wins": wins, "months": n, "raw_p": upper, "adjusted_p": p,
            "status": "FLAG" if p <= 0.05 else "NO_FLAG"}


def ai_incremental(candidate_daily: Mapping[dt.date, float],
                   control_daily: Mapping[dt.date, float] | None,
                   ) -> dict[str, object]:
    """Dimension 7: the candidate's paired-month edge over the no-AI
    control stream. Missing/mismatched control -> INCONCLUSIVE (the
    honest 'no denominator' answer)."""
    if not control_daily:
        return {"status": "INCONCLUSIVE", "adjusted_p": None,
                "reason": "NO_CONTROL_STREAM: control_daily missing or empty"}
    return paired_months(candidate_daily, control_daily)


def seven_dimension_report(
        *, daily_by_level: Mapping[int, Mapping[dt.date, float]],
        total_return_by_level: Mapping[int, float],
        same_symbol_buy_hold_total_return_pct: float | None,
        b1_5050_total_return_pct: float | None,
        spy_closes: Sequence[tuple[dt.date, Decimal]],
        trade_returns: Sequence[float],
        control_daily: Mapping[dt.date, float] | None = None,
        factor_name: str = "") -> dict[str, object]:
    """Assemble the seven preregistered quality dimensions. Reporting
    only — the verdict inputs stay exactly the three-value gate's."""
    daily_x1 = dict(daily_by_level.get(1, {}))
    daily_x3 = dict(daily_by_level.get(3, {}))
    risk_adj = risk_adjusted_summary(sorted(daily_x1.items()))
    regime_map = vol_regime_by_day(spy_closes)
    candidate_x1 = total_return_by_level.get(1)
    buy_hold = {
        "candidate_x1_total_return_pct": candidate_x1,
        "same_symbol_buy_hold_pct": same_symbol_buy_hold_total_return_pct,
        "b1_5050_pct": b1_5050_total_return_pct,
        "beats_same_symbol_buy_hold": (
            None if candidate_x1 is None
            or same_symbol_buy_hold_total_return_pct is None
            else candidate_x1 > same_symbol_buy_hold_total_return_pct),
    }
    # dimension 2: same TOTAL-risk comparison — the equal-capital,
    # equal-cost engine basis IS the exposure match; report the x3
    # (3x cost) return as the stress sibling of x1
    risk_matched = {
        "x1_total_return_pct": candidate_x1,
        "x3_total_return_pct": total_return_by_level.get(3),
        "note": ("equal initial capital and equal engine cost basis; "
                 "risk matched by construction of the equal-basis "
                 "contract, cost stress shown alongside"),
    }
    return {
        "factor_name": factor_name,
        "scope": HIST_EXP_LABEL,
        "dimensions": {
            "buy_hold_comparison": buy_hold,
            "risk_matched_comparison": risk_matched,
            "drawdown_and_risk_adjusted": {
                "max_drawdown_pct": max_drawdown_pct(list(daily_x1.values())),
                **risk_adj,
            },
            "regime_stability": regime_stability(
                sorted(daily_x1.items()), regime_map),
            "cost_sensitivity": cost_sensitivity(total_return_by_level),
            "trade_sample_significance": {
                "paired_months_x1_vs_same_symbol": None,
                **trade_sample_stats(list(trade_returns)),
            },
            "ai_incremental_value": ai_incremental(daily_x1, control_daily),
        },
        "note": "REPORTING ONLY — these dimensions never enter verdict inputs",
    }
