"""A-line real SDK adapter (offline-mock verified): authorization gates,
scope enforcement, subscription-receipt cross-check, 429 day stop,
message-shape mapping (incl. late corrections), close idempotence, and
the SDK↔own recovery responsibility split.

The fake SDK below implements EXACTLY the surface the adapter uses; the
real alpaca-py construction is a thin factory exercised only post-grant.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
    AlpacaDataStreamAdapter,
)
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.stream_collector import StreamCollector
from apps.market_gateway.stream_transport import ReconnectingStream, StreamConfig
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


class FakeSdk:
    """The exact surface the adapter uses — nothing more."""

    def __init__(self, *, receipts: dict[str, list[str]] | None = None,
                 frames: list[dict[str, Any]] | None = None) -> None:
        self.subscribed: list[tuple[str, str]] = []
        self.closed = False
        self._receipts = receipts or {}
        self._pending = list(frames or [])

    def subscribe_bars(self, handler, symbol: str, feed: str) -> None:
        self.subscribed.append((symbol, feed))
        self._handler = handler

    def subscription_receipts(self) -> dict[str, list[str]]:
        return self._receipts

    def deliver(self, frame: dict[str, Any]) -> None:
        self._handler(frame)

    def next_frame(self):
        return self._pending.pop(0) if self._pending else None

    def close(self) -> None:
        self.closed = True


def _bar_frame(symbol: str = "SPY", *, ts: str = "2026-12-08T14:30:00Z",
               close: str = "600.20", kind: str = "bar") -> dict[str, Any]:
    return {"kind": kind, "S": symbol, "t": ts,
            "o": "600.00", "h": "600.50", "l": "599.70",
            "c": close, "v": "12500"}


# ---- authorization gates ----

def test_sdk_lock_checked_before_anything(monkeypatch) -> None:
    import importlib.metadata

    monkeypatch.setattr(importlib.metadata, "version", lambda _n: "0.46.0")
    with pytest.raises(AdapterRefused, match="SDK_LOCK_VIOLATION"):
        AlpacaDataStreamAdapter(
            _auth(), state_root=None,
            sdk_stream_factory=lambda: FakeSdk())


def test_scope_violation_refused_before_sdk(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    constructed = {"n": 0}

    def factory() -> FakeSdk:
        constructed["n"] += 1
        return FakeSdk()

    # the record scope is exactly SPY/QQQ (parser-enforced); the adapter
    # may not widen it — requesting AAPL violates the record's scope
    with pytest.raises(AdapterRefused, match="SCOPE_VIOLATION"):
        AlpacaDataStreamAdapter(
            _auth(), symbols=("SPY", "AAPL"), state_root=root,
            sdk_stream_factory=factory)
    # a non-IEX feed violates the Batch-1 IEX-only scope
    with pytest.raises(AdapterRefused, match="SCOPE_VIOLATION"):
        AlpacaDataStreamAdapter(
            _auth(), feed="sip", state_root=root, sdk_stream_factory=factory)
    assert constructed["n"] == 0   # SDK never constructed for refused scope


def test_expired_and_revoked_refused(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    now = BASE
    with pytest.raises(AdapterRefused, match="AUTH_EXPIRED"):
        AlpacaDataStreamAdapter(
            _auth(valid_until=now - dt.timedelta(days=1)), state_root=root,
            sdk_stream_factory=FakeSdk, _now=lambda: now)
    with pytest.raises(AdapterRefused, match="AUTH_REVOKED"):
        AlpacaDataStreamAdapter(
            _auth(revoked=True), state_root=root, sdk_stream_factory=FakeSdk,
            _now=lambda: now)


# ---- message mapping ----

T0 = BASE + dt.timedelta(minutes=2)   # honest receipt: after minute close


def test_bars_and_corrections_flow_with_vendor_payloads(
        tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY", "QQQ"]},
                  frames=[_bar_frame("SPY"), _bar_frame("QQQ"),
                          _bar_frame("SPY", kind="correction", close="600.30")])
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk,
        _now=lambda: T0)
    adapter.subscribe(("SPY", "QQQ"), "iex")
    assert sdk.subscribed == [("SPY", "iex"), ("QQQ", "iex")]
    # subscribe's verified subscribed-status first, then the fake frames
    msgs = [adapter.poll(), adapter.poll(), adapter.poll(), adapter.poll()]
    kinds = [m.kind for m in msgs]
    assert kinds == ["status", "bar", "bar", "correction"]
    # real SDK shapes are ADAPTED to collector-normalized payloads
    assert msgs[1].payload["symbol"] == "SPY"
    assert msgs[1].payload["timestamp"] == "2026-12-08T14:30:00Z"
    assert msgs[1].payload["close"] == "600.20"
    assert msgs[1].received_at.tzinfo is not None   # honest local receipt
    assert adapter.poll() is None                    # queue drained
    adapter.close()
    assert sdk.closed is True


def test_correction_frame_maps_to_correction_kind(
        tmp_path, monkeypatch) -> None:
    """A late bar update carries the SAME minute-open t — through the real
    collector it must become a slot REVISION, never a phantom new slot."""
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY"]},
                  frames=[_bar_frame("SPY"),
                          _bar_frame("SPY", kind="correction", close="601.00")])
    adapter = AlpacaDataStreamAdapter(
        _auth(), symbols=("SPY",), state_root=root,
        sdk_stream_factory=lambda: sdk, _now=lambda: T0)
    adapter.subscribe(("SPY",), "iex")
    store = MinuteBarStore()
    collector = StreamCollector(store, root, symbols=("SPY",))
    for _ in range(3):   # status (subscribed) + bar + correction
        message = adapter.poll()
        if message is not None:
            collector.handle(message)
    monitor = collector.monitor.snapshot()
    assert monitor["revisions"] == 1
    assert monitor["bars_ingested"] == 1
    # exactly ONE distinct slot in the store
    slots = {b.ts_event_utc for b in store.load_all()}
    assert len(slots) == 1


# ---- subscription receipt cross-check ----

def test_subscription_receipt_mismatch_stops(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY"]})   # vendor silently dropped QQQ
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk)
    with pytest.raises(AdapterRefused, match="SUBSCRIPTION_MISMATCH"):
        adapter.subscribe(("SPY", "QQQ"), "iex")
    assert sdk.closed is True   # fail-closed: never run a half-feed


# ---- 429 daily stop ----

def _feed_errors(adapter: AlpacaDataStreamAdapter, sdk: FakeSdk, n: int) -> None:
    for _ in range(n):
        sdk.deliver({"kind": "error", "code": 429, "S": None, "t": None,
                     "o": None, "h": None, "l": None, "c": None, "v": None})


def test_three_429_in_day_stops(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY", "QQQ"]})
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk,
        _now=lambda: BASE)
    adapter.subscribe(("SPY", "QQQ"), "iex")
    _feed_errors(adapter, sdk, 3)
    # the 3 counted 429s surface first (already-delivered messages flow
    # before the stop), then the stop refuses everything further
    stopped = False
    for _ in range(10):
        try:
            adapter.poll()
        except AdapterRefused as exc:
            assert exc.reason == "FOUR29_DAILY_STOP"
            stopped = True
            break
    assert stopped
    with pytest.raises(AdapterRefused, match="FOUR29_DAILY_STOP"):
        adapter.poll()
    adapter.close()
    assert sdk.closed is True


def test_429_count_survives_restart(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    sdk1 = FakeSdk(receipts={"bars": ["SPY", "QQQ"]})
    adapter1 = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk1,
        _now=lambda: BASE)
    adapter1.subscribe(("SPY", "QQQ"), "iex")
    _feed_errors(adapter1, sdk1, 2)
    for _ in range(2):
        adapter1.poll()
    adapter1.close()

    sdk2 = FakeSdk(receipts={"bars": ["SPY", "QQQ"]})
    adapter2 = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk2,
        _now=lambda: BASE)
    adapter2.subscribe(("SPY", "QQQ"), "iex")
    _feed_errors(adapter2, sdk2, 1)
    stopped = False
    for _ in range(10):   # drain delivered messages; the persisted count
        try:              # (2 prior + 1 new) stops at the next refusal
            adapter2.poll()
        except AdapterRefused as exc:
            assert exc.reason == "FOUR29_DAILY_STOP"
            stopped = True
            break
    assert stopped
    with pytest.raises(AdapterRefused, match="FOUR29_DAILY_STOP"):
        adapter2.poll()


# ---- lifecycle ----

def test_close_idempotent(tmp_path, monkeypatch) -> None:
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY", "QQQ"]})
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk)
    adapter.subscribe(("SPY", "QQQ"), "iex")
    adapter.close()
    adapter.close()   # second close: no-op
    assert sdk.closed is True


def test_sdk_factory_failure_surfaces_to_session_layer(
        tmp_path, monkeypatch) -> None:
    """SDK construction/subscribe failures are NOT swallowed here — the
    session-level ReconnectingStream owns recovery (responsibility split)."""
    root = _state_root(tmp_path, monkeypatch)

    def broken_factory() -> FakeSdk:
        raise OSError("tcp refused")

    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=broken_factory)
    with pytest.raises(OSError):
        adapter.subscribe(("SPY", "QQQ"), "iex")


def test_adapter_in_reconnecting_stream_loop(tmp_path, monkeypatch) -> None:
    """The REAL adapter drives the round-1 state machine: bars reach the
    collector pump through ReconnectingStream + StreamCollector."""
    root = _state_root(tmp_path, monkeypatch)
    sdk = FakeSdk(receipts={"bars": ["SPY", "QQQ"]},
                  frames=[{"kind": "connection", "S": None, "t": None,
                           "o": None, "h": None, "l": None, "c": None,
                           "v": None},
                          _bar_frame("SPY"), _bar_frame("QQQ")])
    store = MinuteBarStore()
    collector = StreamCollector(store, root, symbols=("SPY", "QQQ"))
    adapter = AlpacaDataStreamAdapter(
        _auth(), state_root=root, sdk_stream_factory=lambda: sdk,
        _now=lambda: T0)
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ")), lambda: adapter,
        clock=lambda: T0, sleep=lambda s: None, pump=collector.handle)
    stream.run(collector.handle, until=lambda: collector.monitor.snapshot()
               ["bars_ingested"] >= 2)
    monitor = collector.monitor.snapshot()
    assert monitor["bars_ingested"] == 2
