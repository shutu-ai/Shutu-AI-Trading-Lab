"""A2 transport seam: reconnect/backoff/auth-timeout state machine.

All scenarios run on scripted FakeTransports with an injected clock —
no threads, no network. The live alpaca bridge is guard-tested only
(BLOCKED_ENV without an AuthorizationRecord, SDK lock before anything).
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable

import pytest

from apps.market_gateway.stream_transport import (
    ReconnectingStream,
    StreamConfig,
    StreamMessage,
)

BASE = dt.datetime(2026, 12, 7, 14, 30, 0, tzinfo=dt.timezone.utc)


class FakeClock:
    def __init__(self) -> None:
        self._now = BASE

    def now(self) -> dt.datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += dt.timedelta(seconds=seconds)


class FakeTransport:
    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.subscribes: list[tuple[tuple[str, ...], str]] = []
        self.closed = False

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


class FactoryRecorder:
    """Returns scripted transports; beyond the script it either builds
    from ``default`` or refuses (proving the loop never over-consults)."""

    def __init__(self, transports: list[FakeTransport],
                 default: Callable[[], FakeTransport] | None = None) -> None:
        self._transports = list(transports)
        self._default = default
        self.created: list[FakeTransport] = []

    def __call__(self) -> FakeTransport:
        if self._transports:
            transport = self._transports.pop(0)
        elif self._default is not None:
            transport = self._default()
        else:
            raise AssertionError("factory consulted beyond scripted transports")
        self.created.append(transport)
        return transport


def _status(state: str, clock: FakeClock) -> StreamMessage:
    return StreamMessage(kind="status", payload={"state": state},
                         received_at=clock.now(), code=None)


def _bar(clock: FakeClock, symbol: str = "SPY") -> StreamMessage:
    return StreamMessage(
        kind="bar",
        payload={"symbol": symbol, "timestamp": "2026-12-07T14:30:00Z",
                 "open": "600.0", "high": "600.5", "low": "599.5",
                 "close": "600.2", "volume": "12500"},
        received_at=clock.now(), code=None,
    )


def _error(clock: FakeClock, code: int) -> StreamMessage:
    return StreamMessage(kind="error", payload={"msg": "limit"},
                         received_at=clock.now(), code=code)


def _run_until_pumped(stream: ReconnectingStream, pump: list[Any], n: int) -> None:
    stream.run(pump.append, until=lambda: len(pump) >= n)


def _broken_transport() -> FakeTransport:
    return FakeTransport([OSError("conn refused")])


def test_happy_path_auth_then_subscribe_then_bars() -> None:
    clock = FakeClock()
    transport = FakeTransport([
        _status("authenticated", clock),
        _status("subscribed", clock),
        _bar(clock),
        _bar(clock),
    ])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 2)
    assert len(pumped) == 2
    assert transport.subscribes == [(("SPY", "QQQ"), "iex")]
    assert stream.state == "SUBSCRIBED"
    assert stream.stats.messages == 4  # auth + subscribed + 2 bars
    assert stream.stats.connects == 1
    assert stream.stats.reconnects == 0


def test_auth_timeout_triggers_reconnect() -> None:
    clock = FakeClock()
    silent = FakeTransport([])          # never authenticates
    good = FakeTransport([_status("authenticated", clock),
                          _status("subscribed", clock),
                          _bar(clock)])
    factory = FactoryRecorder([silent, good])
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), auth_timeout_s=10.0,
                     backoff_base_s=1.0, poll_interval_s=0.5),
        factory, clock=clock.now, sleep=clock.advance)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    assert stream.stats.auth_timeouts == 1
    assert silent.closed is True
    assert stream.stats.reconnects == 1
    assert len(pumped) == 1


def test_backoff_sequence_doubles_and_caps() -> None:
    clock = FakeClock()
    factory = FactoryRecorder([_broken_transport()], default=_broken_transport)
    sleeps: list[float] = []
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=1.0,
                     backoff_max_s=5.0, max_reconnects=3),
        factory, clock=clock.now,
        sleep=lambda s: (sleeps.append(s), clock.advance(s)),
        rng_backoff=lambda: 0.0)
    stream.run(lambda _msg: None, until=lambda: False)
    assert sleeps == [1.0, 2.0, 4.0]
    assert stream.state == "STOPPED"
    assert stream.stats.stop_reason == "RECONNECT_BUDGET_EXHAUSTED"
    assert stream.stats.reconnects == 3


def test_resubscribe_on_reconnect() -> None:
    clock = FakeClock()
    first = FakeTransport([OSError("dropped")])
    second = FakeTransport([_status("authenticated", clock),
                            _status("subscribed", clock),
                            _bar(clock)])
    factory = FactoryRecorder([first, second])
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=1.0),
        factory, clock=clock.now, sleep=clock.advance, rng_backoff=lambda: 0.0)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    assert second.subscribes == [(("SPY", "QQQ"), "iex")]
    assert stream.stats.reconnects == 1


def test_three_consecutive_auth_like_errors_stops() -> None:
    clock = FakeClock()
    transport = FakeTransport([_error(clock, 407), _error(clock, 407),
                               _error(clock, 407), _bar(clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    stream.run(lambda _msg: None, until=lambda: False)
    assert stream.state == "STOPPED"
    assert stream.stats.stop_reason == "AUTO_DISCONNECT_AUTH"
    assert stream.stats.consecutive_auth_like_failures == 3
    assert len(factory.created) == 1   # factory never consulted again


def test_success_resets_consecutive_auth_like_counter() -> None:
    clock = FakeClock()
    transport = FakeTransport([_status("authenticated", clock),
                               _status("subscribed", clock),
                               _error(clock, 407), _error(clock, 407),
                               _bar(clock), _error(clock, 407),
                               _bar(clock), _bar(clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 3)
    assert stream.stats.stop_reason is None
    assert stream.stats.consecutive_auth_like_failures == 0


def test_transport_failure_then_success_reconnects_with_backoff() -> None:
    clock = FakeClock()
    broken = FakeTransport([OSError("dropped")])
    good = FakeTransport([_status("authenticated", clock),
                          _status("subscribed", clock),
                          _bar(clock)])
    factory = FactoryRecorder([broken, good])
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=2.0),
        factory, clock=clock.now, sleep=clock.advance, rng_backoff=lambda: 0.0)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    assert stream.stats.reconnects == 1
    assert broken.closed is True
    assert len(pumped) == 1


def test_staleness_detected_while_connected() -> None:
    clock = FakeClock()
    transport = FakeTransport([_status("authenticated", clock),
                               _status("subscribed", clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), staleness_timeout_s=90.0),
        factory, clock=clock.now, sleep=clock.advance)
    while stream.step() and stream.state != "SUBSCRIBED":
        pass
    assert stream.is_stale(clock.now()) is False
    clock.advance(91.0)
    assert stream.is_stale(clock.now()) is True


def test_alpaca_bridge_refuses_without_authorization_record() -> None:
    from apps.market_gateway.stream_transport import AlpacaStreamTransport

    with pytest.raises(Exception, match="BLOCKED_ENV"):
        AlpacaStreamTransport(authorization_record=None)


def test_alpaca_bridge_checks_sdk_lock_before_anything(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.metadata

    from apps.market_gateway.stream_transport import AlpacaStreamTransport

    monkeypatch.setattr(importlib.metadata, "version",
                        lambda _name: "0.46.0")
    with pytest.raises(Exception, match="SDK_LOCK_VIOLATION"):
        AlpacaStreamTransport(authorization_record=None)


# ---- review-fix regressions (2026-12-08 findings #6) ----

def test_public_stop_closes_transport_and_reports_reason() -> None:
    clock = FakeClock()
    transport = FakeTransport([_status("authenticated", clock),
                               _status("subscribed", clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    while stream.step() and stream.state != "SUBSCRIBED":
        pass
    stream.stop()
    assert stream.state == "STOPPED"
    assert stream.stats.stop_reason == "STOPPED_BY_CALLER"
    assert transport.closed is True


def test_factory_failure_is_transport_failure_not_crash() -> None:
    clock = FakeClock()
    good = FakeTransport([_status("authenticated", clock),
                          _status("subscribed", clock),
                          _bar(clock)])
    transports = [good]
    calls = {"n": 0}

    def flaky_factory() -> FakeTransport:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("TCP connect refused")
        return transports.pop(0)

    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=1.0),
        flaky_factory, clock=clock.now, sleep=clock.advance,
        rng_backoff=lambda: 0.0)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    assert stream.stats.reconnects == 1
    assert len(pumped) == 1


def test_subscribe_failure_triggers_reconnect() -> None:
    clock = FakeClock()

    class _RaisingSubscribe(FakeTransport):
        def subscribe(self, symbols, feed):
            super().subscribe(symbols, feed)
            raise OSError("broken pipe during subscribe")

    first = _RaisingSubscribe([_status("authenticated", clock)])
    second = FakeTransport([_status("authenticated", clock),
                            _status("subscribed", clock),
                            _bar(clock)])
    factory = FactoryRecorder([first, second])
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=1.0),
        factory, clock=clock.now, sleep=clock.advance, rng_backoff=lambda: 0.0)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    assert stream.stats.reconnects == 1
    assert first.closed is True


def test_non_bar_frame_does_not_reset_auth_like_streak() -> None:
    clock = FakeClock()
    transport = FakeTransport([_status("authenticated", clock),
                               _status("subscribed", clock),
                               _error(clock, 407), _error(clock, 407),
                               StreamMessage(kind="heartbeat",
                                             payload={},
                                             received_at=clock.now()),
                               _error(clock, 407), _bar(clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    pumped: list[Any] = []
    stream.run(pumped.append, until=lambda: len(pumped) >= 1)
    assert stream.state == "STOPPED"
    assert stream.stats.stop_reason == "AUTO_DISCONNECT_AUTH"


def test_subscribed_status_ignored_before_authentication() -> None:
    clock = FakeClock()
    transport = FakeTransport([_status("subscribed", clock),   # pre-auth noise
                               _status("authenticated", clock),
                               _status("subscribed", clock)])
    factory = FactoryRecorder([transport])
    stream = ReconnectingStream(StreamConfig(symbols=("SPY", "QQQ")),
                                factory, clock=clock.now, sleep=clock.advance)
    while stream.step() and stream.state != "SUBSCRIBED":
        pass
    assert stream.state == "SUBSCRIBED"
    # subscribe must have been sent exactly once, AFTER authentication
    assert len(transport.subscribes) == 1


def test_backoff_resets_after_healthy_session() -> None:
    clock = FakeClock()
    first = FakeTransport([_status("authenticated", clock),
                           _status("subscribed", clock),
                           OSError("drop after healthy run")])
    second = FakeTransport([_status("authenticated", clock),
                            _status("subscribed", clock),
                            _bar(clock)])
    factory = FactoryRecorder([first, second])
    sleeps: list[float] = []
    stream = ReconnectingStream(
        StreamConfig(symbols=("SPY", "QQQ"), backoff_base_s=2.0),
        factory, clock=clock.now,
        sleep=lambda s: (sleeps.append(s), clock.advance(s)),
        rng_backoff=lambda: 0.0)
    pumped: list[Any] = []
    _run_until_pumped(stream, pumped, 1)
    # the drop happened AFTER a healthy subscribed session: the next
    # backoff starts from base again, not from an accumulated exponent
    assert sleeps == [2.0]
    assert len(pumped) == 1
