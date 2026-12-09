"""Real alpaca-py SDK factory + async→sync bridge (offline-verified).

The bridge wraps the REAL ``StockDataStream`` surface — asyncio coroutine
handlers (the SDK's ``_ensure_coroutine`` demands them), variadic-symbol
subscribe, blocking ``run()``, thread-safe ``stop()``, coroutine ``close()``
— and translates it into the exact fake-SDK surface the round-2 adapter
consumes (per-symbol ``subscribe_bars(handler, symbol, feed)``,
``subscription_receipts()``, ``next_frame()``, ``close()``).

Subscription receipts come from SERVER ack frames (``T=subscription``),
captured via a minimal ``_dispatch`` override — never from what we
requested. Vendor errors (``T=error``) flow through as error frames so the
adapter's 429 day-stop sees real vendor codes. A late minute-bar update
arrives on the updatedBars channel (``T=u``) and is tagged ``correction``.

All tests run against the installed alpaca-py 0.45.0 (introspection pin)
plus an offline fake implementing the real surface. NO network.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import threading
from typing import Any, Callable

import pytest

from apps.market_gateway.alpaca_real_factory import (
    RealSdkBridge,
    _AckCapturingStockDataStream,
    real_sdk_stream_factory,
)
from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
    AlpacaDataStreamAdapter,
)
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.stream_collector import StreamCollector
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot

BASE = dt.datetime(2026, 12, 8, 14, 30, 0, tzinfo=dt.timezone.utc)


def _record(symbols=("SPY", "QQQ"), feed="iex"):
    return parse_authorization_record({
        "authorization_ref": "AUTH-A-RT-B1",
        "attested_by": "owner",
        "attested_at": "2026-12-08",
        "calendar_license_note": "batch-1 stream authorization",
        "scope": {
            "start": "2026-12-08", "end": "2027-03-08",
            "symbols": list(symbols), "feed": feed, "timeframe": "1Min",
        },
    })


def _auth(**kw) -> AdapterAuthorization:
    return AdapterAuthorization(
        _record(kw.get("symbols", ("SPY", "QQQ")), kw.get("feed", "iex")),
        symbols=kw.get("symbols", ("SPY", "QQQ")),
        feed=kw.get("feed", "iex"),
        valid_from=kw.get("valid_from", BASE - dt.timedelta(days=1)),
        valid_until=kw.get("valid_until", BASE + dt.timedelta(days=90)),
        revoked=kw.get("revoked", False))


def _state_root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True, exist_ok=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _creds(monkeypatch) -> None:
    monkeypatch.setenv("APCA_API_KEY_ID", "test-key-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")


def _raw_bar(symbol: str = "SPY", *, ts: str = "2026-12-08T14:30:00Z",
             close: str = "600.20") -> dict[str, Any]:
    """REAL vendor raw frame shape (raw_data=True): T + vendor keys, no kind."""
    return {"T": "b", "S": symbol, "t": ts,
            "o": "600.00", "h": "600.50", "l": "599.70",
            "c": close, "v": "12500"}


def _raw_updated_bar(symbol: str = "SPY", *,
                     ts: str = "2026-12-08T14:30:00Z") -> dict[str, Any]:
    return {"T": "u", "S": symbol, "t": ts,
            "o": "600.00", "h": "600.50", "l": "599.70",
            "c": "601.00", "v": "12500"}


class FakeRealSdk:
    """Implements the REAL StockDataStream surface the bridge uses —
    coroutine handlers, variadic subscribe, blocking run, sync stop,
    coroutine close — plus test drivers that simulate the vendor loop."""

    def __init__(self, *, run_returns: bool = False,
                 on_ack: Callable[[dict], None] | None = None) -> None:
        self.bars_handler: Any = None
        self.updated_handler: Any = None
        self.subscribed_symbols: list[str] = []
        self.updated_symbols: list[str] = []
        self.stop_called = False
        self.close_called = False
        self._run_returns = run_returns
        self._release = threading.Event()
        self._on_ack = on_ack

    def subscribe_bars(self, handler, *symbols: str) -> None:
        self.bars_handler = handler
        self.subscribed_symbols.extend(symbols)
        if self._on_ack is not None:
            # the vendor ack is CUMULATIVE — full current subscription state
            self._on_ack({"T": "subscription",
                          "bars": [f"{s}/IEX" for s in self.subscribed_symbols],
                          "updatedBars": [f"{s}/IEX"
                                          for s in self.subscribed_symbols]})

    def subscribe_updated_bars(self, handler, *symbols: str) -> None:
        self.updated_handler = handler
        self.updated_symbols.extend(symbols)

    def run(self) -> None:
        if self._run_returns:
            return
        self._release.wait(timeout=30)   # blocks like the real run()

    def stop(self) -> None:
        self.stop_called = True
        self._release.set()

    async def close(self) -> None:
        self.close_called = True

    # -- test drivers: the vendor event loop invokes coroutine handlers ------

    def deliver_bar(self, frame: dict[str, Any]) -> None:
        asyncio.run(self.bars_handler(frame))

    def deliver_updated(self, frame: dict[str, Any]) -> None:
        asyncio.run(self.updated_handler(frame))


def _bridge(monkeypatch, *, run_returns: bool = False,
            receipt_timeout_s: float = 15.0,
            wire_ack: bool = True
            ) -> tuple[RealSdkBridge, FakeRealSdk]:
    _creds(monkeypatch)
    fake = FakeRealSdk(run_returns=run_returns)
    factory = real_sdk_stream_factory(
        receipt_timeout_s=receipt_timeout_s, sdk_constructor=lambda: fake)
    bridge = factory()
    if wire_ack:
        # the vendor's subscription ack arrives on the control channel —
        # the fake delivers it the moment subscribe_bars registers
        fake._on_ack = bridge.record_control_frame
    return bridge, fake


# ---- (a) factory credentials gate ----

def test_factory_requires_credentials_env(monkeypatch) -> None:
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    with pytest.raises(AdapterRefused) as exc:
        real_sdk_stream_factory()
    assert "CREDENTIALS_MISSING" in str(exc.value)
    # names only — the failure never echoes credential values
    assert "APCA_API_KEY_ID" in str(exc.value)
    assert "test-key-id" not in str(exc.value)


# ---- (b) installed SDK surface pin (drift fails loudly) ----

def test_installed_sdk_surface_pin() -> None:
    from alpaca.data.live.stock import StockDataStream
    from alpaca.data.live.websocket import _CHANNEL_TYPES, _MsgType
    from alpaca.data.live.websocket import _is_market_data

    init = inspect.signature(StockDataStream.__init__)
    assert {"api_key", "secret_key", "raw_data", "feed"} <= \
        set(init.parameters)
    sub = inspect.signature(StockDataStream.subscribe_bars)
    assert "handler" in sub.parameters
    assert any(p.kind == inspect.Parameter.VAR_POSITIONAL
               for p in sub.parameters.values())
    # the late minute-bar update channel the bridge maps to corrections
    assert hasattr(StockDataStream, "subscribe_updated_bars")
    # thread model: run/stop sync (run blocking), close a coroutine
    assert not inspect.iscoroutinefunction(StockDataStream.run)
    assert not inspect.iscoroutinefunction(StockDataStream.stop)
    assert inspect.iscoroutinefunction(StockDataStream.close)
    # control-frame seam: subscription acks and vendor errors reach
    # _dispatch (they are NOT swallowed by the _consume skip)
    assert _MsgType.SUBSCRIPTION == "subscription"
    assert _MsgType.ERROR == "error"
    assert _MsgType.BAR == "b"
    assert _MsgType.UPDATED_BAR == "u"
    assert "subscription" not in _CHANNEL_TYPES.values()
    assert "error" not in _CHANNEL_TYPES.values()
    assert not _is_market_data({"T": "subscription"})
    assert not _is_market_data({"T": "error"})
    assert hasattr(StockDataStream, "_dispatch")   # override seam exists


# ---- (c)+(d) bridge happy path + coroutine handlers ----

def test_bridge_offline_happy_path(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    raw = _raw_bar()
    fake.deliver_bar(raw)
    fake.deliver_bar(_raw_bar("QQQ"))
    fake.deliver_updated(_raw_updated_bar())
    assert bridge.next_frame()["kind"] == "connection"   # lifecycle frame
    assert bridge.next_frame()["kind"] == "bar"
    second = bridge.next_frame()
    assert second["kind"] == "bar" and second["S"] == "QQQ"
    correction = bridge.next_frame()
    assert correction["kind"] == "correction"
    assert correction["c"] == "601.00"          # vendor keys preserved
    assert bridge.next_frame() is None
    # the vendor frame was not mutated by tagging
    assert "kind" not in raw


def test_bridge_handlers_are_coroutine_functions(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    assert inspect.iscoroutinefunction(fake.bars_handler)
    assert inspect.iscoroutinefunction(fake.updated_handler)


def _msgpack_stamp(minute: dt.datetime) -> Any:
    """The vendor timestamp ext the way the REAL transport decodes it."""
    import msgpack

    return msgpack.Timestamp(
        seconds=int(minute.timestamp()), nanoseconds=0)


def test_bridge_normalizes_msgpack_timestamp_frames(monkeypatch) -> None:
    """Found live 2026-12-09 (D2 silent starvation root cause): the
    alpaca-py 0.45.0 msgpack transport decodes the vendor ``t`` ext into a
    ``msgpack.Timestamp`` OBJECT — not a pandas Timestamp, not an
    RFC-3339 string. ``str()`` of it ("Timestamp(seconds=...)") defeated
    every downstream parse: the 12-08 acceptance logged latency -1.0 for
    all 30 real bars, and the resident collector refused every real frame
    as malformed — SUBSCRIBED + zero bars + zero errors, for hours. The
    bridge must convert the vendor timestamp ext to an AWARE UTC ISO
    string (msgpack timestamps are UTC by protocol)."""
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.next_frame()   # lifecycle frame
    minute = BASE + dt.timedelta(minutes=78)   # 15:48:00Z, after close
    fake.deliver_bar({"T": "b", "S": "SPY", "t": _msgpack_stamp(minute),
                      "o": 600.0, "h": 600.5, "l": 599.7,
                      "c": 600.2, "v": 12500})
    bar = bridge.next_frame()
    assert bar["kind"] == "bar"
    assert bar["t"] == "2026-12-08T15:48:00+00:00"


def test_bridge_normalizes_naive_datetime_frames(monkeypatch) -> None:
    """Defense in depth: some decode paths yield a NAIVE datetime (UTC
    values, no tzinfo) — e.g. ``msgpack.Timestamp.to_datetime()``. The
    bridge attaches UTC (the protocol's only meaning) instead of letting
    the naive value defeat the collector's fail-closed gate."""
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.next_frame()   # lifecycle frame
    fake.deliver_bar({"T": "b", "S": "SPY",
                      "t": dt.datetime(2026, 12, 8, 15, 48),
                      "o": 600.0, "h": 600.5, "l": 599.7,
                      "c": 600.2, "v": 12500})
    bar = bridge.next_frame()
    assert bar["kind"] == "bar"
    assert bar["t"] == "2026-12-08T15:48:00+00:00"


def test_bridge_normalizes_pandas_timestamp_frames(monkeypatch) -> None:
    """Found by the first LIVE probe (2026-12-08): the real SDK delivers
    ``t`` as a pandas Timestamp — the bridge normalizes it to a UTC ISO
    string so the adapter/collector path parses it (latency measurable,
    no malformed_refused)."""
    import pandas as pd

    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.next_frame()   # lifecycle frame
    fake.deliver_bar({"T": "b", "S": "SPY",
                      "t": pd.Timestamp("2026-12-08T15:48:00Z"),
                      "o": 600.0, "h": 600.5, "l": 599.7,
                      "c": 600.2, "v": 12500})
    fake.deliver_updated({"T": "u", "S": "SPY",
                          "t": pd.Timestamp("2026-12-08T15:48:00Z"),
                          "o": 600.0, "h": 600.5, "l": 599.7,
                          "c": 601.0, "v": 12500})
    bar = bridge.next_frame()
    assert bar["kind"] == "bar"
    assert bar["t"] == "2026-12-08T15:48:00+00:00"
    correction = bridge.next_frame()
    assert correction["kind"] == "correction"
    assert correction["t"] == "2026-12-08T15:48:00+00:00"


# ---- (e) receipts come from SERVER acks, captured via _dispatch ----

def test_ack_subclass_captures_control_frames() -> None:
    sink: list[dict] = []
    sub = _AckCapturingStockDataStream(
        "test-key-id", "test-secret", raw_data=True, feed="iex", ack_sink=sink)
    received: list[Any] = []

    async def handler(frame: Any) -> None:
        received.append(frame)

    sub.subscribe_bars(handler, "SPY")   # registers only (not running)
    asyncio.run(sub._dispatch({"T": "subscription", "bars": ["SPY/IEX"]}))
    asyncio.run(sub._dispatch({"T": "error", "code": 429, "msg": "limit"}))
    asyncio.run(sub._dispatch(dict(_raw_bar())))
    assert {"T": "subscription", "bars": ["SPY/IEX"]} in sink
    assert any(f.get("code") == 429 for f in sink)
    # market data still reached the registered handler
    assert received and received[0]["S"] == "SPY"


def test_receipts_parse_from_server_ack(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.subscribe_bars(None, "QQQ", "iex")
    bridge.record_control_frame(
        {"T": "subscription", "bars": ["SPY/IEX", "QQQ/IEX"],
         "updatedBars": ["SPY/IEX", "QQQ/IEX"]})
    receipts = bridge.subscription_receipts()
    assert receipts == {"bars": ["QQQ", "SPY"]}   # feed suffix stripped


def test_receipts_reflect_server_not_request(monkeypatch) -> None:
    """Vendor silently dropped QQQ: the receipt names only SPY — the
    adapter must fail-closed on the mismatch (Review Focus 1, partial)."""
    bridge, fake = _bridge(monkeypatch, wire_ack=False)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.subscribe_bars(None, "QQQ", "iex")
    bridge.record_control_frame({"T": "subscription", "bars": ["SPY/IEX"]})
    assert bridge.subscription_receipts() == {"bars": ["SPY"]}


# ---- (f) receipt timeout / mismatch fails the adapter closed ----

def test_receipt_timeout_fails_closed(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch, receipt_timeout_s=0.05,
                           wire_ack=False)
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: BASE)
    with pytest.raises(AdapterRefused, match="SUBSCRIPTION_MISMATCH"):
        adapter.subscribe(("SPY", "QQQ"), "iex")
    assert bridge._closed is True   # adapter closed the bridge: no half-feed


def test_partial_ack_fails_closed(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch, receipt_timeout_s=0.05,
                           wire_ack=False)
    bridge.record_control_frame({"T": "subscription", "bars": ["SPY/IEX"]})
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: BASE)
    with pytest.raises(AdapterRefused, match="SUBSCRIPTION_MISMATCH"):
        adapter.subscribe(("SPY", "QQQ"), "iex")
    assert bridge._closed is True


