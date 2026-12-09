"""Continuous authorization validation (directive §2: valid_from,
valid_until and revocation are re-checked DURING the run — not only at
construction). A guard transport re-validates on a cadence; terminal
authorization reasons stop the stream fail-closed (no reconnect loop
burning budget against an authorization that cannot recover).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from apps.market_gateway.alpaca_real_factory import RealSdkBridge
from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
    AlpacaDataStreamAdapter,
)
from apps.market_gateway.auth_guard_transport import AuthorizationGuardTransport
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.stream_transport import ReconnectingStream, StreamConfig, StreamMessage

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


class _FakeTransport:
    def __init__(self, *, poll: Any = None) -> None:
        self.subscribed: list[tuple[tuple[str, ...], str]] = []
        self.closed = False
        self._poll = poll   # message | None | callable

    def subscribe(self, symbols: tuple[str, ...], feed: str) -> None:
        self.subscribed.append((symbols, feed))

    def poll(self) -> Any:
        if callable(self._poll):
            return self._poll()
        return self._poll

    def close(self) -> None:
        self.closed = True


def _msg(kind: str = "bar") -> StreamMessage:
    return StreamMessage(kind=kind, payload={"symbol": "SPY"},
                         received_at=BASE)


# ---- valid_from (new) ----

def test_valid_from_refused() -> None:
    auth = _auth(valid_from=BASE + dt.timedelta(days=1),
                 valid_until=BASE + dt.timedelta(days=91))
    with pytest.raises(AdapterRefused, match="AUTH_NOT_YET_VALID"):
        auth.validate(BASE)
    auth.validate(BASE + dt.timedelta(days=2))   # inside the window: ok


def test_valid_from_refused_at_adapter_construction(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    auth = _auth(valid_from=BASE + dt.timedelta(days=1),
                 valid_until=BASE + dt.timedelta(days=91))
    with pytest.raises(AdapterRefused, match="AUTH_NOT_YET_VALID"):
        AlpacaDataStreamAdapter(auth, state_root=root,
                                sdk_stream_factory=lambda: object(),
                                _now=lambda: BASE)


# ---- guard transport ----

def test_naive_clock_refused_guard() -> None:
    guard = AuthorizationGuardTransport(
        _FakeTransport(), _auth(),
        clock=lambda: dt.datetime(2026, 12, 8, 14, 30))   # naive
    with pytest.raises(AdapterRefused, match="NAIVE_CLOCK"):
        guard.poll()


def test_guard_revalidates_on_cadence() -> None:
    """valid_until = BASE+60s, revalidate every 30s: the check at BASE+70s
    refuses AUTH_EXPIRED — a grant that expires MID-SESSION cannot keep
    the stream running on a construction-time-only check."""
    clock = _Clock(BASE)
    auth = _auth(valid_until=BASE + dt.timedelta(seconds=60))
    inner = _FakeTransport(poll=_msg())
    guard = AuthorizationGuardTransport(
        inner, auth, revalidate_every=dt.timedelta(seconds=30), clock=clock)
    guard.subscribe(("SPY",), "iex")          # t=BASE: first check, ok
    assert guard.poll() is not None           # t=BASE: not due, passes through
    clock.now = BASE + dt.timedelta(seconds=35)
    assert guard.poll() is not None           # due (35s >= 30s), inside window
    clock.now = BASE + dt.timedelta(seconds=70)
    with pytest.raises(AdapterRefused, match="AUTH_EXPIRED"):
        guard.poll()                          # due again, window closed
    assert inner.closed is False              # guard refuses; closer is the session


# ---- diagnostics passthrough (D2 observability, 2026-12-09) ----

def test_guard_diagnostics_passthrough() -> None:
    inner = _FakeTransport(poll=_msg())
    inner.diagnostics = lambda: {"adapter_out_pending": 3}   # type: ignore[attr-defined]
    guard = AuthorizationGuardTransport(inner, _auth())
    assert guard.diagnostics() == {"adapter_out_pending": 3}


def test_guard_diagnostics_absent_inner_degrades_to_empty() -> None:
    """Offline fakes (and any transport without the surface) must not
    break the heartbeat — diagnostics degrade to an empty mapping."""
    guard = AuthorizationGuardTransport(_FakeTransport(poll=_msg()), _auth())
    assert guard.diagnostics() == {}


def test_guard_revocation_mid_session() -> None:
    clock = _Clock(BASE)
    auth = _auth()
    inner = _FakeTransport(poll=_msg())
    guard = AuthorizationGuardTransport(
        inner, auth, revalidate_every=dt.timedelta(seconds=30), clock=clock)
    guard.subscribe(("SPY",), "iex")
    auth.revoked = True   # operator revokes while the session runs
    clock.now = BASE + dt.timedelta(seconds=31)
    with pytest.raises(AdapterRefused, match="AUTH_REVOKED"):
        guard.poll()


def test_guard_passes_messages_through() -> None:
    inner = _FakeTransport(poll=_msg())
    guard = AuthorizationGuardTransport(
        inner, _auth(),
        revalidate_every=dt.timedelta(hours=1),
        clock=lambda: BASE)
    guard.subscribe(("SPY", "QQQ"), "iex")
    assert inner.subscribed == [(("SPY", "QQQ"), "iex")]
    assert guard.poll().kind == "bar"
    guard.close()
    assert inner.closed is True


# ---- terminal stop classification in ReconnectingStream ----

def test_terminal_auth_reason_stops_not_reconnects() -> None:
    """AUTH_EXPIRED from poll() must STOP the stream (reason carried),
    never burn the reconnect budget on a grant that cannot recover."""
    clock = _Clock(BASE)
    auth = _auth(valid_until=BASE + dt.timedelta(seconds=60))
    # status → authenticated drives the stream's subscribe path
    inner = _FakeTransport(
        poll=StreamMessage(kind="status", payload={"state": "authenticated"},
                           received_at=BASE))
    guard = AuthorizationGuardTransport(
        inner, auth, revalidate_every=dt.timedelta(seconds=30), clock=clock)
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ")),
        lambda: guard, clock=clock, sleep=lambda s: None)
    stream.step()   # connect (t=BASE)
    stream.step()   # poll: status authenticated → guard subscribes (last=BASE)
    clock.now = BASE + dt.timedelta(seconds=70)   # past valid_until (BASE+60)
    stream.step()   # poll: guard revalidates (70s >= 30s) → AUTH_EXPIRED
    assert stream.state.value == "STOPPED"
    assert stream.stats.stop_reason == "AUTH_EXPIRED"
    assert stream.stats.reconnects == 0


def test_non_terminal_failure_still_recovers() -> None:
    """Round-1 behavior pin: a generic transport exception still goes
    through the backoff/reconnect path (one step = failure + reconnect)."""
    inner = _FakeTransport()

    def boom() -> Any:
        raise RuntimeError("connection dropped")

    inner._poll = boom
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ")),
        lambda: inner, clock=lambda: BASE, sleep=lambda s: None)
    stream.step()          # connect
    stream.step()          # poll raises RuntimeError → reconnect happens
    assert stream.stats.reconnects == 1
    assert stream.state.value == "AUTHENTICATING"   # reconnected, not stopped


def test_four29_daily_stop_is_terminal() -> None:
    """The adapter's persisted 429 day-stop must also terminate without
    reconnect attempts (the counter cannot recover by reconnecting)."""
    inner = _FakeTransport()

    def refused() -> Any:
        raise AdapterRefused("FOUR29_DAILY_STOP", "3 vendor 429s today")

    inner._poll = refused
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ")),
        lambda: inner, clock=lambda: BASE, sleep=lambda s: None)
    stream.step()
    stream.step()
    assert stream.state.value == "STOPPED"
    assert stream.stats.stop_reason == "FOUR29_DAILY_STOP"
    assert stream.stats.reconnects == 0


# ---- helpers ----

class _Clock:
    """Mutable test clock — the test moves ``now`` between steps."""

    def __init__(self, start: dt.datetime) -> None:
        self.now = start

    def __call__(self) -> dt.datetime:
        return self.now


def _root(tmp_path, monkeypatch):
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True, exist_ok=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    from trading_lab.data.dev_root import DevStateRoot
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
