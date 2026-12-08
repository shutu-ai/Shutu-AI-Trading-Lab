"""A4 session runner: trading-calendar-driven stream start/stop with a
post-close completeness sweep (gap detection → budget-capped backfill →
persisted per-day coverage summary).

A pure step function over an injected clock — ``tick()`` makes exactly
one lifecycle decision and never spawns threads; the caller pumps the
stream between ticks. Coverage summaries persist under the DevStateRoot
(``stream/coverage/<date>.json``) so the dashboard can show, honestly,
which minutes are covered, which were repaired, and which are still
missing — a missing day's summary means no closed session, not
completeness.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

from apps.market_gateway.minute_backfill import (
    BackfillRefused,
    MinuteBackfillClient,
    backfill_session,
    detect_gaps,
)
from apps.market_gateway.stream_collector import StreamCollector
from trading_lab.data.calendar import CalendarError, ET
from trading_lab.data.dev_root import DevStateRoot

__all__ = ["RunnerEvent", "SessionRunner", "StreamLifecycle"]

_COVERAGE_SCHEMA = "r10_coverage_summary_v1"


@dataclass(frozen=True)
class RunnerEvent:
    kind: str                        # PRE_OPEN | SESSION_START | IN_SESSION |
                                     # SESSION_END | CLOSED | NO_SESSION |
                                     # OUTSIDE_COVERAGE
    session_date: dt.date | None = None
    coverage: Mapping[str, Any] | None = None
    detail: str = ""


class StreamLifecycle(Protocol):
    """The runner's only contract with the stream: start/stop."""

    def start(self) -> None: ...
    def stop(self) -> None: ...


class SessionRunner:
    def __init__(
        self,
        calendar,                       # VersionedMarketCalendar-compatible
        stream_factory: Callable[[], StreamLifecycle],
        collector: StreamCollector,
        backfill_client: MinuteBackfillClient,
        state_root: DevStateRoot,
        *,
        clock: Callable[[], dt.datetime],
        symbols: tuple[str, ...] = ("SPY", "QQQ"),
    ) -> None:
        self._calendar = calendar
        self._stream_factory = stream_factory
        self._collector = collector
        self._backfill = backfill_client
        self._state_root = state_root
        self._clock = clock
        self._symbols = tuple(symbols)
        self._started = False
        self._stream: StreamLifecycle | None = None
        self._closed_day: dt.date | None = None

    # -- one lifecycle decision ------------------------------------------------

    def tick(self) -> RunnerEvent:
        now = self._clock()
        day = now.astimezone(ET).date()
        try:
            session = self._calendar.session(day)
        except CalendarError as exc:
            return RunnerEvent("OUTSIDE_COVERAGE", day, detail=str(exc))
        if not session.is_trading_day:
            return RunnerEvent("NO_SESSION", day)
        if self._closed_day == day:
            return RunnerEvent("CLOSED", day)
        open_utc = session.open_utc()
        close_utc = session.close_utc()
        if open_utc is None or close_utc is None:
            return RunnerEvent("NO_SESSION", day)
        if now < open_utc:
            return RunnerEvent("PRE_OPEN", day)
        if now < close_utc:
            if not self._started:
                self._stream = self._stream_factory()
                self._stream.start()
                self._started = True
                return RunnerEvent("SESSION_START", day)
            return RunnerEvent("IN_SESSION", day)
        return self._close_sweep(session, day, now)

    # -- the close sweep ---------------------------------------------------------

    def _close_sweep(self, session, day: dt.date,
                     now: dt.datetime) -> RunnerEvent:
        if self._started and self._stream is not None:
            self._stream.stop()
            self._started = False
        self._closed_day = day
        expected_total: int | None
        try:
            report = backfill_session(self._collector.store, self._backfill,
                                      session, self._symbols,
                                      received_at_utc=now)
            after = detect_gaps(self._collector.store, session, self._symbols,
                                asof_utc=now)
            expected_total = after.expected_total
            summary: dict[str, Any] = {
                "schema": _COVERAGE_SCHEMA,
                "session_date": day.isoformat(),
                "closed_at": now.isoformat(),
                "expected_total": expected_total,
                "covered_minutes": dict(after.covered_minutes),
                "backfilled": report.bars_backfilled,
                "overdelivered_skipped": report.overdelivered_skipped,
                "requests_spent": report.requests_spent,
                "still_missing": dict(report.still_missing),
                "backfill_refused": None,
            }
        except (BackfillRefused, OSError) as exc:
            # guard refusal or transport outage mid-sweep: coverage stays
            # honest — the refusal is recorded, gaps remain visibly missing
            gaps = detect_gaps(self._collector.store, session, self._symbols,
                               asof_utc=now)
            summary = {
                "schema": _COVERAGE_SCHEMA,
                "session_date": day.isoformat(),
                "closed_at": now.isoformat(),
                "expected_total": gaps.expected_total,
                "covered_minutes": dict(gaps.covered_minutes),
                "backfilled": 0,
                "overdelivered_skipped": 0,
                "requests_spent": 0,
                "still_missing": {s: len(v) for s, v in gaps.missing.items()},
                "backfill_refused": str(exc),
            }
        path = self._state_root.resolve(f"stream/coverage/{day.isoformat()}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, sort_keys=True, indent=2),
                        encoding="utf-8")
        return RunnerEvent("SESSION_END", day, coverage=summary)
