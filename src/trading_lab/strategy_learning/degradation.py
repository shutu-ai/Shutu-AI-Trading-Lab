"""Strategy degradation detection (R6 B线): the preregistered watchdog
rules over a version's APPLICATION-period daily return stream, compared
with the previous version's application-period stream.

Preregistered rules (declared here, before any live application):

1. ``NEGATIVE_SHARPE_STREAK`` — the trailing
   ``SHARPE_WINDOW_DAYS``-day Sharpe ratio of the applied stream stays
   strictly negative for at least ``NEGATIVE_SHARPE_STREAK_DAYS``
   consecutive trading days.
2. ``DRAWDOWN_EXCEEDS_PREVIOUS`` — the applied stream's maximum
   drawdown exceeds ``DRAWDOWN_MULTIPLE`` times the previous version's
   application-period maximum drawdown.

Honesty (repo discipline §7): a rule that cannot be evaluated (no
previous version baseline yet, applied stream too short to form the
required number of rolling evaluations) is NEVER silently treated as
passed — it is recorded in ``details.rules_not_evaluable``. The verdict
is the preregistered two-state vocabulary (``OK`` | ``DEGRADED``);
detection never fabricates a degradation the data does not show.

Input streams are daily log returns ``[(date, r), ...]`` — the same
shape the learning pipeline produces
(``scripts/run_c_learning_replay.py:curve_daily_returns``).
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Sequence

__all__ = [
    "STATUS_OK", "STATUS_DEGRADED", "SHARPE_WINDOW_DAYS",
    "NEGATIVE_SHARPE_STREAK_DAYS", "DRAWDOWN_MULTIPLE",
    "TRADING_DAYS_PER_YEAR", "rolling_sharpe", "max_drawdown",
    "evaluate_degradation",
]

STATUS_OK = "OK"
STATUS_DEGRADED = "DEGRADED"
#: trailing window of the rolling Sharpe evaluation (trading days)
SHARPE_WINDOW_DAYS = 20
#: consecutive negative-Sharpe trading days that fire the rule
NEGATIVE_SHARPE_STREAK_DAYS = 20
#: applied drawdown must exceed this multiple of the previous version's
#: application-period drawdown to fire
DRAWDOWN_MULTIPLE = 1.5
TRADING_DAYS_PER_YEAR = 252

Stream = Sequence[tuple[dt.date, float]]


def _normalize_stream(stream: Stream, field: str
                      ) -> list[tuple[dt.date, float]]:
    out: list[tuple[dt.date, float]] = []
    for item in stream:
        try:
            day, ret = item
            out.append((day, float(ret)))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{field} must be (date, return) pairs: {item!r}") from exc
    return out


def rolling_sharpe(
    stream: Stream, window: int = SHARPE_WINDOW_DAYS,
) -> list[tuple[dt.date, float]]:
    """Per-day Sharpe of the trailing ``window`` returns (sample std,
    annualized; the annualization factor does not change the sign).
    A zero-dispersion window with a nonzero mean is an infinite Sharpe
    of the mean's sign; an all-zero window is 0 (undefined — honestly
    not negative)."""
    if window < 2:
        raise ValueError(f"sharpe window must be >= 2, got {window}")
    rets = _normalize_stream(stream, "stream")
    out: list[tuple[dt.date, float]] = []
    for i in range(window - 1, len(rets)):
        w = [r for _, r in rets[i - window + 1: i + 1]]
        n = len(w)
        mean = sum(w) / n
        var = sum((r - mean) ** 2 for r in w) / (n - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = mean / std * math.sqrt(TRADING_DAYS_PER_YEAR)
        elif mean > 0:
            sharpe = math.inf
        elif mean < 0:
            sharpe = -math.inf
        else:
            sharpe = 0.0
        out.append((rets[i][0], sharpe))
    return out


def max_drawdown(stream: Stream) -> float | None:
    """Maximum peak-to-trough drawdown fraction of the cumulative-log
    equity ``exp(sum(r))``. None for an empty stream."""
    cum = peak = dd = 0.0
    seen = False
    for _, r in _normalize_stream(stream, "stream"):
        seen = True
        cum += r
        peak = max(peak, cum)
        dd = max(dd, 1.0 - math.exp(cum - peak))
    return dd if seen else None


def evaluate_degradation(
    applied_returns: Stream,
    previous_applied_returns: Stream | None = None,
    *,
    sharpe_window: int = SHARPE_WINDOW_DAYS,
    streak_days: int = NEGATIVE_SHARPE_STREAK_DAYS,
    drawdown_multiple: float = DRAWDOWN_MULTIPLE,
) -> dict[str, object]:
    """Apply the preregistered rules to one version's application-period
    stream against the previous version's application-period stream.

    Returns ``{"status": "OK"|"DEGRADED", "reasons": [...], "details":
    {...}}``. ``reasons`` is non-empty exactly when ``status`` is
    DEGRADED; ``details.rules_not_evaluable`` records every rule that
    could not be judged (missing baseline, insufficient data) — an
    un-evaluable rule never silently counts as passed.
    """
    applied = _normalize_stream(applied_returns, "applied_returns")
    if not applied:
        raise ValueError("empty applied stream — nothing to evaluate "
                         "(fail fast; never guess)")
    if streak_days < 1:
        raise ValueError(f"streak_days must be >= 1, got {streak_days}")

    reasons: list[str] = []
    not_evaluable: list[str] = []

    # rule 1: negative rolling-Sharpe streak
    points = rolling_sharpe(applied, sharpe_window)
    streak = best_streak = 0
    for _, sharpe in points:
        streak = streak + 1 if sharpe < 0 else 0
        best_streak = max(best_streak, streak)
    if len(points) < streak_days:
        not_evaluable.append(
            "NEGATIVE_SHARPE_STREAK:insufficient applied data "
            f"({len(applied)}d; needs window+streak-1 = "
            f"{sharpe_window + streak_days - 1}d for a full judgement)")
    elif best_streak >= streak_days:
        reasons.append(
            f"NEGATIVE_SHARPE_STREAK:rolling {sharpe_window}d Sharpe < 0 "
            f"for {best_streak} consecutive trading days "
            f"(>= {streak_days})")

    # rule 2: applied drawdown vs the previous version's applied drawdown
    applied_dd = max_drawdown(applied) or 0.0
    prev_dd = (max_drawdown(previous_applied_returns)
               if previous_applied_returns is not None else None)
    drawdown_evaluated = prev_dd is not None
    if not drawdown_evaluated:
        not_evaluable.append(
            "DRAWDOWN_EXCEEDS_PREVIOUS:no previous version "
            "application-period stream recorded (first version — the "
            "comparison baseline does not exist yet)")
    else:
        threshold = drawdown_multiple * prev_dd
        if applied_dd > threshold:
            reasons.append(
                "DRAWDOWN_EXCEEDS_PREVIOUS:applied max drawdown "
                f"{applied_dd:.4%} > {drawdown_multiple}x previous "
                f"{prev_dd:.4%} = {threshold:.4%}")

    return {
        "status": STATUS_DEGRADED if reasons else STATUS_OK,
        "reasons": reasons,
        "details": {
            "applied_days": len(applied),
            "applied_window": [applied[0][0].isoformat(),
                               applied[-1][0].isoformat()],
            "sharpe_window_days": sharpe_window,
            "max_negative_sharpe_streak_days": best_streak,
            "streak_threshold_days": streak_days,
            "applied_max_drawdown_pct": round(applied_dd * 100, 4),
            "previous_max_drawdown_pct": (None if prev_dd is None
                                          else round(prev_dd * 100, 4)),
            "drawdown_threshold_pct": (None if prev_dd is None else
                                       round(drawdown_multiple * prev_dd
                                             * 100, 4)),
            "drawdown_rule_evaluated": drawdown_evaluated,
            "rules_not_evaluable": not_evaluable,
        },
    }
