"""A4 session runner: calendar-driven start/stop with a close sweep
(completeness → budget-capped backfill → persisted coverage summary).

Pure step function over an injected clock — no threads. The stream
handle is a start/stop lifecycle seam; pumping the stream itself is the
integration script's job (Task 6).
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any

import pytest

from apps.market_gateway.minute_backfill import (
    AUTH_A_RT_DAILY_REST_CAP,
    BackfillBudget,
    MinuteBackfillClient,
    expected_minute_slots,
)
from apps.market_gateway.stream_collector import StreamCollector
from apps.market_gateway.stream_session_runner import SessionRunner
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.calendar import CalendarError
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.historical_calendar import CalendarSupply, VersionedMarketCalendar

UTC = dt.timezone.utc
RETRIEVED = dt.datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
OCT30 = dt.date(2026, 10, 30)          # EDT full session
NOV2 = dt.date(2026, 11, 2)            # EST full session (DST ended 11-01)
THANKSGIVING = dt.date(2026, 11, 26)   # holiday
XMAS_EVE_HALF = dt.date(2026, 12, 24)  # half day (13:00 ET close)


def _supply() -> CalendarSupply:
    return CalendarSupply(
        version="runner-test-v1", source="runner-tests",
        source_url="https://example.invalid/runner-calendar",
        retrieved_utc=RETRIEVED,
        valid_from=dt.date(2026, 10, 1), valid_until=dt.date(2026, 12, 31),
        holidays=frozenset({THANKSGIVING}),
        half_days=frozenset({XMAS_EVE_HALF}))


class FakeClock:
    def __init__(self, start: dt.datetime) -> None:
        self._now = start

    def now(self) -> dt.datetime:
        return self._now

    def advance_to(self, moment: dt.datetime) -> None:
        self._now = moment

    def advance_rel(self, seconds: float) -> None:
        self._now += dt.timedelta(seconds=seconds)


class FakeStream:
    def __init__(self) -> None:
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def stop(self) -> None:
        self.stops += 1


class FakeTransport:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = list(pages)
        self.calls: list[dict[str, Any]] = []

    def get_json(self, *, host: str, path: str,
                 params: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(params))
        if not self._pages:
            raise AssertionError("transport consulted beyond pages")
        return self._pages.pop(0)


def _state_root(tmp_path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True, exist_ok=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _live_bar(symbol: str, minute_open: dt.datetime) -> MarketBar:
    base = Decimal("600.00")
    return MarketBar(
        asset_id=symbol, ts_event_utc=minute_open,
        ts_available_utc=minute_open + dt.timedelta(minutes=1),
        interval="1m", open=base, high=base + Decimal("0.05"),
        low=base - Decimal("0.05"), close=base + Decimal("0.02"),
        volume=Decimal("12500"),
        source="alpaca_iex", adjustment=AdjustmentKind.RAW, quality="OK")


def _bar_row(symbol: str, minute_open: dt.datetime) -> dict[str, str]:
    return {"t": minute_open.isoformat().replace("+00:00", "Z"),
            "o": "600.00", "h": "600.05", "l": "599.95", "c": "600.02",
            "v": "12500"}


def _backfill_client(state_root, clock: FakeClock,
                     pages: list[dict[str, Any]]) -> MinuteBackfillClient:
    return MinuteBackfillClient(
        FakeTransport(pages),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=clock.now, sleep=clock.advance_rel,
        max_bars_per_page=10000)


def _runner(state_root: DevStateRoot, clock: FakeClock, stream: FakeStream,
            backfill: MinuteBackfillClient, *, store: MinuteBarStore | None = None):
    store = store if store is not None else MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY",))
    calendar = VersionedMarketCalendar.from_supply(_supply())
    runner = SessionRunner(calendar, lambda: stream, collector, backfill,
                           state_root, clock=clock.now, symbols=("SPY",))
    return runner, store, calendar


def _fill_session(store: MinuteBarStore, calendar,
                  day: dt.date, skip: frozenset[int] = frozenset()) -> None:
    session = calendar.session(day)
    for i, slot in enumerate(expected_minute_slots(session)):
        if i in skip:
            continue
        store.append(_live_bar("SPY", slot))


def test_lifecycle_walk_full_day(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 12, 0, tzinfo=UTC))
    stream = FakeStream()
    _cal_probe = VersionedMarketCalendar.from_supply(_supply())
    store = MinuteBarStore()
    _fill_session(store, _cal_probe, OCT30)          # complete session: no wire
    runner, _store, _cal = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []),
                                   store=store)
    # 12:00 UTC = 08:00 EDT — before the 13:30 UTC open
    assert runner.tick().kind == "PRE_OPEN"
    clock.advance_to(dt.datetime(2026, 10, 30, 13, 30, tzinfo=UTC))
    assert runner.tick().kind == "SESSION_START"
    assert stream.starts == 1
    # mid-session ticks are idempotent
    clock.advance_to(dt.datetime(2026, 10, 30, 14, 0, tzinfo=UTC))
    assert runner.tick().kind == "IN_SESSION"
    assert stream.starts == 1
    # close: 16:00 EDT = 20:00 UTC
    clock.advance_to(dt.datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    assert runner.tick().kind == "SESSION_END"
    assert stream.stops == 1
    clock.advance_to(dt.datetime(2026, 10, 30, 20, 30, tzinfo=UTC))
    assert runner.tick().kind == "CLOSED"
    assert stream.starts == 1 and stream.stops == 1


def test_runtime_nowire_backfill_close_sweep_writes_honest_coverage(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Found live (2026-12-09→10): the runtime's production backfill
    stub implemented only ``fetch_missing`` — a method the sweep never
    calls — so the 21:00Z close sweep died on ``AttributeError`` and the
    runtime's own daily coverage summary never existed. With the full
    client surface, the sweep must SUCCEED and write the honest
    all-missing summary (backfilled=0, still_missing=real gaps)."""
    from apps.r10_runtime.runtime import _NoWireBackfill

    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    stream = FakeStream()
    runner, store, calendar = _runner(state_root, clock, stream,
                                      _NoWireBackfill())
    event = runner.tick()   # clock sits at the close: sweep fires now
    assert event.kind == "SESSION_END"
    coverage = event.coverage
    assert coverage["backfilled"] == 0
    assert coverage["still_missing"] == {"SPY": 390}   # helper wires SPY only
    doc = json.loads(
        state_root.resolve(f"stream/coverage/{OCT30.isoformat()}.json")
        .read_text(encoding="utf-8"))
    assert doc["backfill_error"] is None
    assert doc["backfilled"] == 0
    assert doc["requests_spent"] == 0


