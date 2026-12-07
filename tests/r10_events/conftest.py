"""Shared factories for the R10 event-contract tests.

All factories build fail-closed-contract-valid objects; tests override
single fields to drive the negative cases.
"""

from __future__ import annotations

import datetime as dt

import pytest

from trading_lab.data.events_r10 import (
    DatasetClass,
    EventCategory,
    InfoSourceActivation,
    MarketEvent,
    TimeEvidence,
    TimePrecision,
    TimeStamp,
)

BASE = dt.datetime(2026, 12, 4, 14, 30, 0, tzinfo=dt.timezone.utc)


def make_ts(
    value: dt.datetime | None,
    *,
    precision: TimePrecision = TimePrecision.SECOND,
    evidence: TimeEvidence = TimeEvidence.VENDOR_FACT,
    detail: str = "",
) -> TimeStamp:
    return TimeStamp(
        value=value, precision=precision, evidence=evidence,
        evidence_detail=detail,
    )


def vts(value: dt.datetime) -> TimeStamp:
    """Vendor-fact stamp with its receipt detail (the only combination that
    may claim VENDOR_FACT without passing evidence_detail explicitly)."""
    return make_ts(value, detail="vendor feed receipt")


def build_event(**overrides) -> MarketEvent:
    defaults: dict = dict(
        event_id="evt-0001",
        source_id="fed_press",
        source_url="https://www.federalreserve.gov/feeds/press_all.xml",
        credibility="OFFICIAL_PRIMARY",
        category=EventCategory.MONETARY,
        occurred_at=vts(BASE),
        published_at=vts(BASE),
        first_observed_at=vts(BASE + dt.timedelta(seconds=1)),
        ingested_at=vts(BASE + dt.timedelta(seconds=2)),
        actual_available_at=vts(BASE + dt.timedelta(seconds=2)),
        dataset_class=DatasetClass.LIVE_FORWARD,
        entities_countries=("US",),
        entities_assets=("SPY", "QQQ"),
        content_fingerprint="a1b2c3d4e5f6a7b8a1b2c3d4e5f6a7b8a1b2c3d4e5f6a7b8a1b2c3d4e5f6a7b8",
        license_scope="PUBLIC_DOMAIN",
        llm_transmission_allowed=True,
        dedup_group_id="g-0001",
    )
    defaults.update(overrides)
    return MarketEvent(**defaults)


def build_activation(**overrides) -> InfoSourceActivation:
    defaults: dict = dict(
        source_id="fed_press",
        allowed=True,
        data_categories=("MONETARY", "MACRO"),
        min_interval_seconds=60,
        storage_allowed=True,
        research_use_allowed=True,
        llm_transmission_allowed=True,
        retention_days=3650,
        prohibited=(),
        authorization_ref="AUTH-INFO-SOURCES-fed-press-2026-12",
        attested_by="operator",
        attested_at="2026-12-07",
    )
    defaults.update(overrides)
    return InfoSourceActivation(**defaults)


@pytest.fixture()
def event_factory():
    return build_event


@pytest.fixture()
def activation_factory():
    return build_activation
