"""REALTIME_STREAM_OFFLINE_GATE scenario: one deterministic OFFLINE
drive across two trading sessions (2026-12-07/08), exercising:

- calendar-driven start/stop (SessionRunner) with EST-correct windows,
- the reconnect/backoff/auth state machine (one scripted connection
  drop mid-session, auto-resubscribe),
- duplicate and late-revision deliveries into MinuteBarStore admission,
- cross-day recovery via the fail-closed checkpoint (fresh store),
- close sweeps with budget-capped REST gap repair (scripted transport),
- A3 integration: aggregate() 5/15/30/60m + completeness() over the
  two-session merged history view.

OFFLINE SIMULATION — every transport here is scripted; this module must
never be presented as a real-time or live-vendor run. Both the gate
test and the demo/evidence script drive exactly this scenario, so the
committed evidence numbers are the test's numbers.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Callable

from apps.market_gateway.aggregate import aggregate, completeness
from apps.market_gateway.minute_backfill import (
    AUTH_A_RT_DAILY_REST_CAP,
    BackfillBudget,
    MinuteBackfillClient,
    detect_gaps,
)
from apps.market_gateway.stream_collector import StreamCollector
from apps.market_gateway.stream_sdk_lock import verify_sdk_lock
from apps.market_gateway.stream_session_runner import SessionRunner
from apps.market_gateway.stream_transport import (
    ReconnectingStream,
    StreamConfig,
    StreamMessage,
)
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot, require_sandbox_root
from trading_lab.data.historical_calendar import CalendarSupply, VersionedMarketCalendar

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 7)
DAY2 = dt.date(2026, 12, 8)
SYMBOLS = ("SPY", "QQQ")


def build_supply() -> CalendarSupply:
    return CalendarSupply(
        version="gate-scenario-v1", source="gate-scenario",
        source_url="https://example.invalid/r10-gate-calendar",
        retrieved_utc=dt.datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        valid_from=dt.date(2026, 12, 1), valid_until=dt.date(2026, 12, 31),
        holidays=frozenset(), half_days=frozenset())


class GateClock:
    def __init__(self, start: dt.datetime) -> None:
        self._now = start

    def now(self) -> dt.datetime:
        return self._now

    def advance_to(self, moment: dt.datetime) -> None:
        self._now = moment

    def advance_rel(self, seconds: float) -> None:
        self._now += dt.timedelta(seconds=seconds)


class ScriptedTransport:
    """Scripted vendor seam: one script per (re)connection."""

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.subscribes: list[tuple[tuple[str, ...], str]] = []
        self.closed = False

    @property
    def exhausted(self) -> bool:
        return not self._script

    def poll(self) -> StreamMessage | None:
        if not self._script:
            return None
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def subscribe(self, symbols: tuple[str, ...], feed: str) -> None:
        self.subscribes.append((tuple(symbols), feed))

    def close(self) -> None:
        self.closed = True


def _status(state: str, at: dt.datetime) -> StreamMessage:
    return StreamMessage(kind="status", payload={"state": state},
                         received_at=at)


def _bar_msg(symbol: str, minute_open: dt.datetime, received_at: dt.datetime,
             *, close: Decimal | None = None) -> StreamMessage:
    base = Decimal("600.00") if symbol == "SPY" else Decimal("520.00")
    close = close if close is not None else base + Decimal("0.02")
    return StreamMessage(
        kind="bar",
        payload={"symbol": symbol, "timestamp": minute_open.isoformat(),
                 "open": str(base), "high": str(base + Decimal("0.05")),
                 "low": str(base - Decimal("0.05")), "close": str(close),
                 "volume": "12500"},
        received_at=received_at)


def _minute(day_open: dt.datetime, index: int) -> dt.datetime:
    return day_open + dt.timedelta(minutes=index)


def _backfill_transport(pages: list[dict[str, Any]]) -> Any:
    class _T:
        def __init__(self, pages: list[dict[str, Any]]) -> None:
            self._pages = list(pages)
            self.calls: list[dict[str, Any]] = []

        def get_json(self, *, host: str, path: str,
                     params: dict[str, Any]) -> dict[str, Any]:
            self.calls.append(dict(params))
            if not self._pages:
                raise OSError("scripted transport outage")
            return self._pages.pop(0)

    return _T(pages)


def _rest_rows(symbol: str, slots: list[dt.datetime]) -> list[dict[str, str]]:
    rows = []
    for slot in slots:
        base = Decimal("600.00") if symbol == "SPY" else Decimal("520.00")
        rows.append({"t": slot.isoformat(), "o": str(base),
                     "h": str(base + Decimal("0.05")),
                     "l": str(base - Decimal("0.05")),
                     "c": str(base + Decimal("0.02")), "v": "12500"})
    return rows


class _Handle:
    """Runner lifecycle seam around a ReconnectingStream: stop() closes
    the real transport — a left-open WS would exhaust the vendor's
    1-connection-per-key limit on the next session."""

    def __init__(self, stream: ReconnectingStream) -> None:
        self._stream = stream
        self.active = False

    def start(self) -> None:
        self.active = True

    def stop(self) -> None:
        self.active = False
        self._stream.stop("SESSION_END")

    def pump_until_exhausted(self, transport: ScriptedTransport) -> int:
        steps = 0
        while self.active:
            if transport.exhausted:
                break
            if not self._stream.step():
                break
            steps += 1
        return steps


def run_two_session_gate(state_root: DevStateRoot) -> dict[str, Any]:
    # D1 (2026-12-09): this scenario drives INJECTED-CLOCK simulated
    # sessions and writes coverage/checkpoint state — the real state root
    # is refused before any write (the 12-08 corruption path).
    require_sandbox_root(state_root,
                         context="run_two_session_gate (simulated sessions)")
    calendar = VersionedMarketCalendar.from_supply(build_supply())
    session1 = calendar.session(DAY1)
    session2 = calendar.session(DAY2)
    day1_open = session1.open_utc()
    day2_open = session2.open_utc()
    assert day1_open is not None and day2_open is not None

    clock = GateClock(day1_open - dt.timedelta(minutes=60))

    # ---- day 1 ------------------------------------------------------------
    store1 = MinuteBarStore()
    collector1 = StreamCollector(store1, state_root, symbols=SYMBOLS)
    first = ScriptedTransport([
        _status("authenticated", clock.now()),
        _status("subscribed", clock.now()),
        *[msg for i in range(100) for msg in (
            _bar_msg("SPY", _minute(day1_open, i),
                     _minute(day1_open, i) + dt.timedelta(minutes=1, seconds=2)),
            _bar_msg("QQQ", _minute(day1_open, i),
                     _minute(day1_open, i) + dt.timedelta(minutes=1, seconds=2)),
        )],
        OSError("scripted connection drop"),
    ])
    second = ScriptedTransport([
        _status("authenticated", clock.now()),
        _status("subscribed", clock.now()),
        *[msg for i in range(100, 200) for msg in (
            _bar_msg("SPY", _minute(day1_open, i),
                     _minute(day1_open, i) + dt.timedelta(minutes=1, seconds=2)),
            _bar_msg("QQQ", _minute(day1_open, i),
                     _minute(day1_open, i) + dt.timedelta(minutes=1, seconds=2)),
        )],
        # duplicate re-delivery of minute 50 (identical payload)
        _bar_msg("SPY", _minute(day1_open, 50),
                 _minute(day1_open, 50) + dt.timedelta(minutes=1, seconds=2)),
        _bar_msg("QQQ", _minute(day1_open, 50),
                 _minute(day1_open, 50) + dt.timedelta(minutes=1, seconds=2)),
        # late revision of minute 51: corrected close, delivered late
        _bar_msg("SPY", _minute(day1_open, 51),
                 _minute(day1_open, 53) + dt.timedelta(minutes=1, seconds=2),
                 close=Decimal("601.11")),
        _bar_msg("QQQ", _minute(day1_open, 51),
                 _minute(day1_open, 53) + dt.timedelta(minutes=1, seconds=2),
                 close=Decimal("521.11")),
        # premature frame: minute 200 (gap territory) delivered BEFORE its
        # own close — audited in the store, never visible, never watermarks
        _bar_msg("SPY", _minute(day1_open, 200),
                 _minute(day1_open, 199) + dt.timedelta(seconds=30)),
        # future-stamped frame (vendor clock skew): event 110 minutes ahead
        # of receipt — refused before contract construction, monitor-audited
        _bar_msg("SPY", _minute(day1_open, 250),
                 _minute(day1_open, 140)),
    ])
    scripts = [first, second]
    stream = ReconnectingStream(
        StreamConfig(symbols=SYMBOLS, backoff_base_s=1.0, max_reconnects=8),
        lambda: scripts.pop(0),
        clock=clock.now, sleep=clock.advance_rel,
        pump=collector1.handle)
    handle = _Handle(stream)
    # close-sweep repair pages: minutes 200..389 per symbol (1 request each)
    day1_missing = [_minute(day1_open, i) for i in range(200, 390)]
    backfill1 = MinuteBackfillClient(
        _backfill_transport([
            {"symbol": "SPY", "bars": _rest_rows("SPY", day1_missing),
             "next_page_token": None},
            {"symbol": "QQQ", "bars": _rest_rows("QQQ", day1_missing),
             "next_page_token": None},
        ]),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=clock.now, sleep=clock.advance_rel)
    runner1 = SessionRunner(calendar, lambda: handle, collector1, backfill1,
                            state_root, clock=clock.now, symbols=SYMBOLS)
    assert runner1.tick().kind == "PRE_OPEN"
    clock.advance_to(day1_open)
    assert runner1.tick().kind == "SESSION_START"
    pumped1 = handle.pump_until_exhausted(first)
    # reconnect happened inside the pump: exhaust the second script too
    while stream.state.value != "SUBSCRIBED" or not second.exhausted:
        if not stream.step():
            break
        pumped1 += 1
        if second.exhausted and stream.stats.reconnects >= 1:
            break
    day1_monitor = collector1.monitor.snapshot()
    clock.advance_to(session1.close_utc())
    end1 = runner1.tick()
    assert end1.kind == "SESSION_END"
    collector1.save_checkpoint()
    day1_coverage = dict(end1.coverage or {})
    day1_stats = stream.stats

    # repair results: backfilled minutes 200..389 (both symbols), 1 request each
    repaired1 = detect_gaps(store1, session1, SYMBOLS,
                            asof_utc=session1.close_utc())

    # ---- day 2 (fresh store; cross-day recovery via checkpoint) -----------
    clock.advance_to(day2_open - dt.timedelta(minutes=60))
    store2 = MinuteBarStore()
    collector2 = StreamCollector(store2, state_root, symbols=SYMBOLS)
    watermarks = collector2.restore_checkpoint()
    restored = collector2.checkpoint_loaded
    day2_transport = ScriptedTransport([
        _status("authenticated", clock.now()),
        _status("subscribed", clock.now()),
        *[msg for i in range(290) for msg in (
            _bar_msg("SPY", _minute(day2_open, i),
                     _minute(day2_open, i) + dt.timedelta(minutes=1, seconds=2)),
            _bar_msg("QQQ", _minute(day2_open, i),
                     _minute(day2_open, i) + dt.timedelta(minutes=1, seconds=2)),
        )],
    ])
    day2_scripts = [day2_transport]
    stream2 = ReconnectingStream(
        StreamConfig(symbols=SYMBOLS), lambda: day2_scripts.pop(0),
        clock=clock.now, sleep=clock.advance_rel,
        pump=collector2.handle)
    handle2 = _Handle(stream2)
    # close-sweep repair pages: minutes 290..389 per symbol
    day2_missing = [_minute(day2_open, i) for i in range(290, 390)]
    backfill2 = MinuteBackfillClient(
        _backfill_transport([
            {"symbol": "SPY", "bars": _rest_rows("SPY", day2_missing),
             "next_page_token": None},
            {"symbol": "QQQ", "bars": _rest_rows("QQQ", day2_missing),
             "next_page_token": None},
        ]),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=clock.now, sleep=clock.advance_rel)
    runner2 = SessionRunner(calendar, lambda: handle2, collector2, backfill2,
                            state_root, clock=clock.now, symbols=SYMBOLS)
    assert runner2.tick().kind == "PRE_OPEN"
    clock.advance_to(day2_open)
    assert runner2.tick().kind == "SESSION_START"
    handle2.pump_until_exhausted(day2_transport)
    clock.advance_to(session2.close_utc())
    end2 = runner2.tick()
    assert end2.kind == "SESSION_END"
    collector2.save_checkpoint()
    day2_coverage = dict(end2.coverage or {})

    # ---- A3 integration: aggregation + completeness over both days --------
    asof = session2.close_utc() + dt.timedelta(hours=1)
    aggregation: dict[str, int] = {}
    for interval in ("5m", "15m", "30m", "60m"):
        bars_spy = tuple(b for b in (*store1.history_view(asof),
                                     *store2.history_view(asof))
                         if b.asset_id == "SPY")
        aggregation[interval] = len(aggregate(bars_spy, to_interval=interval))
    completeness_out: dict[str, Any] = {}
    for symbol in SYMBOLS:
        completeness_out[symbol] = {}
        for label, store, session in (
                ("day1", store1, session1), ("day2", store2, session2)):
            bars = tuple(b for b in store.history_view(asof)
                         if b.asset_id == symbol)
            report = completeness(
                bars, window_start=session.open_utc(),
                window_end=session.close_utc())
            completeness_out[symbol][label] = {
                "expected_slots": report.expected_slots,
                "present_slots": report.present_slots,
                "missing_keys": len(report.missing_keys),
            }

    return {
        "label": "REALTIME_STREAM_OFFLINE_GATE",
        "offline": True,
        "sdk_lock": verify_sdk_lock(),
        "supply": {"version": build_supply().version,
                   "window": "2026-12-01..2026-12-31"},
        "day1": {
            "date": DAY1.isoformat(),
            "session": f"{day1_open.isoformat()}..{session1.close_utc().isoformat()}",
            "pumped_steps": pumped1,
            "stats": {"connects": day1_stats.connects,
                      "reconnects": day1_stats.reconnects,
                      "auth_timeouts": day1_stats.auth_timeouts,
                      "messages": day1_stats.messages},
            "monitor": {k: v for k, v in day1_monitor.items()},
            "coverage": day1_coverage,
            "checkpoint_watermarks": {k: v.isoformat()
                                      for k, v in watermarks.items()},
            "gaps_after_sweep": {s: len(repaired1.missing[s]) for s in SYMBOLS},
        },
        "day2": {
            "date": DAY2.isoformat(),
            "restored_from_checkpoint": restored,
            "coverage": day2_coverage,
        },
        "aggregation": aggregation,
        "completeness": completeness_out,
    }
