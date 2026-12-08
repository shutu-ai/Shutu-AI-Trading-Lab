"""A线: 1m → 5/15/30/60m aggregation with source traceability.

A bucket is EMITTED only when every constituent 1m slot is present —
completeness over fabrication; gaps are reported exactly, never filled.
Review-fix round: delayed-available bars aggregate normally, premature
bars are refused, and the aggregate's availability is the max of its
members' ACTUAL availability.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import BarSemanticsError
from apps.market_gateway.aggregate import aggregate, completeness

BASE = dt.datetime(2026, 12, 4, 14, 30, 0, tzinfo=dt.timezone.utc)


def _minute_bar(minute: int, close: Decimal, *, asset: str = "SPY",
                delay_seconds: int = 0) -> MarketBar:
    ts = BASE + dt.timedelta(minutes=minute)
    return MarketBar(
        asset_id=asset, ts_event_utc=ts,
        ts_available_utc=ts + dt.timedelta(minutes=1)
        + dt.timedelta(seconds=delay_seconds),
        interval="1m",
        open=Decimal("600.00"), high=Decimal("600.00") + Decimal("0.5"),
        low=Decimal("599.00"), close=close, volume=Decimal("100"),
        source="alpaca_iex_sim", adjustment=AdjustmentKind.RAW, quality="OK")


def _full_five_minutes(*, delay_seconds: int = 0) -> list[MarketBar]:
    closes = [Decimal("600.10"), Decimal("600.20"), Decimal("600.30"),
              Decimal("600.40"), Decimal("600.50")]
    return [_minute_bar(m, c, delay_seconds=delay_seconds)
            for m, c in enumerate(closes)]


class TestAggregation:
    def test_full_bucket_rolls_up_ohlcv(self):
        out = aggregate(tuple(_full_five_minutes()), to_interval="5m")
        assert len(out) == 1
        agg = out[0]
        assert agg.bar.interval == "5m"
        assert agg.bar.open == Decimal("600.00")          # first open
        assert agg.bar.close == Decimal("600.50")         # last close
        assert agg.bar.high == Decimal("600.50")
        assert agg.bar.low == Decimal("599.00")
        assert agg.bar.volume == Decimal("500")           # summed
        assert len(agg.source_bar_keys) == 5              # traceability
        assert agg.source_digest                          # sha256 present

    def test_delayed_available_bars_aggregate_normally(self):
        """Latency is normal: available at close+3s must NOT raise."""
        out = aggregate(tuple(_full_five_minutes(delay_seconds=3)),
                        to_interval="5m")
        assert len(out) == 1
        # aggregate availability = the LAST actual availability, never earlier
        assert out[0].bar.ts_available_utc == BASE + dt.timedelta(minutes=5,
                                                                    seconds=3)

    def test_premature_bar_refused(self):
        """A bar claiming availability before its own minute ended is
        refused — it must never be silently aggregated into history."""
        bars = _full_five_minutes()
        premature = _minute_bar(0, Decimal("600.10"))
        object.__setattr__  # noqa: B018 - companion only
        bad = MarketBar(
            asset_id=premature.asset_id, ts_event_utc=premature.ts_event_utc,
            ts_available_utc=premature.ts_event_utc + dt.timedelta(seconds=1),
            interval="1m", open=premature.open, high=premature.high,
            low=premature.low, close=premature.close,
            volume=premature.volume, source=premature.source,
            adjustment=premature.adjustment, quality="OK")
        with pytest.raises(BarSemanticsError, match="PREMATURE_BAR"):
            aggregate(tuple(bars[:1] + [bad] + bars[1:5]), to_interval="5m")

    def test_incomplete_bucket_not_fabricated(self):
        bars = _full_five_minutes()[:3]                   # 3 of 5 slots
        out = aggregate(tuple(bars), to_interval="5m")
        assert out == ()                                  # nothing emitted
        report = completeness(tuple(bars),
                              window_start=BASE,
                              window_end=BASE + dt.timedelta(minutes=5))
        assert report.expected_slots == 5
        assert report.present_slots == 3
        assert len(report.missing_keys) == 2              # exact gaps named

    def test_two_full_5m_buckets(self):
        bars = _full_five_minutes()
        closes2 = [Decimal("601.00")] * 5
        bars += [_minute_bar(m + 5, c) for m, c in enumerate(closes2)]
        out = aggregate(tuple(bars), to_interval="5m")
        assert len(out) == 2
        assert out[1].bar.close == Decimal("601.00")

    def test_unsupported_target_interval_refused(self):
        with pytest.raises(BarSemanticsError, match="UNSUPPORTED_INTERVAL"):
            aggregate(tuple(_full_five_minutes()), to_interval="7m")

    def test_mixed_assets_refused(self):
        bars = _full_five_minutes()
        bars.append(_minute_bar(5, Decimal("520.00"), asset="QQQ"))
        with pytest.raises(BarSemanticsError, match="MIXED_ASSETS"):
            aggregate(tuple(bars), to_interval="5m")

    def test_duplicate_slot_bucket_not_fabricated(self):
        """Review finding 13: five bars with a DUPLICATED slot are not a
        complete bucket — 14:32 is missing and a duplicate never fills
        it (completeness over fabrication, as the module docstring
        promises)."""
        bars = _full_five_minutes()
        dup = _minute_bar(1, Decimal("600.20"))   # same slot as bars[1]
        out = aggregate(tuple(bars[:2] + [dup, bars[3], bars[4]]),
                        to_interval="5m")
        assert out == ()

    def test_source_digest_is_content_stable(self):
        bars = _full_five_minutes()
        a = aggregate(tuple(bars), to_interval="5m")[0]
        b = aggregate(tuple(bars), to_interval="5m")[0]
        assert a.source_digest == b.source_digest


class TestCompletenessInputRejection:
    """Round-3 P1-2: completeness refuses mixed assets, timezone-naive
    window bounds and illegal session windows — before any slot math."""

    def test_mixed_assets_refused(self):
        bars = _full_five_minutes() + [
            _minute_bar(5, Decimal("520.00"), asset="QQQ")]
        with pytest.raises(BarSemanticsError, match="MIXED_ASSETS"):
            completeness(tuple(bars), window_start=BASE,
                         window_end=BASE + dt.timedelta(minutes=6))

    def test_naive_window_start_refused(self):
        with pytest.raises(BarSemanticsError, match="NAIVE_DATETIME"):
            completeness(tuple(_full_five_minutes()),
                         window_start=BASE.replace(tzinfo=None),
                         window_end=BASE + dt.timedelta(minutes=5))

    def test_naive_window_end_refused(self):
        with pytest.raises(BarSemanticsError, match="NAIVE_DATETIME"):
            completeness(tuple(_full_five_minutes()), window_start=BASE,
                         window_end=(BASE + dt.timedelta(minutes=5)).replace(tzinfo=None))

    def test_empty_window_refused(self):
        with pytest.raises(BarSemanticsError, match="INVALID_WINDOW"):
            completeness(tuple(_full_five_minutes()), window_start=BASE,
                         window_end=BASE)

    def test_negative_window_refused(self):
        with pytest.raises(BarSemanticsError, match="INVALID_WINDOW"):
            completeness(tuple(_full_five_minutes()),
                         window_start=BASE + dt.timedelta(minutes=5),
                         window_end=BASE)

    def test_non_minute_aligned_window_refused(self):
        with pytest.raises(BarSemanticsError, match="WINDOW_NOT_MINUTE_ALIGNED"):
            completeness(tuple(_full_five_minutes()),
                         window_start=BASE + dt.timedelta(seconds=30),
                         window_end=BASE + dt.timedelta(minutes=5))

    def test_valid_window_unchanged(self):
        report = completeness(tuple(_full_five_minutes()), window_start=BASE,
                              window_end=BASE + dt.timedelta(minutes=5))
        assert report.expected_slots == 5
        assert report.present_slots == 5
        assert report.missing_keys == ()
