"""Minute-bar aggregation with source traceability (A线 A3, offline).

1m → 5/15/30/60m roll-up over ADMITTED bars. Completeness over
fabrication: a bucket is emitted ONLY when every constituent 1m slot of
the bucket window is present — a 3-of-5 bucket emits nothing and names
its two missing minutes exactly. Every emitted bucket carries the exact
source bar keys and their content digest, so any aggregate is traceable
to the raw bars that built it. Bars must be a single asset and share the
1m interval; everything else refuses.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import (
    BarSemanticsError,
    INTERVAL_DURATION,
    bar_close_utc,
    bar_key_of,
)
from trading_lab.security.canonical import canonical_digest

__all__ = ["AggregatedBar", "CompletenessReport", "aggregate", "completeness"]

_AGGREGABLE = ("5m", "15m", "30m", "60m")


@dataclass(frozen=True)
class AggregatedBar:
    bar: MarketBar
    source_bar_keys: tuple[str, ...]
    source_digest: str


@dataclass(frozen=True)
class CompletenessReport:
    expected_slots: int
    present_slots: int
    missing_keys: tuple[str, ...]


def _ts_of(bars: tuple[MarketBar, ...], what: str) -> dt.datetime:
    """All bars share one ts convention; validate and return the window
    floor used for bucketing."""
    intervals = {b.interval for b in bars}
    if intervals != {"1m"}:
        raise BarSemanticsError(
            f"UNSUPPORTED_INTERVAL: aggregation consumes 1m bars only, "
            f"got {sorted(intervals)}")
    assets = {b.asset_id for b in bars}
    if len(assets) > 1:
        raise BarSemanticsError(
            f"MIXED_ASSETS: aggregation is single-asset, got {sorted(assets)}")
    if any(b.ts_available_utc < bar_close_utc(b) for b in bars):
        # premature = claims availability BEFORE its own minute ended
        raise BarSemanticsError(
            "PREMATURE_BAR: aggregation refuses bars that were never "
            "admissible (premature completeness)")
    del what
    return bars[0].ts_event_utc if bars else None


def aggregate(bars: tuple[MarketBar, ...], *,
              to_interval: str) -> tuple[AggregatedBar, ...]:
    if to_interval not in _AGGREGABLE:
        raise BarSemanticsError(
            f"UNSUPPORTED_INTERVAL: {to_interval!r} not in {list(_AGGREGABLE)}")
    if not bars:
        return ()
    _ts_of(bars, "aggregate")
    step = INTERVAL_DURATION[to_interval]
    buckets: dict[dt.datetime, list[MarketBar]] = {}
    for bar in bars:
        floor = bar.ts_event_utc.replace(
            minute=(bar.ts_event_utc.minute // (step // dt.timedelta(minutes=1)))
            * (step // dt.timedelta(minutes=1)),
            second=0, microsecond=0)
        buckets.setdefault(floor, []).append(bar)

    out: list[AggregatedBar] = []
    expected_count = step // dt.timedelta(minutes=1)
    for floor in sorted(buckets):
        members = sorted(buckets[floor], key=lambda b: b.ts_event_utc)
        if len({b.ts_event_utc for b in members}) != expected_count:
            continue   # incomplete bucket: emit nothing, never fabricate
            # (review finding 13: a DUPLICATED slot is still a gap —
            # member COUNT alone would emit a bucket missing a minute)
        first, last = members[0], members[-1]
        agg = MarketBar(
            asset_id=first.asset_id,
            ts_event_utc=floor,
            # truthful availability: when ALL constituents were actually
            # delivered (max of member availability, >= last close for
            # admissible members)
            ts_available_utc=max(m.ts_available_utc for m in members),
            interval=to_interval,
            open=first.open,
            high=max(m.high for m in members),
            low=min(m.low for m in members),
            close=last.close,
            volume=sum((m.volume for m in members), Decimal("0")),
            source=first.source,
            adjustment=first.adjustment,
            quality=first.quality,
        )
        keys = tuple(bar_key_of(m) for m in members)
        out.append(AggregatedBar(
            bar=agg, source_bar_keys=keys,
            source_digest=canonical_digest(list(keys))))
    return tuple(out)


def _validate_completeness_window(bars: tuple[MarketBar, ...], *,
                                  window_start: dt.datetime,
                                  window_end: dt.datetime) -> None:
    """Round-3 P1-2: completeness refuses mixed assets, timezone-naive
    bounds and illegal session windows BEFORE any slot math — a report
    computed on nonsense input is fabrication, not measurement."""
    assets = {b.asset_id for b in bars}
    if len(assets) > 1:
        raise BarSemanticsError(
            f"MIXED_ASSETS: completeness is single-asset, got {sorted(assets)}")
    for name, bound in (("window_start", window_start),
                        ("window_end", window_end)):
        if bound.tzinfo is None:
            raise BarSemanticsError(
                f"NAIVE_DATETIME: {name} must be timezone-aware — "
                "completeness refuses naive time comparisons")
    if window_end <= window_start:
        raise BarSemanticsError(
            f"INVALID_WINDOW: window_end {window_end.isoformat()} <= "
            f"window_start {window_start.isoformat()}")
    for name, bound in (("window_start", window_start),
                        ("window_end", window_end)):
        if bound.second or bound.microsecond:
            raise BarSemanticsError(
                f"WINDOW_NOT_MINUTE_ALIGNED: {name} "
                f"{bound.isoformat()} is not minute-aligned — 1m slots "
                "need minute-aligned session bounds")


def completeness(bars: tuple[MarketBar, ...], *, window_start: dt.datetime,
                 window_end: dt.datetime) -> CompletenessReport:
    """Exact gap report for the 1m slots in [window_start, window_end)."""
    _validate_completeness_window(bars, window_start=window_start,
                                  window_end=window_end)
    minutes = int((window_end - window_start).total_seconds() // 60)
    expected = [window_start + dt.timedelta(minutes=m) for m in range(minutes)]
    present = {b.ts_event_utc for b in bars}
    missing = tuple(
        f"{bars[0].asset_id if bars else '?'}|{ts.isoformat()}|1m"
        for ts in expected if ts not in present)
    return CompletenessReport(
        expected_slots=minutes,
        present_slots=len(expected) - len(missing),
        missing_keys=missing)
