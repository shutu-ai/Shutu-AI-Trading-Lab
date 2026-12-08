"""Offline thin adapters: Fed / GDELT / SEC records → ``MarketEvent``
(B线, master plan §4.2 PIT strategies — pure mappings, NO network).

PIT anchors, per source:
- **Fed RSS**: ``pubDate`` is the vendor-fact publication; availability
  is the OBSERVATION instant (assuming the page was available at
  publication would be a claim we cannot verify — the contract forbids
  availability preceding observation, and honesty forbids claiming
  earlier availability than we actually had).
- **GDELT DOC 2.0**: ``DATEADDED`` is the PIT anchor (minute precision);
  ``EventDate`` is FORBIDDEN as PIT — occurrence stays UNKNOWN (event
  time vs publication time are different facts, and DOC indexing time is
  all we actually observed). ``llm_transmission_allowed`` is hard-coded
  False: metadata entering any prompt still requires the license check
  plus an actual AUTH-B grant.
- **SEC EDGAR**: ``acceptanceDateTime`` is the vendor-fact publication
  anchor; ``filingDate`` (a business date, midnight-shaped) is NEVER
  used as an availability stamp; availability is the observation instant
  (never before acceptance — SEC acceptance is the public availability
  floor). An amendment (new accession) maps as a revision of the
  original via ``revision_of`` (same source + same dedup group — the
  store's revision rules apply).

All mappings default to ``HISTORICAL_REPLAY`` (fixture honesty);
``LIVE_FORWARD`` is an explicit override for future authorized live
ingestion. Content identity is the canonical digest of the input record.
"""

from __future__ import annotations

import datetime as dt
from email.utils import parsedate_to_datetime
from typing import Mapping

from trading_lab.data.events_r10 import (
    DatasetClass,
    EventCategory,
    MarketEvent,
    TimeEvidence,
    TimePrecision,
    TimeStamp,
)
from trading_lab.security.canonical import canonical_digest

__all__ = [
    "edgar_filing_to_market_event",
    "fed_press_to_market_event",
    "gdelt_doc_to_market_event",
]


def _fingerprint(record: Mapping[str, str]) -> str:
    return canonical_digest(dict(record))


def _vendor(ts: dt.datetime, detail: str, *,
            precision: TimePrecision = TimePrecision.SECOND) -> TimeStamp:
    return TimeStamp(value=ts, precision=precision,
                     evidence=TimeEvidence.VENDOR_FACT, evidence_detail=detail)


def _derived(ts: dt.datetime, detail: str) -> TimeStamp:
    return TimeStamp(value=ts, precision=TimePrecision.SECOND,
                     evidence=TimeEvidence.DERIVED, evidence_detail=detail)


def _unknown() -> TimeStamp:
    return TimeStamp(value=None, precision=TimePrecision.UNKNOWN,
                     evidence=TimeEvidence.UNKNOWN, evidence_detail="")


def _ingested_at(observed: TimeStamp) -> TimeStamp:
    return TimeStamp(
        value=observed.value + dt.timedelta(seconds=1),
        precision=observed.precision, evidence=observed.evidence,
        evidence_detail=observed.evidence_detail)


def _event_id(source_id: str, fingerprint: str, *, suffix: str = "") -> str:
    return f"{source_id}-{fingerprint[:12]}{suffix}"


def fed_press_to_market_event(item: Mapping[str, str], *,
                              dataset_class: DatasetClass =
                              DatasetClass.HISTORICAL_REPLAY,
                              observed_at: dt.datetime | None = None) -> MarketEvent:
    parsed = parsedate_to_datetime(item["pubDate"])
    if parsed.tzinfo is None:
        # RFC-822 "-0000" (unknown offset) parses naive — attaching the
        # machine-local offset would silently shift the PIT anchor hours
        raise ValueError(
            f"NAIVE_PUBDATE: {item['pubDate']!r} carries no usable "
            "timezone — refusing to localize the PIT anchor")
    published = parsed.astimezone(dt.timezone.utc)
    fingerprint = _fingerprint(item)
    observed = TimeStamp(
        value=observed_at or published + dt.timedelta(seconds=30),
        precision=TimePrecision.SECOND, evidence=TimeEvidence.DERIVED,
        evidence_detail="fixture recorded observation instant")
    return MarketEvent(
        event_id=_event_id("fed_press", fingerprint),
        source_id="fed_press",
        source_url=item["link"],
        credibility="OFFICIAL_PRIMARY",
        category=EventCategory.MONETARY,
        occurred_at=_vendor(published, "Fed RSS pubDate (occurrence≈publication)"),
        published_at=_vendor(published, "Fed RSS pubDate"),
        first_observed_at=observed,
        ingested_at=_ingested_at(observed),
        actual_available_at=_derived(
            observed.value,
            "availability = observation instant — earlier availability "
            "is unverified and never claimed"),
        dataset_class=dataset_class,
        entities_countries=("US",),
        entities_assets=("SPY", "QQQ"),
        content_fingerprint=fingerprint,
        license_scope="PUBLIC_DOMAIN",
        llm_transmission_allowed=True,
        dedup_group_id=f"fed_press:{published.date().isoformat()}",
    )


