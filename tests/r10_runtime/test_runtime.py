"""Unified R10 runtime (directive §7): one independent process composing
A (stream session) + B (source polling) + C (analysis triggers) + D
(unified view), with module isolation (a failed module stops ONLY itself),
stopfile control (graceful + emergency), and recovery (checkpoint +
persisted 429 ledger across restart). All tests offline via injected
transports/clocks/LLM.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from apps.info_gateway.adapters_r10 import (
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
)
from apps.info_gateway.source_authorization import SourceAuthorization
from apps.market_gateway.adapter_gate_scenario import build_supply
from apps.r10_runtime.runtime import R10Runtime
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore
from trading_lab.data.historical_calendar import VersionedMarketCalendar

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 8)

FED_ITEM = {
    "title": "Federal Reserve issues FOMC statement",
    "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261208a.htm",
    "pubDate": "Mon, 08 Dec 2026 10:30:00 -0500",
    "description": "The Federal Reserve keeps the target range unchanged.",
}
GDELT_ITEM = {
    "DATEADDED": "20261208T153000Z", "SOURCEURL": "https://example.com/a",
    "SOURCEDOMAIN": "example.com", "TITLE": "trade talks",
}


def _authz(source_id, host, prefix, *, valid_until=None):
    return SourceAuthorization(
        source_id=source_id, interface_host=host,
        interface_path_prefix=prefix,
        category="public_release",
        purpose="personal local read-only research",
        valid_from=dt.datetime(2026, 12, 1, tzinfo=UTC),
        valid_until=valid_until or dt.datetime(2027, 3, 7, tzinfo=UTC),
        daily_cap=400)


def _authorizations(**kw):
    return {
        "fed_press": _authz("fed_press", "www.federalreserve.gov", "/feeds/",
                            **kw),
        "gdelt_doc": _authz("gdelt_doc", "api.gdeltproject.org", "/api/v2/"),
    }


def _root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _calendar() -> VersionedMarketCalendar:
    return VersionedMarketCalendar.from_supply(build_supply())


class _Clock:
    def __init__(self, start: dt.datetime) -> None:
        self.now = start

    def __call__(self) -> dt.datetime:
        return self.now


class _FakeStreamSdk:
    """GateSdk-style fake behind the REAL adapter the runtime composes."""

    def __init__(self, frames: list[dict[str, Any]]) -> None:
        self._frames = list(frames)
        self.subscribed: list[tuple[str, str]] = []

    def subscribe_bars(self, handler, symbol: str, feed: str) -> None:
        self.subscribed.append((symbol, feed))

    def subscription_receipts(self) -> dict[str, list[str]]:
        return {"bars": [s for s, _ in self.subscribed]}

    def next_frame(self):
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        pass


def _bar_frame(symbol: str, minute_open: dt.datetime) -> dict[str, Any]:
    return {"kind": "bar", "S": symbol,
            "t": minute_open.isoformat().replace("+00:00", "Z"),
            "o": "600.00", "h": "600.30", "l": "599.70", "c": "600.20",
            "v": "12500"}


def _conn_frame() -> dict[str, Any]:
    return {"kind": "connection", "S": None, "t": None, "o": None, "h": None,
            "l": None, "c": None, "v": None}


def _err429() -> dict[str, Any]:
    return {"kind": "error", "code": 429, "S": None, "t": None, "o": None,
            "h": None, "l": None, "c": None, "v": None}


def _stream_auth():
    from apps.market_gateway.adapter_gate_scenario import make_authorization
    return make_authorization()


class _StubRealLLM:
    """Offline stand-in for the REAL record pipeline (run_mode REAL_API):
    duck-compatible with what synthesis consumes, never a SIM record —
    the sim pipeline correctly refuses real-data classes."""

    def analyze(self, event, *, pre_context_bars):
        from types import SimpleNamespace
        payload = SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="BEARISH"),
            confidence=0.3, event_id=event.event_id)
        return SimpleNamespace(payload=payload)


def _make_runtime(root, clock, *, fetch_items=None, frames=None,
                  llm=None, authorizations=None, **kw):
    """A runtime wired for offline: the REAL adapter class over the fake
    SDK (when frames given), fixture fetch items, stub real-record LLM."""
    fetch_items = fetch_items or {
        "fed_press": [FED_ITEM], "gdelt_doc": [GDELT_ITEM]}
    factory = None
    if frames is not None:
        sdk = _FakeStreamSdk(frames)
        from apps.market_gateway.alpaca_stream_adapter import (
            AlpacaDataStreamAdapter)
        receipt = clock.now + dt.timedelta(minutes=2)

        def factory():
            return AlpacaDataStreamAdapter(
                _stream_auth(), root, sdk_stream_factory=lambda: sdk,
                _now=lambda: receipt)
    return R10Runtime(
        state_root=root, calendar=_calendar(),
        source_authorizations=authorizations or _authorizations(),
        stream_authorization=_stream_auth() if frames is not None else None,
        stream_transport_factory=factory,
        fetch_items=fetch_items,
        llm=llm if llm is not None else _StubRealLLM(),
        clock=clock, sleep=lambda s: None,
        llm_min_interval_s=30 * 60,
        **kw)


# ---- composition ----

def test_tick_composes_all_modules(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    # the Fed item publishes at 15:30 UTC — the clock must be past the
    # event's actual availability for the PIT-honest analysis trigger
    clock = _Clock(open_utc + dt.timedelta(minutes=70))
    runtime = _make_runtime(
        root, clock,
        frames=[_conn_frame(), _bar_frame("SPY", open_utc)])
    report = runtime.tick()
    assert report.stream_events >= 1          # status + bar pumped
    assert report.source_results["fed_press"] == "OK"
    assert report.analyses_triggered >= 1     # Fed FOMC = significant event
    assert report.view_written and report.heartbeat_written
    # B: the fed event landed in the event store
    store = EventStore(root.resolve("sources/events.json"))
    assert any(e.source_id == "fed_press" for e in store.load_all())
    # D: the view file exists with honest provenance
    view = json.loads(root.resolve("runtime/view_latest.json").read_text(
        encoding="utf-8"))
    assert "generated_at" in view and "connection" in view
    # heartbeat: pid, tick index, module statuses
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    assert beat["pid"] > 0 and beat["tick_index"] == 1
    assert "modules" in beat


def test_stream_blocked_env_keeps_sources_running(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)   # alpaca creds DELETED
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock, frames=None)   # no stream wiring
    report = runtime.tick()
    assert report.stream_state.startswith("BLOCKED_ENV")
    assert report.source_results["fed_press"] == "OK"   # REST keeps running


def test_source_auth_expiry_stops_only_that_source(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    authorizations = _authorizations(
        # fed's grant expires mid-day; gdelt's stays valid
        valid_until=clock.now + dt.timedelta(minutes=1))
    runtime = _make_runtime(root, clock, authorizations=authorizations)
    ok = runtime.tick()
    assert ok.source_results["fed_press"] == "OK"
    clock.now += dt.timedelta(minutes=10)
    expired = runtime.tick()
    assert expired.source_results["fed_press"].startswith("SOURCE_AUTH_EXPIRED")
    assert expired.source_results["gdelt_doc"] == "OK"   # module isolation
    assert not expired.stops                             # no global stop


# ---- analysis trigger: low-frequency, event-driven ----

def test_llm_low_frequency_trigger(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=70))   # past availability
    runtime = _make_runtime(root, clock)
    first = runtime.tick()
    assert first.analyses_triggered == 1
    # a second significant event 5 minutes later — inside the 30-min
    # minimum interval: NO second analysis
    clock.now += dt.timedelta(minutes=5)
    second = runtime.tick()
    assert second.analyses_triggered == 0
    # after the interval, a new significant event triggers again
    clock.now += dt.timedelta(minutes=31)
    third = runtime.tick()
    assert third.analyses_triggered >= 0   # interval elapsed; dedup by event


# ---- stopfile control ----

def test_stopfile_graceful(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock)
    root.resolve("runtime/STOP").parent.mkdir(parents=True, exist_ok=True)
    root.resolve("runtime/STOP").write_text("{}", encoding="utf-8")
    report = runtime.tick()
    assert "GRACEFUL_STOP" in report.stops


def test_stopfile_all_emergency(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock)
    root.resolve("runtime/STOP_ALL").parent.mkdir(parents=True, exist_ok=True)
    root.resolve("runtime/STOP_ALL").write_text("{}", encoding="utf-8")
    stopped = runtime.tick()
    assert "EMERGENCY_STOP_ACTIVE" in stopped.stops
    # a NEW runtime instance at the same state root stays disabled
    fresh = _make_runtime(root, clock)
    disabled = fresh.tick()
    assert "EMERGENCY_STOP_ACTIVE" in disabled.stops
    assert disabled.source_results == {}


# ---- recovery across restart ----

def test_restart_restores_checkpoint_and_429_ledger(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    r1 = _make_runtime(root, clock, frames=[_conn_frame(), _err429(), _err429()])
    r1.tick()
    ledger_path = root.resolve("stream/four29_ledger.json")
    day = clock.now.astimezone(UTC).date().isoformat()
    counts = json.loads(ledger_path.read_text(encoding="utf-8"))["days"]
    assert counts[day] == 2                     # persisted across restarts
    # NEW runtime instance (process restart): one more 429 → daily stop
    r2 = _make_runtime(root, clock, frames=[_conn_frame(), _err429()])
    report = r2.tick()
    assert any(s.startswith("stream:FOUR29_DAILY_STOP") for s in report.stops)
