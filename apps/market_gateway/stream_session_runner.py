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
from trading_lab.data.calendar import CalendarError, ET, MarketCalendar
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
        self._active_day: dt.date | None = None

    # -- one lifecycle decision ------------------------------------------------

    def tick(self) -> RunnerEvent:
        # to_et refuses naive datetimes fail-closed: a naive clock would
        # otherwise be silently read in the OS-local timezone, shifting
        # every session window by hours
        now = MarketCalendar.to_et(self._clock()).astimezone(ET)
        day = now.date()
        try:
            session = self._calendar.session(day)
        except CalendarError as exc:
            return RunnerEvent("OUTSIDE_COVERAGE", day, detail=str(exc))
        if not session.is_trading_day:
            return RunnerEvent("NO_SESSION", day)
        if self._closed_day == day:
            return RunnerEvent("CLOSED", day)
        # a stream started on a PREVIOUS day and never stopped (runner was
        # down across a close) must be stopped and that day swept BEFORE
        # the new day is evaluated — a left-open WS would exhaust the
        # vendor's 1-connection-per-key limit on the next session
        if self._started and self._active_day is not None \
                and day != self._active_day:
            missed_day = self._active_day
            try:
                missed_session = self._calendar.session(missed_day)
            except CalendarError as exc:
                self._stop_stream()
                return RunnerEvent("SESSION_END", missed_day,
                                   detail=f"missed close, sweep refused: {exc}")
            return self._close_sweep(missed_session, missed_day, now)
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
                self._active_day = day
                return RunnerEvent("SESSION_START", day)
            return RunnerEvent("IN_SESSION", day)
        return self._close_sweep(session, day, now)

    def _stop_stream(self) -> None:
        if self._started and self._stream is not None:
            self._stream.stop()
        self._started = False
        self._stream = None
        self._active_day = None

    # -- the close sweep ---------------------------------------------------------

    def _close_sweep(self, session, day: dt.date,
                     now: dt.datetime) -> RunnerEvent:
        self._stop_stream()
        self._closed_day = day
        try:
            gaps_before = detect_gaps(self._collector.store, session,
                                      self._symbols, asof_utc=now)
        except CalendarError:
            gaps_before = None
        spent_before = self._backfill.requests_spent
        try:
            report = backfill_session(self._collector.store, self._backfill,
                                      session, self._symbols,
                                      received_at_utc=now)
            after = detect_gaps(self._collector.store, session, self._symbols,
                                asof_utc=now)
            summary: dict[str, Any] = {
                "schema": _COVERAGE_SCHEMA,
                "session_date": day.isoformat(),
                "closed_at": now.isoformat(),
                "expected_total": after.expected_total,
                "covered_minutes": dict(after.covered_minutes),
                "backfilled": report.bars_backfilled,
                "overdelivered_skipped": report.overdelivered_skipped,
                "requests_spent": self._backfill.requests_spent - spent_before,
                "still_missing": dict(report.still_missing),
                "backfill_error": None,
            }
        except (BackfillRefused, OSError) as exc:
            # guard refusal or transport outage mid-sweep: coverage stays
            # honest — the refusal is recorded with the REAL partial spend
            # (failed wire intents already debited the ledger) and the REAL
            # repair count; a false zero would corrupt the operator's view
            gaps = detect_gaps(self._collector.store, session, self._symbols,
                               asof_utc=now)
            backfilled_actual: int = 0
            if gaps_before is not None:
                backfilled_actual = sum(
                    max(len(gaps_before.missing[s]) - len(gaps.missing[s]), 0)
                    for s in self._symbols)
            summary = {
                "schema": _COVERAGE_SCHEMA,
                "session_date": day.isoformat(),
                "closed_at": now.isoformat(),
                "expected_total": gaps.expected_total,
                "covered_minutes": dict(gaps.covered_minutes),
                "backfilled": backfilled_actual,
                "overdelivered_skipped": 0,
                "requests_spent": self._backfill.requests_spent - spent_before,
                "still_missing": {s: len(v) for s, v in gaps.missing.items()},
                "backfill_error": str(exc),
            }
        path = self._state_root.resolve(f"stream/coverage/{day.isoformat()}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, sort_keys=True, indent=2),
                        encoding="utf-8")
        return RunnerEvent("SESSION_END", day, coverage=summary)
