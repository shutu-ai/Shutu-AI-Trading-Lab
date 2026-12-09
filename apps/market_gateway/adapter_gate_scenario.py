"""REALTIME_SDK_ADAPTER_GATE scenario: the REAL alpaca adapter class
(``AlpacaDataStreamAdapter``) drives two offline sessions end-to-end
through the round-1 machinery (ReconnectingStream → StreamCollector →
SessionRunner → backfill → checkpoint), plus the authorization refusal
matrix. OFFLINE SIMULATION — fake SDK only; never cite as live.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
    AlpacaDataStreamAdapter,
)
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.minute_backfill import (
    AUTH_A_RT_DAILY_REST_CAP,
    BackfillBudget,
    MinuteBackfillClient,
)
from apps.market_gateway.stream_collector import StreamCollector
from apps.market_gateway.stream_sdk_lock import verify_sdk_lock
from apps.market_gateway.stream_session_runner import SessionRunner
from apps.market_gateway.stream_transport import ReconnectingStream, StreamConfig
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot, require_sandbox_root
from trading_lab.data.historical_calendar import CalendarSupply, VersionedMarketCalendar

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 8)
DAY2 = dt.date(2026, 12, 9)
SYMBOLS = ("SPY", "QQQ")


def build_supply() -> CalendarSupply:
    return CalendarSupply(
        version="adapter-gate-v1", source="adapter-gate",
        source_url="https://example.invalid/adapter-gate-calendar",
        retrieved_utc=dt.datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        valid_from=dt.date(2026, 12, 1), valid_until=dt.date(2026, 12, 31),
        holidays=frozenset(), half_days=frozenset())


def make_authorization(*, revoked: bool = False,
                       valid_until: dt.datetime | None = None) -> AdapterAuthorization:
    record = parse_authorization_record({
        "authorization_ref": "AUTH-A-RT-B1",
        "attested_by": "owner",
        "attested_at": "2026-12-08",
        "calendar_license_note": "batch-1 stream authorization",
        "scope": {"start": "2026-12-08", "end": "2027-03-08",
                  "symbols": ["SPY", "QQQ"], "feed": "iex", "timeframe": "1Min"},
    })
    return AdapterAuthorization(
        record, symbols=SYMBOLS, feed="iex",
        valid_from=dt.datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        valid_until=valid_until or dt.datetime(2027, 3, 8, tzinfo=UTC),
        revoked=revoked)


class GateClock:
    def __init__(self, start: dt.datetime) -> None:
        self._now = start

    def now(self) -> dt.datetime:
        return self._now

    def advance_to(self, moment: dt.datetime) -> None:
        self._now = moment

    def advance_rel(self, seconds: float) -> None:
        self._now += dt.timedelta(seconds=seconds)


class GateSdk:
    def __init__(self, frames: list[dict[str, Any]],
                 receipts: dict[str, list[str]] | None = None) -> None:
        self._frames = list(frames)
        self._receipts = receipts
        self.subscribed: list[tuple[str, str]] = []
        self.closed = False

    def subscribe_bars(self, handler, symbol: str, feed: str) -> None:
        self.subscribed.append((symbol, feed))
        self._handler = handler

    def subscription_receipts(self) -> dict[str, list[str]]:
        if self._receipts is not None:
            return self._receipts
        return {"bars": [s for s, _ in self.subscribed]}

    def next_frame(self):
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        self.closed = True


def _frame(symbol: str, minute_open: dt.datetime, *,
           close: str = "600.20", kind: str = "bar") -> dict[str, Any]:
    open_ = Decimal(close) - Decimal("0.20")
    return {"kind": kind, "S": symbol,
            "t": minute_open.isoformat().replace("+00:00", "Z"),
            "o": str(open_), "h": str(open_ + Decimal("0.30")),
            "l": str(open_ - Decimal("0.30")), "c": close, "v": "12500"}


def _error_frame() -> dict[str, Any]:
    return {"kind": "error", "code": 429, "S": None, "t": None,
            "o": None, "h": None, "l": None, "c": None, "v": None}


def _rest_rows(symbol: str, slots: list[dt.datetime]) -> list[dict[str, str]]:
    return [{"t": s.isoformat(), "o": "600.00", "h": "600.05",
             "l": "599.95", "c": "600.02", "v": "12500"} for s in slots]


class _BackfillTransport:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = list(pages)
        self.calls = 0

    def get_json(self, *, host: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        if not self._pages:
            raise OSError("scripted outage")
        return self._pages.pop(0)


def _connection_frame() -> dict[str, Any]:
    return {"kind": "connection", "S": None, "t": None, "o": None, "h": None,
            "l": None, "c": None, "v": None}


def run_adapter_gate(state_root: DevStateRoot) -> dict[str, Any]:
    """Two adapter-in-loop sessions + the refusal matrix, all offline."""
    # D1 (2026-12-09): injected-clock simulated sessions refuse the real
    # state root before any write (the 12-08 corruption path).
    require_sandbox_root(state_root,
                         context="run_adapter_gate (simulated sessions)")
    calendar = VersionedMarketCalendar.from_supply(build_supply())
    session1 = calendar.session(DAY1)
    session2 = calendar.session(DAY2)
    day1_open = session1.open_utc()
    day2_open = session2.open_utc()
    assert day1_open and day2_open
    # receipts stamped AFTER the morning minutes' closes — honest clock
    receipt1 = day1_open + dt.timedelta(minutes=30)
    receipt2 = day2_open + dt.timedelta(minutes=30)
    # the RUNNER's clock walks pre-open → open → close; the adapter's
    # receipt clock stays at a fixed honest post-close instant
    clock = GateClock(day1_open - dt.timedelta(minutes=30))

    # ---- day 1: real adapter class drives bars + a late correction ----
    store1 = MinuteBarStore()
    collector1 = StreamCollector(store1, state_root, symbols=SYMBOLS)
    sdk1 = GateSdk([
        _connection_frame(),
        *[f for i in range(10) for f in (
            _frame("SPY", day1_open + dt.timedelta(minutes=i)),
            _frame("QQQ", day1_open + dt.timedelta(minutes=i)))],
        _frame("SPY", day1_open + dt.timedelta(minutes=5),
               close="601.11", kind="correction"),
    ])
    adapter1 = AlpacaDataStreamAdapter(
        make_authorization(), state_root, sdk_stream_factory=lambda: sdk1,
        _now=lambda: receipt1)
    stream1 = ReconnectingStream(
        StreamConfig(symbols=SYMBOLS), lambda: adapter1,
        clock=lambda: receipt1, sleep=clock.advance_rel,
        pump=collector1.handle)
    backfill1 = MinuteBackfillClient(
        _BackfillTransport([]),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=lambda: receipt1, sleep=clock.advance_rel)
    day1_missing = [day1_open + dt.timedelta(minutes=i) for i in range(10, 390)]
    backfill_transport1 = _BackfillTransport([
        {"symbol": "SPY", "bars": _rest_rows("SPY", day1_missing),
         "next_page_token": None},
        {"symbol": "QQQ", "bars": _rest_rows("QQQ", day1_missing),
         "next_page_token": None},
    ])
    backfill1 = MinuteBackfillClient(
        backfill_transport1,
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=lambda: receipt1, sleep=clock.advance_rel)
    sdk_closed = {"flag": False}

    class _Handle:
        def start(self) -> None:
            pass

        def stop(self) -> None:
            adapter1.close()
            sdk_closed["flag"] = True

    runner1 = SessionRunner(calendar, lambda: _Handle(), collector1, backfill1,
                            state_root, clock=clock.now, symbols=SYMBOLS)
    assert runner1.tick().kind == "PRE_OPEN"
    clock.advance_to(day1_open)
    assert runner1.tick().kind == "SESSION_START"
    pumped1 = 0
    for _ in range(30):
        if not stream1.step():
            break
        pumped1 += 1
        if collector1.monitor.snapshot()["bars_ingested"] >= 20 \
                and stream1.stats.messages >= 22:
            break
    day1_monitor = collector1.monitor.snapshot()
    clock.advance_to(session1.close_utc())
    end1 = runner1.tick()
    assert end1.kind == "SESSION_END"
    collector1.save_checkpoint()
    watermarks1 = collector2_restore_probe(state_root)
    day1_coverage = dict(end1.coverage or {})
    day1_stats = stream1.stats

    # ---- day 2: process restart — fresh collector, checkpoint restore ----
    clock.advance_to(day2_open - dt.timedelta(minutes=30))
    store2 = MinuteBarStore()
    collector2 = StreamCollector(store2, state_root, symbols=SYMBOLS)
    watermarks = collector2.restore_checkpoint()
    restored = collector2.checkpoint_loaded
    sdk2 = GateSdk([
        _connection_frame(),
        *[f for i in range(6) for f in (
            _frame("SPY", day2_open + dt.timedelta(minutes=i)),
            _frame("QQQ", day2_open + dt.timedelta(minutes=i)))],
    ])
    adapter2 = AlpacaDataStreamAdapter(
        make_authorization(), state_root, sdk_stream_factory=lambda: sdk2,
        _now=lambda: receipt2)
    stream2 = ReconnectingStream(
        StreamConfig(symbols=SYMBOLS), lambda: adapter2,
        clock=lambda: receipt2, sleep=clock.advance_rel,
        pump=collector2.handle)
    day2_missing = [day2_open + dt.timedelta(minutes=i) for i in range(6, 390)]
    backfill2 = MinuteBackfillClient(
        _BackfillTransport([
            {"symbol": "SPY", "bars": _rest_rows("SPY", day2_missing),
             "next_page_token": None},
            {"symbol": "QQQ", "bars": _rest_rows("QQQ", day2_missing),
             "next_page_token": None},
        ]),
        BackfillBudget(max_per_minute=120, daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=lambda: receipt2, sleep=clock.advance_rel)

    class _Handle2:
        def start(self) -> None:
            pass

        def stop(self) -> None:
            adapter2.close()

    runner2 = SessionRunner(calendar, lambda: _Handle2(), collector2, backfill2,
                            state_root, clock=clock.now, symbols=SYMBOLS)
    assert runner2.tick().kind == "PRE_OPEN"
    clock.advance_to(day2_open)
    assert runner2.tick().kind == "SESSION_START"
    for _ in range(20):
        if not stream2.step():
            break
        if collector2.monitor.snapshot()["bars_ingested"] >= 12 \
                and stream2.stats.messages >= 13:
            break
    day2_monitor = collector2.monitor.snapshot()
    clock.advance_to(session2.close_utc())
    end2 = runner2.tick()
    assert end2.kind == "SESSION_END"
    collector2.save_checkpoint()
    day2_coverage = dict(end2.coverage or {})

    # ---- refusal matrix (fresh constructions; nothing connects) ----
    refusals: dict[str, str] = {}
    now = dt.datetime(2026, 12, 20, tzinfo=UTC)
    try:
        AlpacaDataStreamAdapter(
            make_authorization(valid_until=now - dt.timedelta(days=1)),
            state_root, sdk_stream_factory=lambda: GateSdk([]), _now=lambda: now)
    except AdapterRefused as exc:
        refusals["expired"] = exc.reason
    try:
        AlpacaDataStreamAdapter(
            make_authorization(revoked=True),
            state_root, sdk_stream_factory=lambda: GateSdk([]), _now=lambda: now)
    except AdapterRefused as exc:
        refusals["revoked"] = exc.reason
    try:
        AlpacaDataStreamAdapter(
            make_authorization(), state_root, symbols=("SPY", "AAPL"),
            sdk_stream_factory=lambda: GateSdk([]), _now=lambda: now)
    except AdapterRefused as exc:
        refusals["scope_widen"] = exc.reason
    try:
        adapter = AlpacaDataStreamAdapter(
            make_authorization(), state_root,
            sdk_stream_factory=lambda: GateSdk([], receipts={"bars": ["SPY"]}),
            _now=lambda: now)
        adapter.subscribe(SYMBOLS, "iex")
        refusals["receipt_mismatch"] = "NOT_REFUSED"
    except AdapterRefused as exc:
        refusals["receipt_mismatch"] = exc.reason
    try:
        sdk_err = GateSdk([
            _connection_frame(), _error_frame(), _error_frame(), _error_frame()])
        adapter_err = AlpacaDataStreamAdapter(
            make_authorization(), state_root,
            sdk_stream_factory=lambda: sdk_err, _now=lambda: now)
        adapter_err.subscribe(SYMBOLS, "iex")
        try:
            for _ in range(10):
                adapter_err.poll()
            refusals["four29_daily"] = "NOT_REFUSED"
        except AdapterRefused as exc:
            refusals["four29_daily"] = exc.reason
    except AdapterRefused as exc:
        refusals["four29_daily"] = exc.reason

    return {
        "label": "REALTIME_SDK_ADAPTER_GATE",
        "offline": True,
        "sdk_lock": verify_sdk_lock(),
        "supply": {"version": build_supply().version,
                   "window": "2026-12-01..2026-12-31"},
        "day1": {
            "date": DAY1.isoformat(),
            "pumped_steps": pumped1,
            "stats": {"connects": day1_stats.connects,
                      "reconnects": day1_stats.reconnects,
                      "messages": day1_stats.messages},
            "monitor": {k: v for k, v in day1_monitor.items()
                        if k != "last_bar_close"},
            "coverage": day1_coverage,
            "checkpoint_watermarks": {k: v.isoformat()
                                      for k, v in watermarks1.items()},
            "sdk_closed_at_session_end": sdk_closed["flag"],
            "backfill_requests": backfill_transport1.calls,
        },
        "day2": {
            "date": DAY2.isoformat(),
            "restored_from_checkpoint": restored,
            "restored_watermarks": {k: v.isoformat() for k, v in watermarks.items()},
            "monitor_bars_ingested": day2_monitor["bars_ingested"],
            "coverage": day2_coverage,
        },
        "refusal_matrix": refusals,
    }


def collector2_restore_probe(state_root: DevStateRoot) -> dict[str, dt.datetime]:
    """A fresh collector reads the checkpoint back (what day 2 will see)."""
    probe = StreamCollector(MinuteBarStore(), state_root, symbols=SYMBOLS)
    return probe.restore_checkpoint()
