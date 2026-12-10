"""P1-D: minute-bar admission semantics.

A complete 1m bar is admissible for historical analysis only at/after its
minute CLOSE (``ts_event_utc + 1m``). A bar claiming availability more
than the DECLARED clock-skew tolerance before its own minute ended is
PREMATURE and never enters history (12-09 live evidence: the vendor
delivers final bars up to ~0.4s before the nominal close — those are the
vendor's complete bars, not premature frames); timezone-naive inputs and
unsupported intervals fail closed. The point-in-time gate itself stays
NOMINAL: a skew-received bar becomes visible only AT its minute close,
never earlier.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import (
    CLOCK_SKEW_TOLERANCE_S,
    BarSemanticsError,
    MinuteBarStore,
    bar_close_utc,
    admit,
    bar_key_of,
)

CLOSE = dt.datetime(2026, 12, 4, 14, 31, 0, tzinfo=dt.timezone.utc)
OPEN = dt.datetime(2026, 12, 4, 14, 30, 0, tzinfo=dt.timezone.utc)


def _bar(*, ts_event=OPEN, ts_available=CLOSE, interval="1m") -> MarketBar:
    return MarketBar(
        asset_id="SPY", ts_event_utc=ts_event, ts_available_utc=ts_available,
        interval=interval, open=Decimal("600.00"), high=Decimal("600.50"),
        low=Decimal("599.75"), close=Decimal("600.25"), volume=Decimal("100"),
        source="alpaca_iex_sim", adjustment=AdjustmentKind.RAW, quality="OK",
    )


class TestBarClose:
    def test_close_is_event_plus_interval(self):
        assert bar_close_utc(_bar()) == CLOSE

    def test_unsupported_interval_refused(self):
        with pytest.raises(BarSemanticsError, match="UNSUPPORTED_INTERVAL"):
            bar_close_utc(_bar(interval="5t"))

    def test_naive_datetime_fails_closed(self):
        naive = SimpleNamespace(ts_event_utc=OPEN.replace(tzinfo=None),
                                interval="1m")
        with pytest.raises(BarSemanticsError, match="NAIVE_DATETIME"):
            bar_close_utc(naive)


class TestAdmission:
    def test_complete_bar_admissible_at_close(self):
        decision = admit(_bar(ts_available=CLOSE))
        assert decision.complete is True
        assert decision.admissible_at == CLOSE

    def test_within_skew_tolerance_complete(self):
        """12-09 live evidence: final bars arrive up to ~0.4s before the
        nominal close (vendor clock skew) — they are COMPLETE bars, not
        premature frames; the PIT instant stays the nominal close."""
        decision = admit(_bar(ts_available=CLOSE - dt.timedelta(
            milliseconds=350)))
        assert decision.complete is True
        assert decision.admissible_at == CLOSE

    def test_beyond_skew_tolerance_never_complete(self):
        decision = admit(_bar(ts_available=CLOSE - dt.timedelta(
            seconds=CLOCK_SKEW_TOLERANCE_S + 1)))
        assert decision.complete is False
        assert decision.admissible_at == CLOSE

    def test_available_after_close_admissible(self):
        decision = admit(_bar(ts_available=CLOSE + dt.timedelta(seconds=3)))
        assert decision.complete is True

    def test_bar_key_format(self):
        key = bar_key_of(_bar())
        assert key == "SPY|2026-12-04T14:30:00+00:00|1m"


class TestSkewVisibility:
    def test_skew_received_bar_visible_only_at_nominal_close(self):
        """Store-level: a bar received inside the skew window enters the
        history view AT the minute's nominal close — never before
        (point-in-time discipline intact)."""
        store = MinuteBarStore()
        store.append(_bar(ts_available=CLOSE - dt.timedelta(
            milliseconds=350)))
        before = store.history_view(OPEN + dt.timedelta(seconds=59))
        assert before == ()                     # not yet at nominal close
        at_close = store.history_view(CLOSE)
        assert len(at_close) == 1               # visible AT the close

    def test_genuinely_premature_bar_stays_hidden(self):
        store = MinuteBarStore()
        store.append(_bar(ts_available=CLOSE - dt.timedelta(
            seconds=CLOCK_SKEW_TOLERANCE_S + 1)))
        assert store.history_view(CLOSE + dt.timedelta(hours=1)) == ()