def gdelt_doc_to_market_event(record: Mapping[str, str], *,
                              dataset_class: DatasetClass =
                              DatasetClass.HISTORICAL_REPLAY,
                              observed_at: dt.datetime | None = None,
                              source_id: str = "gdelt_sim") -> MarketEvent:
    raw = record["DATEADDED"]
    date_added = dt.datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(
        tzinfo=dt.timezone.utc)
    fingerprint = _fingerprint(record)
    observed = TimeStamp(
        value=observed_at or date_added,
        precision=TimePrecision.MINUTE,
        evidence=TimeEvidence.VENDOR_FACT,
        evidence_detail="GDELT DOC DATEADDED (indexing time — the PIT anchor)")
    return MarketEvent(
        event_id=_event_id(source_id, fingerprint),
        source_id=source_id,
        source_url=record["SOURCEURL"],
        credibility="MACHINE_CODED",
        category=EventCategory.INTERNATIONAL,
        occurred_at=_unknown(),   # EventDate is FORBIDDEN as PIT
        published_at=_derived(date_added,
                              "DOC indexing time stands in for publication"),
        first_observed_at=observed,
        ingested_at=_ingested_at(observed),
        actual_available_at=TimeStamp(
            value=observed.value + dt.timedelta(seconds=1),
            precision=TimePrecision.MINUTE, evidence=TimeEvidence.DERIVED,
            evidence_detail="available at observation +1s (fixture)"),
        dataset_class=dataset_class,
        entities_countries=("US",),
        content_fingerprint=fingerprint,
        license_scope="ATTRIBUTION_REQUIRED",
        llm_transmission_allowed=False,   # hard-coded: license + AUTH-B pending
        dedup_group_id=f"gdelt:{date_added.date().isoformat()}",
    )


def edgar_filing_to_market_event(filing: Mapping[str, str], *,
                                 dataset_class: DatasetClass =
                                 DatasetClass.HISTORICAL_REPLAY,
                                 revision_of: str | None = None) -> MarketEvent:
    accepted = dt.datetime.fromisoformat(
        filing["acceptanceDateTime"].replace("Z", "+00:00"))
    fingerprint = _fingerprint(filing)
    suffix = "-rev" if revision_of else ""
    observed = TimeStamp(
        value=accepted + dt.timedelta(seconds=5),
        precision=TimePrecision.SECOND, evidence=TimeEvidence.DERIVED,
        evidence_detail="fixture recorded observation instant")
    return MarketEvent(
        event_id=_event_id("edgar", fingerprint, suffix=suffix),
        source_id="edgar",
        source_url=f"https://www.sec.gov/Archives/edgar/data/{filing['cik']}/"
                   f"{filing['accessionNumber'].replace('-', '', 2)}-index.htm",
        credibility="OFFICIAL_PRIMARY",
        category=EventCategory.CORPORATE,
        occurred_at=_unknown(),   # the reported business event time is not a stamp we observe
        published_at=_vendor(accepted, "EDGAR acceptanceDateTime"),
        first_observed_at=observed,
        ingested_at=_ingested_at(observed),
        actual_available_at=_derived(
            observed.value,
            "availability = observation instant (>= vendor-fact acceptance)"),
        dataset_class=dataset_class,
        entities_companies=(filing.get("companyNameLong", ""),),
        content_fingerprint=fingerprint,
        revision_of=revision_of,
        license_scope="US_GOVERNMENT_WORKS",
        llm_transmission_allowed=True,
        dedup_group_id=f"edgar:{filing['cik']}:{filing['form']}",
    )