def test_close_sweep_backfills_gap_and_writes_coverage(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    stream = FakeStream()
    runner, store, calendar = _runner(state_root, clock, stream,
                                      _backfill_client(state_root, clock, []))
    session = calendar.session(OCT30)
    # live-ingest the whole session minus minutes 7 and 8
    for i, slot in enumerate(expected_minute_slots(session)):
        if i in (7, 8):
            continue
        store.append(_live_bar("SPY", slot))
    missing = [session.open_utc() + dt.timedelta(minutes=m) for m in (7, 8)]
    pages = [{"symbol": "SPY", "bars": [_bar_row("SPY", s) for s in missing],
              "next_page_token": None}]
    runner2 = SessionRunner(calendar, lambda: stream, _collector_of(store, state_root),
                            _backfill_client(state_root, clock, pages),
                            state_root, clock=clock.now, symbols=("SPY",))
    event = runner2.tick()
    assert event.kind == "SESSION_END"
    coverage = event.coverage
    assert coverage["expected_total"] == 390
    assert coverage["backfilled"] == 2
    assert coverage["covered_minutes"] == {"SPY": 390}
    assert coverage["still_missing"] == {"SPY": 0}
    doc = json.loads(
        state_root.resolve(f"stream/coverage/{OCT30.isoformat()}.json")
        .read_text(encoding="utf-8"))
    assert doc["schema"] == "r10_coverage_summary_v1"
    assert doc["backfilled"] == 2


def _collector_of(store: MinuteBarStore, state_root: DevStateRoot) -> StreamCollector:
    collector = StreamCollector(store, state_root, symbols=("SPY",))
    return collector


def test_half_day_session_window(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 24, 18, 0, tzinfo=UTC))
    stream = FakeStream()
    _cal_probe = VersionedMarketCalendar.from_supply(_supply())
    store = MinuteBarStore()
    _fill_session(store, _cal_probe, XMAS_EVE_HALF)   # complete half day
    runner, _store, _cal = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []),
                                   store=store)
    # 18:00 UTC = 13:00 EST = half-day close
    event = runner.tick()
    assert event.kind == "SESSION_END"
    assert event.coverage["expected_total"] == 210