# ---- (g) run-thread death surfaces (never a silent stale feed) ----

def test_run_thread_death_surfaces(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch, run_returns=True)
    assert bridge.next_frame()["kind"] == "connection"   # lifecycle first
    bridge._thread.join(timeout=2)   # deterministic: the run thread exited
    dead = bridge.next_frame()
    assert dead == {"kind": "error", "code": "RUN_THREAD_DEAD",
                    "message": "sdk run thread exited"}
    assert bridge.next_frame() is None   # reported once, then idle


# ---- (h) close: idempotent, stops thread + client ----

def test_close_idempotent_and_stops_thread(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    thread = bridge._thread
    bridge.close()
    bridge.close()   # second call: no-op
    assert fake.stop_called is True
    assert fake.close_called is True
    assert not thread.is_alive()
    assert bridge._closed is True


def test_close_before_any_subscribe(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    bridge.close()   # no thread yet — still stops the client (pre-run stop)
    assert fake.stop_called is True
    assert fake.close_called is True


# ---- (i) feed gate at the bridge ----

def test_feed_other_than_iex_refused(monkeypatch) -> None:
    bridge, fake = _bridge(monkeypatch)
    with pytest.raises(AdapterRefused, match="SCOPE_VIOLATION"):
        bridge.subscribe_bars(None, "SPY", "sip")
    assert fake.subscribed_symbols == []   # run thread runs, wire never did


# ---- (fix 1) the composition seam: session reaches SUBSCRIBED ----

def test_bridge_emits_authenticated_status_without_subscribe(monkeypatch) -> None:
    """The real SDK consumes its own auth frames inside _connect()/_auth()
    (never dispatched) — the session machine would wait forever. The
    bridge synthesizes the lifecycle frame at run-thread start, BEFORE
    any subscribe, so ReconnectingStream can reach SUBSCRIBED."""
    bridge, fake = _bridge(monkeypatch)
    assert bridge.next_frame() == {"kind": "connection"}
    assert fake.subscribed_symbols == []   # no subscribe happened


def test_session_reaches_subscribed_through_bridge(tmp_path, monkeypatch) -> None:
    """The full composition seam (review blind-spot pin): ReconnectingStream
    over guard+adapter+REAL bridge class — connect → authenticated →
    subscribe → subscribed — with a fake that reproduces the SDK's real
    frame visibility (no synthetic connection frame below the bridge)."""
    from apps.market_gateway.auth_guard_transport import (
        AuthorizationGuardTransport)
    from apps.market_gateway.stream_transport import (
        ReconnectingStream, StreamConfig)

    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch)
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: bridge)
    guard = AuthorizationGuardTransport(adapter, _auth())
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ")), lambda: guard,
        clock=lambda: BASE, sleep=lambda s: None)
    for _ in range(10):
        if stream.state.value == "SUBSCRIBED":
            break
        stream.step()
    assert stream.state.value == "SUBSCRIBED"
    assert fake.subscribed_symbols == ["SPY", "QQQ"]
    fake.deliver_bar(_raw_bar("SPY"))
    message = None
    while message is None:
        message = adapter.poll()
    assert message.kind == "bar"
    bridge.close()


