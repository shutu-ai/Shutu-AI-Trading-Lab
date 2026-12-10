"""Stream lifecycle correctness at the runtime boundary (2026-12-10,
R11 directive A5/B3/B4 follow-up to the 12-09→10 live incident).

Found live: the overnight 12-09 instance's close sweep died on the old
``_NoWireBackfill`` surface AND ``_Handle.stop`` closed
``ReconnectingStream._transport`` behind the stream's back — the next
tick's pump lazily reconnected it, so the stream never actually stopped
(bars flowed 46 minutes past close) and a runtime restarted after a
missed close never produced the previous day's coverage summary.

Contract pinned here:
- the close sweep stops the stream through the PUBLIC lifecycle stop
  (state STOPPED, stop_reason SESSION_CLOSE);
- the runtime never pumps outside an active session (no lazy reconnect
  after close);
- each SESSION_START binds a FRESH stream (a stopped one cannot resume);
- a runtime started after a missed close sweeps that session from the
  bars persisted on disk, writes the coverage summary marked
  recovered_after_restart, and does not duplicate persisted rows.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any

import pytest

from apps.info_gateway.source_authorization import SourceAuthorization
from apps.market_gateway.adapter_gate_scenario import (
    build_supply,
    make_authorization,
)
from apps.r10_runtime.runtime import R10Runtime
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.historical_calendar import VersionedMarketCalendar

UTC = dt.timezone.utc
D1 = dt.date(2026, 12, 8)                       # fixture calendar: no holidays
OPEN_D1 = dt.datetime(2026, 12, 8, 14, 30, tzinfo=UTC)    # 09:30 EST
CLOSE_D1 = dt.datetime(2026, 12, 8, 21, 0, tzinfo=UTC)    # 16:00 EST
OPEN_D2 = dt.datetime(2026, 12, 9, 14, 30, tzinfo=UTC)


def _root(tmp_path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


class _Clock:
    def __init__(self, start: dt.datetime) -> None:
        self.now = start

    def __call__(self) -> dt.datetime:
        return self.now


class _FakeStreamSdk:
    """GateSdk-style fake behind the REAL adapter the runtime composes."""

    def __init__(self) -> None:
        self.closed = False

    def subscribe_bars(self, handler, symbol: str, feed: str) -> None:
        return None

    def subscription_receipts(self) -> dict[str, list[str]]:
        return {"bars": []}

    def next_frame(self):
        return None

    def close(self) -> None:
        self.closed = True


class _StubRealLLM:
    def analyze(self, event, *, pre_context_bars):
        from types import SimpleNamespace
        payload = SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="BEARISH"),
            confidence=0.3, event_id=event.event_id)
        return SimpleNamespace(payload=payload)


def _make(root: DevStateRoot, clock: _Clock, factory_calls: list[int],
          ) -> R10Runtime:
    """Runtime wired for offline with a counting transport factory."""
    sdk = _FakeStreamSdk()
    receipt = clock.now + dt.timedelta(minutes=2)

    def factory() -> Any:
        factory_calls.append(1)
        from apps.market_gateway.alpaca_stream_adapter import (
            AlpacaDataStreamAdapter)
        return AlpacaDataStreamAdapter(
            make_authorization(), root,
            sdk_stream_factory=lambda: sdk, _now=lambda: receipt)

    return R10Runtime(
        state_root=root, calendar=VersionedMarketCalendar.from_supply(
            build_supply()),
        source_authorizations={}, stream_authorization=make_authorization(),
        stream_transport_factory=factory, fetch_items={}, llm=_StubRealLLM(),
        clock=clock, sleep=lambda s: None, llm_min_interval_s=30 * 60)


def _persisted_row(symbol: str, minute_open: dt.datetime,
                   *, backfill: bool = False) -> str:
    """One stream/bars/<date>.jsonl row exactly as the writers produce
    it (string OHLCV, isoformat instants with +00:00); backfill rows
    carry the REST provenance tags and the vendor-style 1Min interval."""
    if backfill:
        return json.dumps({
            "asset_id": symbol,
            "ts_event_utc": minute_open.isoformat(),
            "ts_available_utc": (minute_open
                                 + dt.timedelta(hours=13)).isoformat(),
            "interval": "1Min",
            "open": "600.00", "high": "600.30", "low": "599.70",
            "close": "600.20", "volume": "12500",
            "source": "alpaca_iex_rest_backfill",
            "adjustment": "RAW", "quality": "BACKFILLED_REST",
        }, sort_keys=True)
    return json.dumps({
        "asset_id": symbol,
        "ts_event_utc": minute_open.isoformat(),
        "ts_available_utc": (minute_open
                             + dt.timedelta(seconds=75)).isoformat(),
        "interval": "1m",
        "open": "600.00", "high": "600.30", "low": "599.70",
        "close": "600.20", "volume": "12500",
        "source": "alpaca_iex", "adjustment": "RAW", "quality": "OK",
    }, sort_keys=True)


def _seed_persisted_bars(root: DevStateRoot, day: dt.date,
                         minutes: int) -> int:
    path = root.resolve(f"stream/bars/{day.isoformat()}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [_persisted_row("SPY", OPEN_D1 + dt.timedelta(minutes=m),
                           backfill=(m == minutes - 1))
            for m in range(minutes)]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return len(rows)


def _seed_coverage_summary(root: DevStateRoot, day: dt.date) -> None:
    """A pre-existing coverage summary so the recovery walk considers
    that day repaired (lifecycle tests stay focused on the stream)."""
    root.resolve("stream/coverage").mkdir(parents=True, exist_ok=True)
    root.resolve(f"stream/coverage/{day.isoformat()}.json").write_text(
        json.dumps({"schema": "r10_coverage_summary_v1",
                    "session_date": day.isoformat()}),
        encoding="utf-8")


def _seed_coverage_through(root: DevStateRoot, last_day: dt.date) -> None:
    """Pre-existing coverage summaries for every weekday from the supply
    start through ``last_day`` — the recovery walk considers those days
    repaired (lifecycle tests stay focused on the stream)."""
    day = dt.date(2026, 12, 1)          # fixture supply valid_from
    while day <= last_day:
        if day.weekday() < 5:
            _seed_coverage_summary(root, day)
        day += dt.timedelta(days=1)


def _walk_to_close(rt: R10Runtime, clock: _Clock) -> None:
    _seed_coverage_through(rt._state_root, dt.date(2026, 12, 7))
    clock.now = dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    assert rt.tick().phase == "PRE_OPEN"
    clock.now = OPEN_D1
    assert rt.tick().phase == "SESSION_START"
    clock.now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    assert rt.tick().phase == "IN_SESSION"
    clock.now = CLOSE_D1
    assert rt.tick().phase == "SESSION_END"


def test_close_sweep_stops_stream_via_public_lifecycle(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path, monkeypatch)
    clock = _Clock(dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC))
    rt = _make(root, clock, [])
    _walk_to_close(rt, clock)
    stream = rt._stream
    assert stream.stats.stop_reason == "SESSION_CLOSE"
    assert stream.state.value == "STOPPED"


def test_no_pump_and_no_reconnect_after_close(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path, monkeypatch)
    clock = _Clock(dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC))
    calls: list[int] = []
    rt = _make(root, clock, calls)
    _walk_to_close(rt, clock)
    connects_after_close = len(calls)
    clock.now = CLOSE_D1 + dt.timedelta(seconds=90)
    report = rt.tick()
    assert report.phase == "CLOSED"
    assert len(calls) == connects_after_close   # transport not resurrected


def test_next_session_binds_fresh_stream(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path, monkeypatch)
    clock = _Clock(dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC))
    rt = _make(root, clock, [])
    _walk_to_close(rt, clock)
    stopped_stream = rt._stream
    clock.now = OPEN_D2
    assert rt.tick().phase == "SESSION_START"
    fresh = rt._stream
    assert fresh is not stopped_stream          # a stopped stream cannot resume
    assert stopped_stream.state.value == "STOPPED"
    assert fresh.state.value != "STOPPED"


def test_recovery_sweep_after_restart(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runtime restarted AFTER the D1 close with no coverage summaries:
    its ticks sweep the uncovered days back-to-back (most recent first)
    from the persisted bars — covered minutes counted from disk,
    backfill honestly zero, summary marked recovered — and the
    persisted jsonl is NOT duplicated by later persists."""
    root = _root(tmp_path, monkeypatch)
    seeded = _seed_persisted_bars(root, D1, minutes=180)
    clock = _Clock(dt.datetime(2026, 12, 9, 12, 0, tzinfo=UTC))  # D2 pre-open
    rt = _make(root, clock, [])
    report = rt.tick()
    assert report.phase == "RECOVERY_SWEEP"
    doc = json.loads(root.resolve("stream/coverage/2026-12-08.json")
                     .read_text(encoding="utf-8"))
    assert doc["schema"] == "r10_coverage_summary_v1"
    assert doc["recovered_after_restart"] is True
    assert doc["hydrated_from_disk"] == seeded
    assert doc["covered_minutes"] == {"SPY": 180, "QQQ": 0}
    assert doc["still_missing"] == {"SPY": 210, "QQQ": 390}
    assert doc["backfilled"] == 0 and doc["backfill_error"] is None
    # the walk-back cascade: every uncovered trading day inside the
    # 7-day recovery lookback window gets exactly one honest summary —
    # 12-08 was swept by the standalone first tick above; the loop
    # sweeps 12-07, 12-04, 12-03, 12-02 (12-01 is OUTSIDE the window)
    # before plain PRE_OPEN returns
    phases: list[str] = []
    for i in range(10):
        clock.now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=UTC) + \
            dt.timedelta(minutes=i + 1)
        phases.append(rt.tick().phase)
    assert phases[0] == "RECOVERY_SWEEP"
    assert phases.count("RECOVERY_SWEEP") == 4
    assert phases[-1] == "PRE_OPEN"
    bars_path = root.resolve("stream/bars/2026-12-08.jsonl")
    assert len(bars_path.read_text(encoding="utf-8")
               .splitlines()) == seeded


def test_recovery_sweep_skipped_when_summary_exists(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path, monkeypatch)
    _seed_persisted_bars(root, D1, minutes=10)
    _seed_coverage_through(root, D1)
    clock = _Clock(dt.datetime(2026, 12, 9, 12, 0, tzinfo=UTC))
    rt = _make(root, clock, [])
    assert rt.tick().phase == "PRE_OPEN"        # not RECOVERY_SWEEP
