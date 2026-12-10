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
from decimal import Decimal
from typing import Any, Callable, Mapping, Protocol

from apps.market_gateway.minute_backfill import (
    BackfillRefused,
    MinuteBackfillClient,
    backfill_session,
    detect_gaps,
)
from apps.market_gateway.stream_collector import StreamCollector
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import canonical_interval
from trading_lab.data.calendar import CalendarError, ET, MarketCalendar
from trading_lab.data.dev_root import DevStateRoot

__all__ = ["RunnerEvent", "SessionRunner", "StreamLifecycle"]

_COVERAGE_SCHEMA = "r10_coverage_summary_v1"
_RECOVERY_LOOKBACK_DAYS = 7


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

    @property
    def session_active(self) -> bool:
        """True while the runner holds an open session stream (between
        SESSION_START and the close sweep). The caller pumps only while
        this is true — pumping a closed-session stream lazily reconnects
        it and defeats the close-time stop (found live 12-09→10)."""
        return self._started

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
                     now: dt.datetime, *,
                     recovered: bool = False,
                     hydrated: int = 0) -> RunnerEvent:
        # stop the stream ONLY when the swept day is the active session's
        # day: a restart-recovery sweep of a PAST day must leave today's
        # live session untouched (found in tests 2026-12-10 — the
        # unconditional stop killed the just-started session)
        if self._active_day == day:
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
                "recovered_after_restart": recovered,
                "hydrated_from_disk": hydrated,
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
                "recovered_after_restart": recovered,
                "hydrated_from_disk": hydrated,
            }
        path = self._state_root.resolve(f"stream/coverage/{day.isoformat()}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, sort_keys=True, indent=2),
                        encoding="utf-8")
        return RunnerEvent("SESSION_END", day, coverage=summary)

    # -- restart recovery ----------------------------------------------------------

    def sweep_missed_close(self, now: dt.datetime) -> RunnerEvent | None:
        """Restart-recovery sweep (12-09→10 incident): when this process
        was (re)started AFTER a session close whose coverage summary
        never landed, sweep that most recent past trading day from the
        bars persisted on disk (a fresh process holds no bars in memory).

        Exactly-once per day via the summary file's existence; the
        summary is marked ``recovered_after_restart`` with the REAL
        sweep instant — recovery timing is never disguised as an
        on-close sweep. Each call sweeps the NEXT uncovered session
        scanning backwards (already-covered days are skipped), so the
        caller's tick loop cascades until every uncovered trading day
        inside the calendar supply carries its own honest summary (a
        day with no persisted bars file sweeps as all-missing, never as
        covered). None once the walk finds nothing left to repair.

        Lookback window: at most ``_RECOVERY_LOOKBACK_DAYS`` calendar
        days before ``now`` — recovery exists for the recent-incident
        pattern (a runtime down across a close), not for rewriting the
        system's whole pre-deployment history; older holes stay with
        the operator's coverage verifier."""
        day = now.astimezone(ET).date()
        oldest = day - dt.timedelta(days=_RECOVERY_LOOKBACK_DAYS)
        for _ in range(10):
            day -= dt.timedelta(days=1)
            if day < oldest:
                return None
            try:
                session = self._calendar.session(day)
            except CalendarError:
                return None   # outside calendar supply — nothing older is ours
            if not session.is_trading_day:
                continue
            close_utc = session.close_utc()
            if close_utc is None or close_utc >= now:
                continue
            path = self._state_root.resolve(
                f"stream/coverage/{day.isoformat()}.json")
            if path.exists():
                continue
            hydrated = _hydrate_persisted_bars(
                self._collector.store, self._state_root, day)
            return self._close_sweep(session, day, now,
                                     recovered=True, hydrated=hydrated)
        return None


def _parse_utc_row(raw: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"NAIVE_TIMESTAMP: {raw!r} carries no UTC offset")
    return parsed.astimezone(dt.timezone.utc)


def _hydrate_persisted_bars(store, state_root: DevStateRoot,
                            day: dt.date) -> int:
    """Load a session day's persisted ``stream/bars/<date>.jsonl`` rows
    into the in-memory store (a restarted process holds no bars). One
    row = one contract bar exactly as the runtime's bar persistence
    wrote it; the interval is normalized through ``canonical_interval``
    so REST-backfill rows (``1Min`` on disk) count alongside realtime
    rows (``1m``) in the sweep's covered minutes; a malformed line is
    skipped — its minute then shows as honestly missing in the sweep's
    covered count. Returns the loaded bar count."""
    path = state_root.resolve(f"stream/bars/{day.isoformat()}.jsonl")
    if not path.exists():
        return 0
    loaded = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            bar = MarketBar.model_validate({
                "asset_id": row["asset_id"],
                "ts_event_utc": _parse_utc_row(row["ts_event_utc"]),
                "ts_available_utc": _parse_utc_row(row["ts_available_utc"]),
                "interval": canonical_interval(row["interval"]),
                "open": Decimal(row["open"]),
                "high": Decimal(row["high"]),
                "low": Decimal(row["low"]),
                "close": Decimal(row["close"]),
                "volume": Decimal(row["volume"]),
                "source": row["source"],
                "adjustment": AdjustmentKind(row["adjustment"]),
                "quality": row["quality"],
            })
        except (ValueError, KeyError, TypeError):
            continue
        store.append(bar)
        loaded += 1
    return loaded