# ---- (fix 2) vendor error frames reach the frames queue ----

def test_vendor_error_frame_reaches_queue(monkeypatch) -> None:
    """T=error control frames (incl. 429) must flow as kind=error frames —
    the 429 day-stop is dead on the real wire otherwise."""
    bridge, fake = _bridge(monkeypatch)
    bridge.record_control_frame(
        {"T": "error", "code": 429, "msg": "rate limit exceeded"})
    assert bridge.next_frame()["kind"] == "connection"   # lifecycle first
    frame = bridge.next_frame()
    assert frame["kind"] == "error" and frame["code"] == 429


def test_real_subclass_dispatch_forwards_errors_to_queue() -> None:
    import queue as _queue
    sink: list[dict] = []
    frames: _queue.Queue = _queue.Queue()
    sub = _AckCapturingStockDataStream(
        "test-key-id", "test-secret", raw_data=True, feed="iex",
        ack_sink=sink, frames_queue=frames)
    asyncio.run(sub._dispatch({"T": "error", "code": 429, "msg": "limit"}))
    assert sink and sink[-1]["T"] == "error"        # acks still captured
    frame = frames.get_nowait()
    assert frame["kind"] == "error" and frame["code"] == 429


def test_three_recorded_errors_stop_adapter_at_bridge_level(
        tmp_path, monkeypatch) -> None:
    """Bridge-level 429 day-stop pin (complements the fake-SDK restart
    test): recorded vendor 429s flow through the bridge into the
    adapter's persisted day ledger and stop it."""
    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch)
    adapter = AlpacaDataStreamAdapter(
        _auth(), symbols=("SPY",), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: BASE)
    adapter.subscribe(("SPY",), "iex")
    for _ in range(3):
        bridge.record_control_frame(
            {"T": "error", "code": 429, "msg": "limit"})
    kinds: list[str] = []
    stopped: str | None = None
    for _ in range(50):   # bounded: RED state must not hang
        try:
            message = adapter.poll()
        except AdapterRefused as exc:
            stopped = exc.reason
            break
        if message is None:
            continue
        kinds.append(message.kind)
    assert stopped == "FOUR29_DAILY_STOP"
    assert kinds.count("error") == 3
    adapter.close()


