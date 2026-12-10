"""R10 minute-bar admission layer (T0-R2 P1-D).

Time semantics for bars entering HISTORICAL analysis, on top of the
frozen ``MarketBar`` contract (unchanged; old research identity scope
untouched):

- **complete bar**: ``ts_available_utc >= ts_event_utc + interval`` — a
  1m bar can only be complete once its minute has ENDED.
- **visibility is availability-first** (same discipline as the event
  store): a bar enters ``history_view(asof)`` only when it is complete
  AND actually delivered (``ts_available_utc <= asof``) — a delayed
  re-delivery is invisible until it arrives.
- **premature bar**: available earlier than its own close — it claims an
  availability it cannot have; it NEVER enters a history view (audit
  keeps it in ``load_all``).
- **event time / actual availability**: exactly ``ts_event_utc`` (the
  minute the bar covers, open-time convention) and ``ts_available_utc``
  (when we could first use it) — no third stamp is invented.
- **late revision**: a bar for the same
  ``(asset_id, ts_event_utc, interval)`` slot with a different content
  fingerprint is a revision; the original is retained, and the reviser
  supersedes it in history views only once the REVISER is itself
  admissible (same visibility-first discipline as the event store).

Everything here is fail-closed: timezone-naive timestamps and unsupported
intervals raise ``BarSemanticsError`` instead of comparing or bucketing
silently.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from trading_lab.contracts.events import MarketBar
from trading_lab.security.canonical import canonical_digest as content_fingerprint

__all__ = [
    "AdmissionDecision",
    "BarIngestResult",
    "BarIngestStatus",
    "BarSemanticsError",
    "CLOCK_SKEW_TOLERANCE_S",
    "INTERVAL_DURATION",
    "canonical_interval",
    "MinuteBarStore",
    "admit",
    "bar_close_utc",
    "bar_fingerprint",
    "bar_key_of",
]

#: intervals this layer understands; anything else refuses.
INTERVAL_DURATION: dict[str, dt.timedelta] = {
    "1m": dt.timedelta(minutes=1),
    "5m": dt.timedelta(minutes=5),
    "15m": dt.timedelta(minutes=15),
    "30m": dt.timedelta(minutes=30),
    "60m": dt.timedelta(minutes=60),
}

_VENDOR_INTERVAL_ALIASES: dict[str, str] = {
    # vendor spellings → admission-canonical intervals (representation
    # only — the underlying fact is the same minute bucket)
    "1Min": "1m", "1min": "1m", "1T": "1m",
}


def canonical_interval(raw: str) -> str:
    """Map a vendor interval spelling onto the admission-canonical form
    (``INTERVAL_DURATION`` key). Unknown spellings pass through and are
    refused at admission, never silently remapped."""
    return _VENDOR_INTERVAL_ALIASES.get(raw, raw)


class BarSemanticsError(ValueError):
    """A bar (or caller-supplied value) violates the admission time
    semantics — refuse loudly, never guess."""


def bar_key_of(bar: MarketBar) -> str:
    return f"{bar.asset_id}|{bar.ts_event_utc.isoformat()}|{bar.interval}"


def bar_fingerprint(bar: MarketBar) -> str:
    """Content identity of a bar (the frozen contract carries no
    fingerprint field, so the admission layer derives it from the full
    payload)."""
    return content_fingerprint(bar.model_dump(mode="json"))


def bar_close_utc(bar: MarketBar) -> dt.datetime:
    """The instant this bar's interval ENDS (its completeness boundary)."""
    ts_event = bar.ts_event_utc
    if ts_event.tzinfo is None:
        raise BarSemanticsError(
            "NAIVE_DATETIME: a timezone-naive ts_event_utc cannot be "
            "admitted — admission refuses naive time comparisons")
    duration = INTERVAL_DURATION.get(bar.interval)
    if duration is None:
        raise BarSemanticsError(
            f"UNSUPPORTED_INTERVAL: {bar.interval!r} is not in "
            f"{sorted(INTERVAL_DURATION)}")
    return ts_event + duration


