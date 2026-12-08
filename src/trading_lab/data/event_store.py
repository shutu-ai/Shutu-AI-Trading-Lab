"""Append-only MarketEvent store (R10 contract-freeze skeleton).

- Digest-chained JSONL (``prev``/``digest``) mirroring the platform's
  ledger discipline; any middle edit breaks verification and the store
  FAILS CLOSED on open.
- Dedup: ``event_id`` uniqueness (DUPLICATE) and content-fingerprint
  uniqueness (DUPLICATE_CONTENT) — neither appends a line.
- Refusals (source without attested activation / storage not allowed /
  revision target missing) are audited to ``<path>.refusals.jsonl`` and
  NEVER become ingested events. HTTP/transport errors never reach this
  store as events at all — the adapter records them upstream, so an
  error response can never count as successful ingestion (T0-R1 P1-E).
- Out-of-order ingestion is the norm: ingestion order is preserved for
  audit; research reads go through the as-of ``effective_view`` keyed on
  ``actual_available_at`` (PIT boundary, strict <=).
- Revisions: ``revision_of`` must reference an existing event; the
  original line is NEVER rewritten; the effective view returns the
  latest non-superseded event per revision chain.

State isolation (T0-R1 P1-F): this store writes ONLY its two declared
files (the event file and the refusals file beside it) and nothing else.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Mapping

from trading_lab.data.events_r10 import (
    ConflictState,
    InfoSourceActivation,
    MarketEvent,
)
from trading_lab.security.canonical import canonical_json_bytes, sha256_hex

__all__ = [
    "EventStore",
    "EventStoreError",
    "IngestResult",
    "IngestStatus",
]


class IngestStatus(StrEnum):
    INGESTED = "INGESTED"
    DUPLICATE = "DUPLICATE"
    DUPLICATE_CONTENT = "DUPLICATE_CONTENT"
    REFUSED_SOURCE_NOT_AUTHORIZED = "REFUSED_SOURCE_NOT_AUTHORIZED"
    REFUSED_STORAGE_NOT_ALLOWED = "REFUSED_STORAGE_NOT_ALLOWED"
    REFUSED_CATEGORY_NOT_AUTHORIZED = "REFUSED_CATEGORY_NOT_AUTHORIZED"
    REFUSED_REVISION_TARGET_MISSING = "REFUSED_REVISION_TARGET_MISSING"
    REFUSED_INVALID_REVISION_RELATION = "REFUSED_INVALID_REVISION_RELATION"


class EventStoreError(RuntimeError):
    """The event file failed verification — refuse to run, never repair."""


@dataclass(frozen=True)
class IngestResult:
    status: IngestStatus
    event_id: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Line:
    prev: str | None
    digest: str
    event: MarketEvent


def _default_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class EventStore:
    def __init__(
        self,
        path: Path | str,
        *,
        activations: Mapping[str, InfoSourceActivation] | None = None,
        now_fn=None,
    ) -> None:
        self.path = Path(path)
        self._refusal_path = self.path.with_name(self.path.name + ".refusals.jsonl")
        self._activations: dict[str, InfoSourceActivation] = dict(activations or {})
        self._now_fn = now_fn or _default_now
        self._lines: list[_Line] = []
        self._by_id: dict[str, MarketEvent] = {}
        self._fingerprint_owner: dict[str, str] = {}
        self._superseded_by: dict[str, str] = {}
        self._refusals: list[dict] = []
        self._load_existing()

    # -- authorization registry ---------------------------------------------

    def register_activation(self, activation: InfoSourceActivation) -> None:
        self._activations[activation.source_id] = activation

    # -- ingestion ------------------------------------------------------------

    def append(self, event: MarketEvent) -> IngestResult:
        if event.event_id in self._by_id:
            return IngestResult(IngestStatus.DUPLICATE, event.event_id)
        if event.content_fingerprint in self._fingerprint_owner:
            return IngestResult(IngestStatus.DUPLICATE_CONTENT, event.event_id)
        activation = self._activations.get(event.source_id)
        if activation is None or not activation.allowed:
            return self._refuse(event, IngestStatus.REFUSED_SOURCE_NOT_AUTHORIZED)
        if not activation.storage_allowed:
            return self._refuse(event, IngestStatus.REFUSED_STORAGE_NOT_ALLOWED)
        if str(event.category.value) not in activation.data_categories:
            return self._refuse(event, IngestStatus.REFUSED_CATEGORY_NOT_AUTHORIZED)
        if event.revision_of is not None and event.revision_of not in self._by_id:
            return self._refuse(event, IngestStatus.REFUSED_REVISION_TARGET_MISSING)
        if event.revision_of is not None:
            target = self._by_id[event.revision_of]
            reasons: list[str] = []
            if target.source_id != event.source_id:
                reasons.append("SOURCE_MISMATCH")
            if target.dedup_group_id != event.dedup_group_id:
                reasons.append("GROUP_MISMATCH")
            if event.revision_of in self._superseded_by:
                reasons.append("TARGET_ALREADY_SUPERSEDED")
            if (event.actual_available_at.value
                    < target.actual_available_at.value):
                reasons.append("REVISION_BEFORE_TARGET_AVAILABILITY")
            if reasons:
                return self._refuse(
                    event, IngestStatus.REFUSED_INVALID_REVISION_RELATION,
                    reasons=tuple(reasons))

        prev = self._lines[-1].digest if self._lines else None
        event_dict = json.loads(event.model_dump_json())
        body = {"prev": prev, "event": event_dict}
        digest = sha256_hex(canonical_json_bytes(body))
        line = {"prev": prev, "digest": digest, "event": event_dict}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n")
        self._lines.append(_Line(prev=prev, digest=digest, event=event))
        self._index(event)
        if event.revision_of is not None:
            self._superseded_by[event.revision_of] = event.event_id
        return IngestResult(IngestStatus.INGESTED, event.event_id)

    # -- reads ----------------------------------------------------------------

    def load_all(self) -> tuple[MarketEvent, ...]:
        """All ingested events in ingestion order (the audit view)."""
        return tuple(line.event for line in self._lines)

    def get(self, event_id: str) -> MarketEvent | None:
        return self._by_id.get(event_id)

    def superseded_by(self, event_id: str) -> str | None:
        return self._superseded_by.get(event_id)

    def effective_view(self, asof_utc: dt.datetime) -> tuple[MarketEvent, ...]:
        """Latest non-superseded events actually available at ``asof_utc``
        (strict <=), ordered by actual availability then id. This is the
        PIT research boundary: nothing available later is ever visible.

        Visibility-first revision resolution (T0-R2 P0-A): the visible
        set is selected FIRST (``actual_available_at <= asof``), and an
        event is superseded at ``asof`` only when the revision replacing
        it is ITSELF visible. A revision that has not yet become
        available never hides its original — historical views keep
        showing the version that was actually available then."""
        visible = [
            line.event for line in self._lines
            if line.event.actual_available_at.value <= asof_utc
        ]
        superseded_at_asof = {
            e.revision_of for e in visible if e.revision_of is not None
        }
        effective = [
            e for e in visible if e.event_id not in superseded_at_asof
        ]
        effective.sort(key=lambda e: (e.actual_available_at.value, e.event_id))
        return tuple(effective)

    def conflicts_for_group(self, dedup_group_id: str) -> tuple[MarketEvent, ...]:
        return tuple(
            line.event for line in self._lines
            if line.event.dedup_group_id == dedup_group_id
            and line.event.conflict_state == ConflictState.CONFLICTING
        )

    def export_rows(self) -> tuple[dict, ...]:
        """Canonical row dicts (snapshot-lineage input): license and every
        event-side time ride along so no downstream consumer can lose the
        PIT facts."""
        rows: list[dict] = []
        for line in self._lines:
            e = line.event
            rows.append({
                "event_id": e.event_id,
                "source_id": e.source_id,
                "category": str(e.category.value),
                "dataset_class": str(e.dataset_class.value),
                "license_scope": e.license_scope,
                "llm_transmission_allowed": e.llm_transmission_allowed,
                "content_fingerprint": e.content_fingerprint,
                "revision_of": e.revision_of,
                "dedup_group_id": e.dedup_group_id,
                "occurred_at": None if e.occurred_at.value is None
                else e.occurred_at.value.isoformat(),
                "published_at": e.published_at.value.isoformat(),
                "first_observed_at": e.first_observed_at.value.isoformat(),
                "ingested_at": e.ingested_at.value.isoformat(),
                "actual_available_at": e.actual_available_at.value.isoformat(),
            })
        return tuple(rows)

    # -- integrity ------------------------------------------------------------

    def verify(self) -> tuple[bool, str]:
        prev = None
        for n, line in enumerate(self._lines, start=1):
            if line.prev != prev:
                return (False, f"chain break at line {n}")
            body = {"prev": line.prev, "event": json.loads(line.event.model_dump_json())}
            if sha256_hex(canonical_json_bytes(body)) != line.digest:
                return (False, f"digest mismatch at line {n}")
            prev = line.digest
        return (True, f"{len(self._lines)} lines verified")

    def refusals(self) -> tuple[dict, ...]:
        return tuple(self._refusals)

    # -- internals ------------------------------------------------------------

    def _index(self, event: MarketEvent) -> None:
        self._by_id[event.event_id] = event
        self._fingerprint_owner[event.content_fingerprint] = event.event_id

    def _refuse(self, event: MarketEvent, status: IngestStatus, *,
                reasons: tuple[str, ...] = ()) -> IngestResult:
        if not reasons:
            reasons = (
                f"activation={'missing' if event.source_id not in self._activations else 'present'}",)
        record = {
            "ts_utc": self._now_fn().isoformat(),
            "event_id": event.event_id,
            "source_id": event.source_id,
            "status": str(status.value),
            "category": str(event.category.value),
            "reasons": list(reasons),
        }
        self._refusals.append(record)
        self._refusal_path.parent.mkdir(parents=True, exist_ok=True)
        with self._refusal_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
        return IngestResult(status, event.event_id)

    def _load_existing(self) -> None:
        if not self.path.exists():
            return
        prev = None
        with self.path.open("r", encoding="utf-8") as fh:
            for lineno, line_text in enumerate(fh, start=1):
                if not line_text.strip():
                    continue
                try:
                    entry = json.loads(line_text)
                except json.JSONDecodeError as exc:
                    raise EventStoreError(
                        f"malformed JSON at line {lineno} of {self.path.name}: "
                        f"{exc.msg}") from None
                if not isinstance(entry, dict) or "prev" not in entry \
                        or "digest" not in entry or "event" not in entry:
                    raise EventStoreError(
                        f"non-entry content at line {lineno} of {self.path.name}")
                if entry["prev"] != prev:
                    raise EventStoreError(
                        f"chain break at line {lineno} of {self.path.name}")
                event = MarketEvent.model_validate_json(json.dumps(entry["event"]))
                body = {"prev": entry["prev"], "event": entry["event"]}
                if sha256_hex(canonical_json_bytes(body)) != entry["digest"]:
                    raise EventStoreError(
                        f"digest mismatch at line {lineno} of {self.path.name}")
                prev = entry["digest"]
                self._lines.append(_Line(prev=entry["prev"], digest=entry["digest"],
                                         event=event))
                self._index(event)
                if event.revision_of is not None:
                    self._superseded_by[event.revision_of] = event.event_id
        # P0-3 holds on OPEN too (review finding 4): a stored revision
        # available before its target is chain-valid but PIT-invalid —
        # pre-fix append could write one, so loading re-validates the
        # invariant instead of rebuilding the corruption silently.
        for line in self._lines:
            e = line.event
            if e.revision_of is None:
                continue
            target = self._by_id.get(e.revision_of)
            if target is not None and (e.actual_available_at.value
                                       < target.actual_available_at.value):
                raise EventStoreError(
                    f"revision {e.event_id} available before its target "
                    f"{e.revision_of} — store file violates the revision "
                    "availability invariant; refusing to load")
        if self._refusal_path.exists():
            with self._refusal_path.open("r", encoding="utf-8") as fh:
                for line_text in fh:
                    if line_text.strip():
                        self._refusals.append(json.loads(line_text))