# ---- (fix 8) ack-snapshot race safety ----

def test_receipts_snapshot_race_safe(monkeypatch) -> None:
    """The vendor ack arrives WHILE subscription_receipts() iterates —
    snapshot iteration must never raise 'deque mutated during
    iteration' (the hot path on every real subscribe)."""
    import threading
    bridge, fake = _bridge(monkeypatch, receipt_timeout_s=1.0)
    stop = threading.Event()

    def writer() -> None:
        i = 0
        while not stop.is_set():
            bridge.record_control_frame(
                {"T": "subscription", "bars": [f"S{i % 7}/IEX"]})
            i += 1

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        receipts = bridge.subscription_receipts()
    finally:
        stop.set()
        thread.join()
    assert "bars" in receipts


# ---- (j) adapter end-to-end through the bridge ----

def test_adapter_end_to_end_with_bridge(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch)
    received_at = BASE + dt.timedelta(minutes=2)  # honest receipt: after minute close
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: received_at)
    adapter.subscribe(("SPY", "QQQ"), "iex")   # ack auto-delivered by the fake
    assert fake.subscribed_symbols == ["SPY", "QQQ"]
    assert fake.updated_symbols == ["SPY", "QQQ"]
    fake.deliver_bar(_raw_bar("SPY"))
    fake.deliver_bar(_raw_bar("QQQ"))
    fake.deliver_updated(_raw_updated_bar("SPY"))

    store = MinuteBarStore()
    collector = StreamCollector(store, root, symbols=("SPY", "QQQ"))
    kinds: list[str] = []
    while True:
        message = adapter.poll()
        if message is None:
            break
        kinds.append(message.kind)
        collector.handle(message)
    assert kinds == ["status", "status", "bar", "bar", "correction"]
    monitor = collector.monitor.snapshot()
    assert monitor["bars_ingested"] == 2
    assert monitor["revisions"] == 1
    slots = {(b.asset_id, b.ts_event_utc) for b in store.load_all()}
    assert len(slots) == 2   # correction revised SPY 14:30, no phantom slot
    bridge.close()


