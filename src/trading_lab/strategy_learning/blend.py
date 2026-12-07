"""Learning-blend construction (R6 B线): a registered learning version's
STRATEGY weights -> the day's tradable blend.

The library strategies are defined over symbols (B1 50/50 SPY/QQQ,
long_trend_200 in/out of SPY by its 200-day mean, vol_target_10 scaling
SPY by 10%/realized-vol). This module turns a version's weights over
that library into per-symbol blend exposures, wraps them in the same
``DecisionOutput`` pattern the R5 shadow accounts use (so the blend can
be applied through the ordinary DailyWorkflow machinery), and provides
the causal application stream (each date blended with the weights of
the version active on it — strictly trailing, replay semantics).

Honesty rules (repo discipline §7): every input that cannot be decided
from PIT data (missing SPY/QQQ marks, insufficient history for the
MA-200 leg, unknown strategy names) is REFUSED with an explicit error —
a blend target is never invented. Stream dates before the first
registered version are skipped (no version was active — nothing is
fabricated for them).
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from typing import Mapping, Sequence

from trading_lab.business.types import DecisionOutput
from trading_lab.contracts import AllocationItem, TargetPortfolio
from trading_lab.strategy_learning.rebalance import WEIGHT_QUANTUM

__all__ = [
    "LEARNING_BLEND_ID", "TREND_MA_DAYS", "VOL_TARGET", "VOL_WINDOW",
    "SAT_VOL_THRESHOLD", "RISK_BUDGET_ID",
    "trailing_vol", "strategy_exposure", "blend_exposures",
    "build_blend_decision", "latest_version", "active_version_for",
    "causal_blend_stream", "blend_stream_window",
]

LEARNING_BLEND_ID = "learning_blend"
#: the long-trend leg's mean window (research.py run_long_trend default)
TREND_MA_DAYS = 200
#: the vol-target leg's annualized target (research.py run_vol_target)
VOL_TARGET = 0.10
#: trailing vol window (research.py / shadow.py)
VOL_WINDOW = 20
#: the satellite gate threshold (shadow.py core_satellite_70_30)
SAT_VOL_THRESHOLD = 0.25
#: same inert risk-budget label the R5 shadow accounts carry; the mock
#: execution path submits TradeIntents, so this never crosses the
#: SchemaGate's portfolio admission check (see business/shadow.py)
RISK_BUDGET_ID = "MOCK-RISK"


def trailing_vol(closes: Sequence[Decimal], window: int = VOL_WINDOW,
                 ) -> float | None:
    """Annualized volatility of the trailing ``window`` log returns.
    None when fewer than ``window + 1`` closes exist. Byte-equivalent
    with ``business/shadow.py``'s ``_trailing_vol`` (kept intentionally
    identical — it is the preregistered vol basis; changing one means
    changing both)."""
    if len(closes) < window + 1:
        return None
    rets = [math.log(float(b) / float(a))
            for a, b in zip(closes, closes[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def strategy_exposure(name: str, *, spy_closes: Sequence[Decimal],
                      marks: Mapping[str, Decimal],
                      ) -> dict[str, Decimal]:
    """ONE library strategy's CURRENT target exposure, computed with the
    same rules its research driver uses (research.py). Raises
    ValueError (fail closed) for unknown names, missing marks, or
    history too short to decide the leg."""
    if "SPY" not in marks or "QQQ" not in marks:
        raise ValueError("BLEND_REFUSED:SPY/QQQ marks required")
    closes = list(spy_closes)
    if name == "B1_buy_hold_50_50":
        return {"SPY": Decimal("0.5"), "QQQ": Decimal("0.5")}
    if name == "long_trend_200":
        if len(closes) < TREND_MA_DAYS:
            raise ValueError(
                f"BLEND_REFUSED:long_trend_200 needs {TREND_MA_DAYS} PIT "
                f"SPY closes, got {len(closes)} (fail closed)")
        ma = sum(closes[-TREND_MA_DAYS:], Decimal("0")) / TREND_MA_DAYS
        return {"SPY": Decimal("1")} if closes[-1] > ma else {}
    if name == "vol_target_10":
        vol = trailing_vol(closes, VOL_WINDOW)
        if vol is None or vol <= 0:
            raise ValueError(
                "BLEND_REFUSED:vol_target_10 trailing vol unavailable "
                f"({len(closes)} closes; fail closed)")
        expo = min(Decimal("1"), Decimal(str(round(VOL_TARGET / vol, 4))))
        return {"SPY": expo}
    raise ValueError(f"BLEND_REFUSED:unknown strategy {name!r} — a "
                     "registered version carries weights outside the "
                     "preregistered candidates library")


def blend_exposures(weights: Mapping[str, float], *,
                    spy_closes: Sequence[Decimal],
                    marks: Mapping[str, Decimal]) -> dict[str, Decimal]:
    """Strategy weights -> per-symbol blend exposures (weighted sum of
    each strategy's current exposure; residual weight stays cash)."""
    if not weights:
        raise ValueError("BLEND_REFUSED:empty weights — no version to "
                         "blend (fail closed)")
    total: dict[str, Decimal] = {}
    for name, weight in weights.items():
        w = Decimal(str(weight))
        if w < 0:
            raise ValueError(f"BLEND_REFUSED:negative weight for {name!r}")
        for symbol, exposure in strategy_exposure(
                name, spy_closes=spy_closes, marks=marks).items():
            total[symbol] = total.get(symbol, Decimal("0")) + w * exposure
    return total


def build_blend_decision(
    weights: Mapping[str, float], *, version: str,
    marks: Mapping[str, Decimal],
    spy_closes: Sequence[Decimal],
    asof: dt.datetime,
    applied_weights: Mapping[str, Decimal] | None = None,
    source: str | None = None,
) -> DecisionOutput:
    """The day's learning-blend decision (the R5 shadow DecisionOutput
    pattern, ``strategy_id=learning_blend``).

    ``weights`` are the REGISTERED strategy weights of ``version`` —
    they set the exposures and are always disclosed in the rationale.
    ``applied_weights`` (symbol -> weight) overrides the tradable legs
    when the caller has already applied a preregistered rule on top of
    the pure blend (e.g. rebalance.band_rebalance_target); the residual
    weight is cash and a negative residual (leverage) is refused.
    """
    exposures = blend_exposures(weights, spy_closes=spy_closes,
                                marks=marks)
    legs = dict(applied_weights) if applied_weights is not None \
        else dict(exposures)
    # the engine's weight quantum (rebalance.py contract): legs must be
    # 1e-8 multiples so the pending freeze -> next-open rebuild keeps
    # allocation + cash summing to EXACTLY 1 (2026-12-07 production
    # failure: sub-quantum legs let the rebuild's cash rounding push the
    # sum to 1.000000004, refused by TargetPortfolio)
    legs = {s: w.quantize(WEIGHT_QUANTUM) for s, w in legs.items()}
    alloc = tuple(AllocationItem(symbol=s, weight=w)
                  for s, w in sorted(legs.items()) if w > 0)
    invested = sum((a.weight for a in alloc), Decimal("0"))
    cash = Decimal("1") - invested
    if cash < 0:
        raise ValueError(
            f"BLEND_REFUSED:applied weights imply leverage (invested "
            f"{invested} > 1) — refusing the target (fail closed)")
    target = TargetPortfolio(
        account_id=f"SHADOW-{LEARNING_BLEND_ID}",
        allocation=alloc, cash_weight=cash,
        risk_budget_id=RISK_BUDGET_ID, timestamp=asof)
    from trading_lab.security.canonical import canonical_digest
    dh = canonical_digest({
        "strategy": LEARNING_BLEND_ID, "asof": asof.isoformat(),
        "version": version, "alloc": sorted(legs.items())})
    weights_note = {k: round(float(v), 6)
                    for k, v in sorted(weights.items())}
    legs_note = {k: str(v) for k, v in sorted(legs.items())}
    rationale = (
        f"[learning_blend] version={version} "
        f"source={source if source else 'unspecified'} "
        f"weights={weights_note} target={legs_note}")
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id=LEARNING_BLEND_ID,
        target=target, no_trade_reasons=(), candidate_scores={},
        rationale=rationale, decision_hash=dh)