def test_dst_crossing_two_days(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 13, 30, tzinfo=UTC))
    stream = FakeStream()
    _cal_probe = VersionedMarketCalendar.from_supply(_supply())
    store = MinuteBarStore()
    _fill_session(store, _cal_probe, OCT30)
    _fill_session(store, _cal_probe, NOV2)
    runner, _store, _cal = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []),
                                   store=store)
    # Oct 30 (EDT): open 13:30 UTC, close 20:00 UTC
    assert runner.tick().kind == "SESSION_START"
    clock.advance_to(dt.datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    assert runner.tick().kind == "SESSION_END"
    # Nov 2 (EST, offset shifted by DST): open 14:30 UTC, close 21:00 UTC
    clock.advance_to(dt.datetime(2026, 11, 2, 14, 0, tzinfo=UTC))
    assert runner.tick().kind == "PRE_OPEN"   # 14:00 UTC is 09:00 EST
    clock.advance_to(dt.datetime(2026, 11, 2, 14, 30, tzinfo=UTC))
    assert runner.tick().kind == "SESSION_START"
    clock.advance_to(dt.datetime(2026, 11, 2, 21, 0, tzinfo=UTC))
    assert runner.tick().kind == "SESSION_END"


def test_holiday_is_no_session(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 11, 26, 15, 0, tzinfo=UTC))
    stream = FakeStream()
    runner, _store, _cal = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []))
    assert runner.tick().kind == "NO_SESSION"
    assert stream.starts == 0


def test_outside_calendar_supply_refuses(tmp_path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2027, 1, 4, 15, 0, tzinfo=UTC))
    stream = FakeStream()
    runner, _store, _cal = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []))
    event = runner.tick()
    assert event.kind == "OUTSIDE_COVERAGE"   # supply ends 2026-12-31


# ---- review-fix regressions (2026-12-08 findings #4 #7) ----

def test_mid_sweep_failure_records_truthful_spend(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SPY repairs fine; QQQ's transport fails twice (both failed wire
    intents debit the ledger). The coverage summary must record the REAL
    spend and the REAL partial backfill — never a false-zero report."""
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    stream = FakeStream()
    runner, store, calendar = _runner(state_root, clock, stream,
                                      _backfill_client(state_root, clock, []))
    session = calendar.session(OCT30)
    for i, slot in enumerate(expected_minute_slots(session)):
        if i in (7, 8):
            continue
        store.append(_live_bar("SPY", slot))
    missing = [session.open_utc() + dt.timedelta(minutes=m) for m in (7, 8)]
    good_pages = [{"symbol": "SPY", "bars": [_bar_row("SPY", s) for s in missing],
                   "next_page_token": None}]

    class _HalfBroken(FakeTransport):
        """SPY page succeeds; every later call raises (both QQQ intents)."""
        def get_json(self, *, host, path, params):
            if self._pages:
                return super().get_json(host=host, path=path, params=params)
            raise OSError("scripted outage mid-sweep")

    backfill = MinuteBackfillClient(
        _HalfBroken(good_pages),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=clock.now, sleep=clock.advance_rel,
        max_bars_per_page=10000)
    runner2 = SessionRunner(calendar, lambda: stream,
                            _collector_of(store, state_root), backfill,
                            state_root, clock=clock.now, symbols=("SPY", "QQQ"))
    event = runner2.tick()
    assert event.kind == "SESSION_END"
    coverage = event.coverage
    assert coverage["requests_spent"] == 3        # 1 SPY + 2 failed QQQ intents
    assert coverage["backfilled"] == 2            # SPY's real repair
    assert coverage["covered_minutes"]["SPY"] == 390
    assert coverage["covered_minutes"]["QQQ"] == 0
    assert coverage["backfill_error"] is not None
    doc = json.loads(
        state_root.resolve(f"stream/coverage/{OCT30.isoformat()}.json")
        .read_text(encoding="utf-8"))
    assert doc["requests_spent"] == 3


def test_missed_close_day_rollover_stops_stream_and_sweeps(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runner down across a close (crash/restart): the next tick AFTER the
    missed close must stop the stale stream, sweep the MISSED day honestly,
    and only then start the new day."""
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 13, 30, tzinfo=UTC))
    stream = FakeStream()
    _cal_probe = VersionedMarketCalendar.from_supply(_supply())
    store = MinuteBarStore()
    _fill_session(store, _cal_probe, OCT30)
    _fill_session(store, _cal_probe, NOV2)
    runner, _s, calendar = _runner(state_root, clock, stream,
                                   _backfill_client(state_root, clock, []),
                                   store=store)
    assert runner.tick().kind == "SESSION_START"   # day 1 open
    # the runner goes away until day 2's open — close was MISSED
    clock.advance_to(dt.datetime(2026, 11, 2, 14, 30, tzinfo=UTC))
    event = runner.tick()
    assert event.kind == "SESSION_END"
    assert event.session_date == OCT30            # the MISSED day is swept
    assert stream.stops == 1
    assert (state_root.resolve(f"stream/coverage/{OCT30.isoformat()}.json")
            .exists())
    # only now does day 2 start
    assert runner.tick().kind == "SESSION_START"
    assert stream.starts == 2


def test_naive_clock_refused_fail_closed(tmp_path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _state_root(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 10, 30, 14, 30, 0))   # NAIVE
    stream = FakeStream()
    runner, _s, _c = _runner(state_root, clock, stream,
                             _backfill_client(state_root, clock, []))
    with pytest.raises(CalendarError):
        runner.tick()