def test_adapter_end_to_end_with_msgpack_decoded_frames(
        tmp_path, monkeypatch) -> None:
    """D2 reproduction, end to end: the frame shape the REAL vendor
    actually delivers (msgpack ext decode) must reach the admission store.
    The 12-08/12-09 resident runs silently refused every one of these —
    zero bars persisted through open+60min while the state machine sat in
    SUBSCRIBED with no recorded failure."""
    import msgpack   # noqa: F401 — proves the ext type is importable here

    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch)
    received_at = BASE + dt.timedelta(minutes=2)  # honest receipt: after minute close
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: received_at)
    adapter.subscribe(("SPY", "QQQ"), "iex")
    fake.deliver_bar({"T": "b", "S": "SPY", "t": _msgpack_stamp(BASE),
                      "o": 600.0, "h": 600.5, "l": 599.7,
                      "c": 600.2, "v": 12500})
    fake.deliver_bar({"T": "b", "S": "QQQ", "t": _msgpack_stamp(BASE),
                      "o": 500.0, "h": 500.4, "l": 499.8,
                      "c": 500.1, "v": 9000})

    store = MinuteBarStore()
    collector = StreamCollector(store, root, symbols=("SPY", "QQQ"))
    kinds: list[str] = []
    while True:
        message = adapter.poll()
        if message is None:
            break
        kinds.append(message.kind)
        collector.handle(message)
    monitor = collector.monitor.snapshot()
    assert monitor["malformed_refused"] == 0, (
        "a REAL vendor-shaped frame must never be refused as malformed")
    assert monitor["bars_ingested"] == 2
    slots = {(b.asset_id, b.ts_event_utc) for b in store.load_all()}
    assert slots == {("SPY", BASE), ("QQQ", BASE)}
    bridge.close()


