"""P1-D: MinuteBarStore — append-only audit + PIT history view.

history_view admits only complete bars at/after their minute close; a
premature bar never enters any history view (audit keeps it); a
same-slot bar with a different fingerprint is a revision that supersedes
the original only once IT is admissible.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import BarIngestStatus, MinuteBarStore

BASE = dt.datetime(2026, 12, 4, 14, 30, 0, tzinfo=dt.timezone.utc)


def _bar(minute: int, *, asset="SPY", ts_available: dt.datetime | None = None,
         close_price: Decimal = Decimal("600.25")) -> MarketBar:
    ts_event = BASE + dt.timedelta(minutes=minute)
    return MarketBar(
        asset_id=asset, ts_event_utc=ts_event,
        ts_available_utc=ts_available or (ts_event + dt.timedelta(minutes=1)),
        interval="1m", open=Decimal("600.00"), high=Decimal("600.50"),
        low=Decimal("599.75"), close=close_price, volume=Decimal("100"),
        source="alpaca_iex_sim", adjustment=AdjustmentKind.RAW, quality="OK",
    )


def _ids(view):
    return [f"{b.asset_id}@{b.ts_event_utc.time()}" for b in view]


class TestHistoryViewPit:
    def test_bar_invisible_before_own_minute_closes(self):
        store = MinuteBarStore()
        store.append(_bar(2))   # 14:32 bar, closes 14:33
        asof = BASE + dt.timedelta(minutes=2, seconds=30)   # 14:32:30
        assert store.history_view(asof) == ()

    def test_bar_visible_at_and_after_close(self):
        store = MinuteBarStore()
        store.append(_bar(2))
        at_close = BASE + dt.timedelta(minutes=3)   # 14:33:00
        assert _ids(store.history_view(at_close)) == ["SPY@14:32:00"]

    def test_premature_bar_never_enters_any_history_view(self):
        store = MinuteBarStore()
        premature = _bar(2, ts_available=BASE + dt.timedelta(minutes=2, seconds=1))
        store.append(premature)
        for asof in (BASE + dt.timedelta(minutes=3),
                     BASE + dt.timedelta(minutes=10)):
            assert store.history_view(asof) == ()
        assert store.load_all() == (premature,)   # audit keeps it

    def test_delayed_availability_gates_visibility(self):
        """A bar that closed at 14:31 but was only DELIVERED at 14:40 is
        invisible at asof 14:35 — availability, not close alone, gates
        what was actually knowable (same discipline as the event store)."""
        store = MinuteBarStore()
        store.append(_bar(0, ts_available=BASE + dt.timedelta(minutes=10)))
        assert store.history_view(BASE + dt.timedelta(minutes=5)) == ()
        view = store.history_view(BASE + dt.timedelta(minutes=10))
        assert _ids(view) == ["SPY@14:30:00"]

    def test_out_of_order_ingest_sorted_by_close(self):
        store = MinuteBarStore()
        store.append(_bar(2))
        store.append(_bar(0))
        store.append(_bar(1))
        view = store.history_view(BASE + dt.timedelta(minutes=3))
        assert _ids(view) == ["SPY@14:30:00", "SPY@14:31:00", "SPY@14:32:00"]


class TestRevisionSemantics:
    def test_duplicate_same_fingerprint(self):
        store = MinuteBarStore()
        store.append(_bar(0))
        result = store.append(_bar(0))
        assert result.status is BarIngestStatus.DUPLICATE
        assert len(store.load_all()) == 1

    def test_revision_supersedes_only_once_admissible(self):
        store = MinuteBarStore()
        original = _bar(0, close_price=Decimal("600.25"))
        store.append(original)
        reviser = _bar(0, ts_available=BASE + dt.timedelta(minutes=2),
                       close_price=Decimal("600.40"))
        result = store.append(reviser)
        assert result.status is BarIngestStatus.REVISED
        assert result.superseded_key is not None
        # before the reviser closes (14:31 -> its close 14:32... reviser
        # admissible at its own minute close 14:32): original stands
        before = store.history_view(BASE + dt.timedelta(minutes=1, seconds=30))
        assert _ids(before) == ["SPY@14:30:00"]
        after = store.history_view(BASE + dt.timedelta(minutes=3))
        assert len(after) == 1
        assert after[0].close == Decimal("600.40")   # reviser shown
        assert store.load_all()[0].close == Decimal("600.25")   # original retained

    def test_premature_reviser_leaves_original_standing(self):
        store = MinuteBarStore()
        store.append(_bar(0))
        reviser = _bar(0, ts_available=BASE + dt.timedelta(seconds=30),
                       close_price=Decimal("601.00"))
        assert store.append(reviser).status is BarIngestStatus.REVISED
        view = store.history_view(BASE + dt.timedelta(minutes=3))
        assert len(view) == 1
        assert view[0].close == Decimal("600.25")   # original, reviser premature