#: Vendor clock-skew allowance for the COMPLETENESS check only (declared
#: 2026-12-10). Live 12-09 evidence: the vendor delivers FINAL minute bars
#: up to ~0.4s before the nominal close (78/390 SPY minutes would be
#: permanently invisible under a strict >= close rule). A bar received
#: within this window of its close is the vendor's complete bar, not a
#: premature frame. The POINT-IN-TIME gate is NOT relaxed: such a bar
#: becomes admissible exactly AT the nominal close (admissible_at), never
#: at its early receipt instant.
CLOCK_SKEW_TOLERANCE_S = 2.0


@dataclass(frozen=True)
class AdmissionDecision:
    bar_key: str
    complete: bool
    admissible_at: dt.datetime


def admit(bar: MarketBar) -> AdmissionDecision:
    close = bar_close_utc(bar)
    skew_floor = close - dt.timedelta(seconds=CLOCK_SKEW_TOLERANCE_S)
    return AdmissionDecision(
        bar_key=bar_key_of(bar),
        complete=bar.ts_available_utc >= skew_floor,
        admissible_at=close,
    )


class BarIngestStatus(StrEnum):
    INGESTED = "INGESTED"
    DUPLICATE = "DUPLICATE"
    REVISED = "REVISED"


@dataclass(frozen=True)
class BarIngestResult:
    status: BarIngestStatus
    bar_key: str
    superseded_key: str | None = None


class MinuteBarStore:
    """In-memory append-only bar audit + as-of history view (the R10
    research boundary for bars, mirroring the event store's discipline).

    Slot = one ``(asset_id, ts_event_utc, interval)``; every delivered
    version of a slot is retained in delivery order (audit), while the
    history view shows the latest ADMISSIBLE version — same
    visibility-first discipline as the event store's effective_view.
    """

    def __init__(self) -> None:
        self._bars: list[MarketBar] = []
        self._slots: dict[str, list[MarketBar]] = {}

    def append(self, bar: MarketBar) -> BarIngestResult:
        key = bar_key_of(bar)
        slot = self._slots.setdefault(key, [])
        if not slot:
            slot.append(bar)
            self._bars.append(bar)
            return BarIngestResult(status=BarIngestStatus.INGESTED, bar_key=key)
        if any(bar_fingerprint(b) == bar_fingerprint(bar) for b in slot):
            return BarIngestResult(status=BarIngestStatus.DUPLICATE, bar_key=key)
        slot.append(bar)
        self._bars.append(bar)
        return BarIngestResult(status=BarIngestStatus.REVISED, bar_key=key,
                               superseded_key=key)

    def load_all(self) -> tuple[MarketBar, ...]:
        return tuple(self._bars)

    def history_view(self, asof_utc: dt.datetime) -> tuple[MarketBar, ...]:
        """Bars admissible at ``asof_utc``: complete (minute closed), the
        latest admissible version of each slot, ordered by close then key."""
        if asof_utc.tzinfo is None:
            raise BarSemanticsError(
                "NAIVE_DATETIME: history_view refuses a timezone-naive asof")
        chosen: list[tuple[dt.datetime, str, MarketBar]] = []
        for slot in self._slots.values():
            effective = self._effective_version(slot, asof_utc)
            if effective is not None:
                chosen.append((bar_close_utc(effective), bar_key_of(effective),
                               effective))
        chosen.sort(key=lambda item: (item[0], item[1]))
        return tuple(bar for _close, _key, bar in chosen)

    @staticmethod
    def _effective_version(slot: list[MarketBar],
                           asof_utc: dt.datetime) -> MarketBar | None:
        """Latest version admissible at asof: complete (within the
        declared clock-skew tolerance of its close), delivered, and its
        minute closed by asof — the PIT gate stays NOMINAL. Evaluated
        per version — a premature or not-yet-admissible reviser leaves
        the previous admissible version standing."""
        best: MarketBar | None = None
        for bar in slot:
            close = bar_close_utc(bar)
            skew_floor = close - dt.timedelta(seconds=CLOCK_SKEW_TOLERANCE_S)
            if bar.ts_available_utc < skew_floor:   # premature: never visible
                continue
            if bar.ts_available_utc > asof_utc:   # not yet DELIVERED
                continue
            if close > asof_utc:                  # not yet admissible (PIT)
                continue
            best = bar                            # delivery order: later wins
        return best
