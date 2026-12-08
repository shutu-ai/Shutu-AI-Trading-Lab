"""Scripted offline market/event stream (R10 contract-freeze fixture).

Deterministic, pure in-memory: SPY/QQQ one-minute bars (existing
``MarketBar`` contract, interval="1m") plus a Fed-press MONETARY event
and a GDELT-sim INTERNATIONAL event whose ``llm_transmission_allowed``
is False — GDELT metadata entering any prompt still requires license
verification and an actual AUTH-INFO-SOURCES grant, so the fixture
encodes the honest default, not the future wish.

Scenario knobs on :meth:`delivered_events` drive out-of-order delivery,
duplicate delivery and late revisions so store/analysis tests exercise
the messy cases without any network or filesystem access. This fixture
is OFFLINE SIMULATION and must never be presented as a real-time run.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.events_r10 import (
    DatasetClass,
    EventCategory,
    MarketEvent,
    TimeEvidence,
    TimePrecision,
    TimeStamp,
)

__all__ = ["ScriptedEventStream"]

BASE = dt.datetime(2026, 12, 4, 14, 30, 0, tzinfo=dt.timezone.utc)

_BAR_PRICES = {
    "SPY": (Decimal("600.00"), Decimal("600.50"), Decimal("599.75"), Decimal("600.25")),
    "QQQ": (Decimal("520.00"), Decimal("520.40"), Decimal("519.60"), Decimal("520.10")),
}


def _vts(value: dt.datetime) -> TimeStamp:
    return TimeStamp(value=value, precision=TimePrecision.SECOND,
                     evidence=TimeEvidence.VENDOR_FACT,
                     evidence_detail="sim fixture vendor receipt")


def _uts() -> TimeStamp:
    return TimeStamp(value=None, precision=TimePrecision.UNKNOWN,
                     evidence=TimeEvidence.UNKNOWN, evidence_detail="")


class ScriptedEventStream:
    def __init__(self, *, bars: list[MarketBar], events: list[MarketEvent]) -> None:
        self._bars = tuple(bars)
        self._events = tuple(events)

    # -- content --------------------------------------------------------------

    @property
    def bars(self) -> list[MarketBar]:
        return list(self._bars)

    @property
    def events(self) -> list[MarketEvent]:
        return list(self._events)

    # -- delivery scenarios -----------------------------------------------------

    def delivered_events(
        self,
        *,
        out_of_order: bool = False,
        duplicate_event_ids: tuple[str, ...] = (),
        late_revision: bool = False,
    ) -> list[MarketEvent]:
        events = list(self._events)
        if late_revision:
            events.append(self._build_late_revision("fed-0001"))
        delivered: list[MarketEvent] = []
        for event in events:
            delivered.append(event)
            if event.event_id in duplicate_event_ids:
                delivered.append(event)   # same instance: identical fingerprint
        if out_of_order:
            delivered.reverse()
        return delivered

    def _build_late_revision(self, original_id: str) -> MarketEvent:
        original = next(e for e in self._events if e.event_id == original_id)
        shift = dt.timedelta(minutes=10)
        return MarketEvent(
            event_id=f"{original_id}-rev1",
            source_id=original.source_id,
            source_url=original.source_url,
            credibility=original.credibility,
            category=original.category,
            occurred_at=original.occurred_at,
            published_at=original.published_at,
            first_observed_at=_vts(BASE + shift),
            ingested_at=_vts(BASE + shift + dt.timedelta(seconds=1)),
            actual_available_at=_vts(BASE + shift + dt.timedelta(seconds=1)),
            dataset_class=original.dataset_class,
            entities_countries=original.entities_countries,
            entities_assets=original.entities_assets,
            content_fingerprint="f" * 64,   # corrected content
            revision_of=original.event_id,
            license_scope=original.license_scope,
            llm_transmission_allowed=original.llm_transmission_allowed,
            dedup_group_id=original.dedup_group_id,
        )

    # -- default script -----------------------------------------------------------

    @classmethod
    def default_spy_qqq(cls) -> "ScriptedEventStream":
        bars: list[MarketBar] = []
        for minute in range(3):
            ts = BASE + dt.timedelta(minutes=minute)
            for symbol in ("SPY", "QQQ"):
                o, h, l, c = _BAR_PRICES[symbol]
                bars.append(MarketBar(
                    asset_id=symbol,
                    ts_event_utc=ts,
                    # P1-D honesty: a 1m bar is COMPLETE at its minute
                    # close — availability before then would claim a
                    # completeness the bar cannot have (bars_r10 refuses
                    # premature bars for historical analysis).
                    ts_available_utc=ts + dt.timedelta(minutes=1),
                    interval="1m",
                    open=o, high=h, low=l, close=c,
                    volume=Decimal("12500"),
                    source="alpaca_iex_sim",
                    adjustment=AdjustmentKind.RAW,
                    quality="OK",
                ))

        fed_event = MarketEvent(
            event_id="fed-0001",
            source_id="fed_press",
            source_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility="OFFICIAL_PRIMARY",
            category=EventCategory.MONETARY,
            occurred_at=_vts(BASE + dt.timedelta(minutes=2)),
            published_at=_vts(BASE + dt.timedelta(minutes=2)),
            first_observed_at=_vts(BASE + dt.timedelta(minutes=2, seconds=1)),
            ingested_at=_vts(BASE + dt.timedelta(minutes=2, seconds=2)),
            actual_available_at=_vts(BASE + dt.timedelta(minutes=2, seconds=2)),
            dataset_class=DatasetClass.SIM_SYNTHETIC,
            entities_countries=("US",),
            entities_assets=("SPY", "QQQ"),
            content_fingerprint="e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1",
            license_scope="PUBLIC_DOMAIN",
            llm_transmission_allowed=True,
            dedup_group_id="g-fed-0001",
        )
        geo_event = MarketEvent(
            event_id="geo-0001",
            source_id="gdelt_sim",
            source_url="https://api.gdeltproject.org/api/v2/doc/doc (sim)",
            credibility="MACHINE_CODED",
            category=EventCategory.INTERNATIONAL,
            occurred_at=_uts(),   # machine-coded: occurrence time unknown
            published_at=_vts(BASE + dt.timedelta(minutes=3)),
            first_observed_at=_vts(BASE + dt.timedelta(minutes=3, seconds=5)),
            ingested_at=_vts(BASE + dt.timedelta(minutes=3, seconds=6)),
            actual_available_at=_vts(BASE + dt.timedelta(minutes=3, seconds=6)),
            dataset_class=DatasetClass.SIM_SYNTHETIC,
            entities_countries=("CN", "US"),
            content_fingerprint="d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2",
            license_scope="ATTRIBUTION_REQUIRED",
            llm_transmission_allowed=False,   # GDELT metadata -> LLM needs license check + grant
            dedup_group_id="g-geo-0001",
        )
        return cls(bars=bars, events=[fed_event, geo_event])

    # -- full aftermath-window script (§4 E2E acceptance) ---------------------

    @classmethod
    def full_aftermath_window(cls) -> "ScriptedEventStream":
        """A 40-minute SPY/QQQ session engineered so ONE analyzed event's
        30m aftermath horizon COMPLETES inside the data while a later
        event's window stays PENDING — the §4 acceptance fixture.

        Engineering (all deterministic, all synthetic):

        - the last pre-event minute (14:31) closes at SPY 600.25 /
          QQQ 520.10 — the unambiguous pre-event baseline;
        - SPY then declines 0.10/min (BEARISH sim prediction AGREEs on
          SPY; the aftermath convention measures from the first
          post-event bar's OPEN: final -45.8 bps at the 15:01 bar that
          closes inside the horizon) while QQQ rises 0.05/min (+30.8 bps
          BULLISH — CONTRADICT): per-asset separation by construction;
        - fed-0001 is available exactly at 14:32:00 (slot-aligned); the
          aftermath completeness rule quantizes to minute slots, so
          second-precision events complete identically (review finding 1);
        - fed-0002 (MACRO, 15:05:06) never completes its 30m window
          inside the data: PENDING with move-so-far only;
        - geo-0001 stays transmission-refused.
        """
        bars: list[MarketBar] = []
        for minute in range(40):
            ts = BASE + dt.timedelta(minutes=minute)
            for symbol in ("SPY", "QQQ"):
                if symbol == "SPY":
                    close = (Decimal("600.25")
                             - Decimal("0.1") * max(minute - 1, 0))
                    open_ = Decimal("600.00")
                else:
                    close = (Decimal("520.10")
                             + Decimal("0.05") * max(minute - 1, 0))
                    open_ = Decimal("520.00")
                hi = max(open_, close) + Decimal("0.25")
                lo = min(open_, close) - Decimal("0.25")
                bars.append(MarketBar(
                    asset_id=symbol,
                    ts_event_utc=ts,
                    # complete-at-close convention (P1-D): a 1m bar is
                    # available only once its minute has ended
                    ts_available_utc=ts + dt.timedelta(minutes=1),
                    interval="1m",
                    open=open_, high=hi, low=lo, close=close,
                    volume=Decimal("12500"),
                    source="alpaca_iex_sim",
                    adjustment=AdjustmentKind.RAW,
                    quality="OK",
                ))

        fed_event = MarketEvent(
            event_id="fed-0001",
            source_id="fed_press",
            source_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility="OFFICIAL_PRIMARY",
            category=EventCategory.MONETARY,
            occurred_at=_vts(BASE + dt.timedelta(minutes=1, seconds=30)),
            published_at=_vts(BASE + dt.timedelta(minutes=1, seconds=30)),
            first_observed_at=_vts(BASE + dt.timedelta(minutes=1, seconds=31)),
            ingested_at=_vts(BASE + dt.timedelta(minutes=1, seconds=32)),
            actual_available_at=_vts(BASE + dt.timedelta(minutes=2)),
            dataset_class=DatasetClass.SIM_SYNTHETIC,
            entities_countries=("US",),
            entities_assets=("SPY", "QQQ"),
            content_fingerprint="e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1",
            license_scope="PUBLIC_DOMAIN",
            llm_transmission_allowed=True,
            dedup_group_id="g-fed-0001",
        )
        fed_late_event = MarketEvent(
            event_id="fed-0002",
            source_id="fed_press",
            source_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility="OFFICIAL_PRIMARY",
            category=EventCategory.MACRO,
            occurred_at=_vts(BASE + dt.timedelta(minutes=35)),
            published_at=_vts(BASE + dt.timedelta(minutes=35)),
            first_observed_at=_vts(BASE + dt.timedelta(minutes=35, seconds=5)),
            ingested_at=_vts(BASE + dt.timedelta(minutes=35, seconds=6)),
            actual_available_at=_vts(BASE + dt.timedelta(minutes=35, seconds=6)),
            dataset_class=DatasetClass.SIM_SYNTHETIC,
            entities_countries=("US",),
            entities_assets=("SPY", "QQQ"),
            content_fingerprint="f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5f5",
            license_scope="PUBLIC_DOMAIN",
            llm_transmission_allowed=True,
            dedup_group_id="g-fed-0002",
        )
        geo_event = MarketEvent(
            event_id="geo-0001",
            source_id="gdelt_sim",
            source_url="https://api.gdeltproject.org/api/v2/doc/doc (sim)",
            credibility="MACHINE_CODED",
            category=EventCategory.INTERNATIONAL,
            occurred_at=_uts(),   # machine-coded: occurrence time unknown
            published_at=_vts(BASE + dt.timedelta(minutes=36)),
            first_observed_at=_vts(BASE + dt.timedelta(minutes=36, seconds=5)),
            ingested_at=_vts(BASE + dt.timedelta(minutes=36, seconds=6)),
            actual_available_at=_vts(BASE + dt.timedelta(minutes=36, seconds=6)),
            dataset_class=DatasetClass.SIM_SYNTHETIC,
            entities_countries=("CN", "US"),
            content_fingerprint="d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2",
            license_scope="ATTRIBUTION_REQUIRED",
            llm_transmission_allowed=False,   # GDELT metadata -> LLM needs license check + grant
            dedup_group_id="g-geo-0001",
        )
        return cls(bars=bars,
                   events=[fed_event, fed_late_event, geo_event])