# ---------------------------------------------------------------------------
# version application (causal — replay semantics)
# ---------------------------------------------------------------------------


def latest_version(versions: Sequence[Mapping]) -> Mapping | None:
    """The newest registered version (max ``train_end``; the later
    entry wins a tie). None when the register is empty."""
    best: Mapping | None = None
    best_key: tuple[dt.date, int] | None = None
    for index, entry in enumerate(versions):
        key = (dt.date.fromisoformat(str(entry["train_end"])), index)
        if best_key is None or key > best_key:
            best, best_key = entry, key
    return best


def active_version_for(versions: Sequence[Mapping], date: dt.date,
                       ) -> Mapping | None:
    """The version whose weights are ACTIVE on ``date`` under the causal
    replay semantics: the latest version with ``train_end`` strictly
    BEFORE the date. None before the first version exists."""
    active: Mapping | None = None
    best_key: tuple[dt.date, int] | None = None
    for index, entry in enumerate(versions):
        train_end = dt.date.fromisoformat(str(entry["train_end"]))
        if train_end < date:
            key = (train_end, index)
            if best_key is None or key > best_key:
                active, best_key = entry, key
    return active


def causal_blend_stream(
    streams: Mapping[str, Sequence[tuple[dt.date, float]]],
    versions: Sequence[Mapping],
) -> list[tuple[dt.date, float]]:
    """The learned blend's daily log-return stream: every date blended
    with the weights of the version active on it (replay semantics).
    Dates before the first version are skipped — nothing is fabricated
    for the period no learned weights existed."""
    by_symbol: dict[str, dict[dt.date, float]] = {
        name: dict(stream) for name, stream in streams.items()}
    dates = sorted({d for stream in streams.values() for d, _ in stream})
    out: list[tuple[dt.date, float]] = []
    for date in dates:
        version = active_version_for(versions, date)
        if version is None:
            continue
        ret = sum(float(weight) * by_symbol[name].get(date, 0.0)
                  for name, weight in dict(version["weights"]).items())
        out.append((date, ret))
    return out


def blend_stream_window(
    streams: Mapping[str, Sequence[tuple[dt.date, float]]],
    weights: Mapping[str, float], *,
    after: dt.date, upto: dt.date,
) -> list[tuple[dt.date, float]]:
    """The blend's daily log returns over the HALF-OPEN period
    ``(after, upto]`` under FIXED weights — one version's application
    period (the degradation watchdog's input shape)."""
    by_symbol: dict[str, dict[dt.date, float]] = {
        name: dict(stream) for name, stream in streams.items()}
    dates = sorted({d for stream in streams.values() for d, _ in stream})
    return [(date, sum(float(weight) * by_symbol[name].get(date, 0.0)
                       for name, weight in weights.items()))
            for date in dates if after < date <= upto]
