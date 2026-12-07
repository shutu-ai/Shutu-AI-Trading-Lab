"""MarketEvent contract behaviors: time semantics, evidence discipline,
revision pointers, closed-world immutability, intraday MarketBar fit."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from pydantic import ValidationError

from trading_lab.contracts import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.events_r10 import (
    DatasetClass,
    EventCategory,
    TimeEvidence,
    TimePrecision,
)

from .conftest import BASE, make_ts, vts


class TestTimeStampDiscipline:
    def test_unknown_evidence_requires_none_value_and_unknown_precision(self):
        with pytest.raises(ValidationError):
            make_ts(BASE, evidence=TimeEvidence.UNKNOWN)

    def test_none_value_requires_full_unknown_stamp(self):
        with pytest.raises(ValidationError):
            make_ts(None, precision=TimePrecision.SECOND, evidence=TimeEvidence.VENDOR_FACT)

    def test_vendor_fact_requires_evidence_detail(self):
        with pytest.raises(ValidationError):
            make_ts(BASE, evidence=TimeEvidence.VENDOR_FACT, detail="")

    def test_assumed_forbids_evidence_detail(self):
        with pytest.raises(ValidationError):
            make_ts(
                BASE, evidence=TimeEvidence.ASSUMED,
                detail="some vendor receipt that must not exist",
            )

    def test_derived_allows_optional_detail(self):
        stamp = make_ts(BASE, evidence=TimeEvidence.DERIVED, detail="")
        assert stamp.evidence == TimeEvidence.DERIVED


class TestMarketEventTimeOrdering:
    def test_consistent_times_construct(self, event_factory):
        event = event_factory()
        assert event.category == EventCategory.MONETARY

    def test_actual_available_before_vendor_fact_published_rejected(self, event_factory):
        with pytest.raises(ValidationError, match="ACTUAL_AVAILABLE"):
            event_factory(
                published_at=vts(BASE),
                actual_available_at=vts(BASE - dt.timedelta(seconds=1)),
            )

    def test_ingested_before_first_observed_rejected(self, event_factory):
        with pytest.raises(ValidationError, match="INGESTED"):
            event_factory(
                first_observed_at=vts(BASE + dt.timedelta(seconds=10)),
                ingested_at=vts(BASE + dt.timedelta(seconds=5)),
            )

    def test_actual_available_before_first_observed_rejected(self, event_factory):
        with pytest.raises(ValidationError, match="ACTUAL_AVAILABLE"):
            event_factory(
                actual_available_at=vts(BASE - dt.timedelta(seconds=1)),
            )

    def test_occurred_after_vendor_fact_published_rejected(self, event_factory):
        with pytest.raises(ValidationError, match="OCCURRED"):
            event_factory(
                occurred_at=vts(BASE + dt.timedelta(minutes=5)),
            )

    def test_unknown_occurred_accepted(self, event_factory):
        event = event_factory(occurred_at=make_ts(
            None, precision=TimePrecision.UNKNOWN, evidence=TimeEvidence.UNKNOWN))
        assert event.occurred_at.value is None

    def test_unknown_published_rejected(self, event_factory):
        with pytest.raises(ValidationError):
            event_factory(
                published_at=make_ts(
                    None, precision=TimePrecision.UNKNOWN, evidence=TimeEvidence.UNKNOWN),
            )


class TestMarketEventSemantics:
    def test_self_revision_rejected(self, event_factory):
        with pytest.raises(ValidationError, match="SELF_REVISION"):
            event_factory(revision_of="evt-0001")

    def test_revision_pointer_accepted(self, event_factory):
        event = event_factory(event_id="evt-0002", revision_of="evt-0001")
        assert event.revision_of == "evt-0001"

    @pytest.mark.parametrize("cls", [DatasetClass.HISTORICAL_REPLAY, DatasetClass.LIVE_FORWARD])
    def test_dataset_class_explicit(self, event_factory, cls):
        assert event_factory(dataset_class=cls).dataset_class == cls

    def test_frozen_and_closed_world(self, event_factory):
        event = event_factory()
        with pytest.raises(ValidationError):
            event.event_id = "mutated"
        with pytest.raises(ValidationError):
            event_factory(extra_field="not_allowed")


class TestMarketBarIntradayFit:
    """The existing §2.2 MarketBar contract must carry 1m bars unchanged
    (reuse, not duplication — contract freeze documents this fit)."""

    def test_one_minute_bar_accepted(self):
        bar = MarketBar(
            asset_id="SPY",
            ts_event_utc=BASE,
            ts_available_utc=BASE + dt.timedelta(seconds=1),
            interval="1m",
            open=Decimal("600.00"),
            high=Decimal("600.50"),
            low=Decimal("599.75"),
            close=Decimal("600.25"),
            volume=Decimal("12500"),
            source="alpaca_iex",
            adjustment=AdjustmentKind.RAW,
            quality="OK",
        )
        assert bar.interval == "1m"

    def test_one_minute_bar_available_before_event_rejected(self):
        with pytest.raises(ValidationError):
            MarketBar(
                asset_id="SPY",
                ts_event_utc=BASE,
                ts_available_utc=BASE - dt.timedelta(seconds=1),
                interval="1m",
                open=Decimal("600.00"),
                high=Decimal("600.50"),
                low=Decimal("599.75"),
                close=Decimal("600.25"),
                volume=Decimal("12500"),
                source="alpaca_iex",
                adjustment=AdjustmentKind.RAW,
                quality="OK",
            )
