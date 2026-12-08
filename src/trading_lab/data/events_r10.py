"""R10 unified market-event contracts (T0 §4.1 as amended by T0-R1 P0-D).

Deliberately in the DATA plane (like ``data/records.py``), NOT in
``contracts/``: the research-code identity scope freezes ``contracts/**``
byte-for-byte (M3-R2 evidence), and data-plane records are outside it.

Seven-time PIT taxonomy: event-side stamps carry a precision and an
evidence level (VENDOR_FACT / DERIVED / ASSUMED / UNKNOWN — an assumption
never impersonates a vendor fact, mirroring the M3-H pit_evidence_level
discipline). Analysis- and decision-side times (analysis_generated_at,
decision_time) live on the analysis/decision records that REFERENCE an
event — never on the event itself.

`llm_transmission_allowed` is a SOURCE-LAYER declaration and only a
necessary condition: actual transmission permission is decided by the
attested :class:`InfoSourceActivation` plus the attested runtime LLM
scope through :func:`llm_transmission_verdict` (T0-R1 P1-F). No single
boolean ever authorizes a prompt.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated

from pydantic import Field, model_validator

from ..contracts.events import HexHash, NonEmptyStr, UtcDatetime, _Contract

__all__ = [
    "ConflictState",
    "DatasetClass",
    "EventCategory",
    "InfoSourceActivation",
    "MarketEvent",
    "TimeEvidence",
    "TimeStamp",
    "TimePrecision",
    "TransmissionVerdict",
    "llm_transmission_verdict",
]

NonNegativeInt = Annotated[int, Field(ge=0)]


class TimePrecision(StrEnum):
    SECOND = "SECOND"
    MINUTE = "MINUTE"
    DAY = "DAY"          # e.g. ALFRED vintages — never presented as intraday PIT
    UNKNOWN = "UNKNOWN"


class TimeEvidence(StrEnum):
    VENDOR_FACT = "VENDOR_FACT"   # requires non-empty evidence_detail
    DERIVED = "DERIVED"           # computed (calendar/release schedule); detail optional
    ASSUMED = "ASSUMED"           # declared model assumption; detail FORBIDDEN
    UNKNOWN = "UNKNOWN"           # value must be None; precision must be UNKNOWN


class DatasetClass(StrEnum):
    HISTORICAL_REPLAY = "HISTORICAL_REPLAY"
    LIVE_FORWARD = "LIVE_FORWARD"
    SIM_SYNTHETIC = "SIM_SYNTHETIC"   # synthetic fixture data: neither a
    # replay of real history nor a live feed (round-3 P0-2)


class EventCategory(StrEnum):
    MACRO = "MACRO"
    MONETARY = "MONETARY"
    INTERNATIONAL = "INTERNATIONAL"
    CORPORATE = "CORPORATE"
    EARNINGS = "EARNINGS"
    MARKET = "MARKET"


class ConflictState(StrEnum):
    NONE = "NONE"
    SUPERSEDED = "SUPERSEDED"
    CONFLICTING = "CONFLICTING"


class TimeStamp(_Contract):
    """One PIT timestamp with its precision and evidence discipline."""

    value: UtcDatetime | None
    precision: TimePrecision
    evidence: TimeEvidence
    evidence_detail: str = ""

    @model_validator(mode="after")
    def _discipline(self) -> "TimeStamp":
        if self.evidence == TimeEvidence.UNKNOWN:
            if self.value is not None or self.precision != TimePrecision.UNKNOWN:
                raise ValueError(
                    "TIME_UNKNOWN_SHAPE: UNKNOWN evidence requires value=None "
                    "and precision=UNKNOWN")
            if self.evidence_detail:
                raise ValueError("TIME_UNKNOWN_DETAIL: UNKNOWN carries no detail")
            return self
        if self.value is None:
            raise ValueError(
                "TIME_VALUE_REQUIRED: non-UNKNOWN evidence requires a value")
        if self.evidence == TimeEvidence.VENDOR_FACT and not self.evidence_detail:
            raise ValueError(
                "TIME_VENDOR_FACT_REQUIRES_DETAIL: a vendor-fact stamp carries "
                "the receipt/fact it is pinned to")
        if self.evidence == TimeEvidence.ASSUMED and self.evidence_detail:
            raise ValueError(
                "TIME_ASSUMED_FORBIDS_DETAIL: an assumption is never vendor "
                "evidence")
        return self


class MarketEvent(_Contract):
    """One normalized multi-source market event with full PIT time facts."""

    event_id: NonEmptyStr
    source_id: NonEmptyStr
    source_url: NonEmptyStr
    credibility: NonEmptyStr
    category: EventCategory

    occurred_at: TimeStamp           # UNKNOWN allowed (e.g. machine-coded news)
    published_at: TimeStamp          # value required
    first_observed_at: TimeStamp     # value required
    ingested_at: TimeStamp           # value required
    actual_available_at: TimeStamp   # value required; the PIT analysis boundary

    dataset_class: DatasetClass      # HISTORICAL_REPLAY vs LIVE_FORWARD is explicit

    entities_countries: tuple[NonEmptyStr, ...] = ()
    entities_industries: tuple[NonEmptyStr, ...] = ()
    entities_companies: tuple[NonEmptyStr, ...] = ()
    entities_assets: tuple[NonEmptyStr, ...] = ()

    content_fingerprint: HexHash
    revision_of: str | None = None   # must reference an EXISTING event (store-enforced)
    license_scope: NonEmptyStr
    llm_transmission_allowed: bool   # source-layer declaration; necessary, not sufficient
    dedup_group_id: NonEmptyStr
    conflict_state: ConflictState = ConflictState.NONE

    @model_validator(mode="after")
    def _time_semantics(self) -> "MarketEvent":
        for name in ("published_at", "first_observed_at", "ingested_at",
                     "actual_available_at"):
            if getattr(self, name).value is None:
                raise ValueError(f"TIME_REQUIRED:{name} cannot be UNKNOWN")
        if self.revision_of == self.event_id:
            raise ValueError(
                f"SELF_REVISION: {self.event_id!r} cannot revise itself")
        if self.ingested_at.value < self.first_observed_at.value:
            raise ValueError(
                f"INGESTED_BEFORE_OBSERVED: ingested {self.ingested_at.value} < "
                f"first_observed {self.first_observed_at.value}")
        if self.actual_available_at.value < self.first_observed_at.value:
            raise ValueError(
                "ACTUAL_AVAILABLE_BEFORE_OBSERVED: actual_available "
                f"{self.actual_available_at.value} < first_observed "
                f"{self.first_observed_at.value}")
        if (self.published_at.evidence == TimeEvidence.VENDOR_FACT
                and self.actual_available_at.value < self.published_at.value):
            raise ValueError(
                "ACTUAL_AVAILABLE_BEFORE_PUBLISHED: a vendor-fact publication "
                f"({self.published_at.value}) bounds actual_available "
                f"({self.actual_available_at.value})")
        if (self.occurred_at.value is not None
                and self.published_at.evidence == TimeEvidence.VENDOR_FACT
                and self.occurred_at.value > self.published_at.value):
            raise ValueError(
                "OCCURRED_AFTER_PUBLISHED: occurred "
                f"{self.occurred_at.value} > vendor-fact published "
                f"{self.published_at.value}")
        return self


class InfoSourceActivation(_Contract):
    """Attested per-source authorization (AUTH-INFO-SOURCES record shape).

    Mirrors the provider-activation discipline: operator attestation fields
    are mandatory — no anonymous capabilities. Storage, research use and
    LLM transmission are independent grants; a no-auth API is NOT an
    authorization."""

    source_id: NonEmptyStr
    allowed: bool
    data_categories: tuple[NonEmptyStr, ...]
    min_interval_seconds: NonNegativeInt
    storage_allowed: bool
    research_use_allowed: bool
    llm_transmission_allowed: bool
    retention_days: NonNegativeInt
    prohibited: tuple[NonEmptyStr, ...] = ()
    authorization_ref: NonEmptyStr
    attested_by: NonEmptyStr
    attested_at: NonEmptyStr          # ISO date

    @model_validator(mode="after")
    def _attested(self) -> "InfoSourceActivation":
        try:
            dt.date.fromisoformat(self.attested_at)
        except ValueError as exc:
            raise ValueError(
                f"ATTESTATION_DATE_INVALID:{self.attested_at}") from exc
        if self.allowed and not self.data_categories:
            raise ValueError(
                "DATA_CATEGORIES_REQUIRED: an allowed source declares what "
                "categories it may carry")
        return self


class TransmissionVerdict(_Contract):
    """Fail-closed LLM transmission decision with audited reasons."""

    allowed: bool
    reasons: tuple[NonEmptyStr, ...]


def llm_transmission_verdict(
    event: MarketEvent,
    activation: InfoSourceActivation,
    *,
    scope: frozenset[tuple[str, str]],
) -> TransmissionVerdict:
    """The dual gate (T0-R1 P1-F, hardened T0-R2 P0-B): ALL of the attested
    source activation, the event's source-layer declaration and the attested
    runtime scope must agree. Reasons are collected (not fail-fast) for audit.

    Hardened checks: the activation must attest THIS event's source
    (``ACTIVATION_SOURCE_MISMATCH`` otherwise — the wrong authorization
    object never passes); the event's category must be inside the
    activation's declared ``data_categories``
    (``CATEGORY_NOT_IN_SOURCE_ACTIVATION``); and the (source, category)
    PAIR must be inside the attested runtime scope
    (``PAIR_OUTSIDE_ATTESTED_SCOPE``)."""
    reasons: list[str] = []
    if activation.source_id != event.source_id:
        reasons.append("ACTIVATION_SOURCE_MISMATCH")
    if not activation.allowed:
        reasons.append("SOURCE_ACTIVATION_NOT_ALLOWED")
    if not activation.llm_transmission_allowed:
        reasons.append("SOURCE_LLM_NOT_ALLOWED")
    if not activation.research_use_allowed:
        reasons.append("SOURCE_RESEARCH_USE_NOT_ALLOWED")
    if str(event.category.value) not in activation.data_categories:
        reasons.append("CATEGORY_NOT_IN_SOURCE_ACTIVATION")
    if not event.llm_transmission_allowed:
        reasons.append("EVENT_DECLARATION_FALSE")
    if (event.source_id, str(event.category.value)) not in scope:
        reasons.append("PAIR_OUTSIDE_ATTESTED_SCOPE")
    return TransmissionVerdict(allowed=not reasons, reasons=tuple(reasons))