def test_bridge_pending_frames_reports_queue_depth(monkeypatch) -> None:
    """D2 observability: the heartbeat must see the bridge queue — a
    backlog growing while the pump starves (or an always-empty queue
    while the vendor is mute) is the boundary evidence that separates a
    transport problem from a drain problem."""
    bridge, fake = _bridge(monkeypatch)
    bridge.subscribe_bars(None, "SPY", "iex")
    bridge.next_frame()   # lifecycle frame
    assert bridge.pending_frames() == 0
    fake.deliver_bar(_raw_bar())
    fake.deliver_bar(_raw_bar("QQQ"))
    assert bridge.pending_frames() == 2
    bridge.next_frame()
    assert bridge.pending_frames() == 1


def test_adapter_diagnostics_reports_boundary_depths(
        tmp_path, monkeypatch) -> None:
    """D2 observability: the adapter exposes its own pending depths so
    the runtime heartbeat can show WHERE frames sit (bridge queue vs
    raw pending vs undelivered out-queue)."""
    root = _state_root(tmp_path, monkeypatch)
    bridge, fake = _bridge(monkeypatch)
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root,
        sdk_stream_factory=lambda: bridge, _now=lambda: BASE)
    adapter.subscribe(("SPY",), "iex")
    bridge.next_frame()   # drain the bridge's lifecycle (connection) frame
    fake.deliver_bar(_raw_bar())
    fake.deliver_bar(_raw_bar())
    diag = adapter.diagnostics()
    assert diag["sdk_queue_depth"] == 2
    assert diag["adapter_raw_pending"] == 0
    assert diag["adapter_out_pending"] == 1   # the subscribed status frame
    adapter.poll()   # surfaces the status; bridge queue untouched
    assert adapter.diagnostics()["adapter_out_pending"] == 0
    adapter.poll()   # now drains the sdk → raw → out → pops one bar
    diag = adapter.diagnostics()
    assert diag["sdk_queue_depth"] == 0
    assert diag["adapter_out_pending"] == 1   # the second bar, undelivered
    bridge.close()
