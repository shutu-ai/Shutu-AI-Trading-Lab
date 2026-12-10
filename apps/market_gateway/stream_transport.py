"""A2 stream transport seam + reconnect/backoff/auth-timeout state machine.

The seam (A2 core, T0 D1 "REUSE alpaca-py + own stream wrapper"): all
vendor contact lives behind :class:`AlpacaStreamTransport`-shaped
objects; :class:`ReconnectingStream` drives ANY transport through the
connect → authenticate (10 s window) → subscribe → consume lifecycle
with exponential backoff, resubscription on reconnect, staleness
detection and the AUTH-A-RT stop condition (>=3 consecutive
401/403/406/407 → auto-disconnect). Everything is driven by injected
``clock``/``sleep`` — deterministic, offline, thread-free; a live run
is a future wiring concern that stays behind the same protocol.

LIVE BRIDGE STATUS (honest, gate-consistent): the round-1 GUARD-ONLY
placeholder (``AlpacaStreamTransport``) is RETIRED — the real seam lives
in ``apps.market_gateway.alpaca_real_factory`` (``real_sdk_stream_factory``
+ ``RealSdkBridge``), offline-verified against the installed alpaca-py
0.45.0 surface and driving the round-2 ``AlpacaDataStreamAdapter``. The
old class remains as a loud tombstone: stale imports refuse with
``GUARD_RETIRED`` pointing at the real seam. A live connection happens
only through the operator-run acceptance harness (BLOCKED_ENV until
credentials + a signed AUTH-A-RT record exist).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable, Mapping, Protocol

from apps.market_gateway.collection_session import AuthorizationRecord, BlockedEnv
from apps.market_gateway.stream_sdk_lock import verify_sdk_lock

__all__ = [
    "AlpacaStreamTransport",
    "ReconnectingStream",
    "StreamConfig",
    "StreamMessage",
    "StreamState",
    "StreamStats",
    "StreamTransport",
    "TERMINAL_TRANSPORT_REASONS",
]

#: error codes that count toward the AUTH-A-RT auto-disconnect stop
#: condition (401/403/406/407 — directive §stop-1). 405 stays transient.
_AUTH_LIKE_STOP_CODES = frozenset({401, 403, 406, 407})

# Transport refusals that reconnecting cannot cure: the session stops
# fail-closed with the reason carried (directive §2 — 授权过期/撤销与
# 429 日停止不因重连恢复). Runtime consumers may import the public alias.
TERMINAL_TRANSPORT_REASONS = frozenset({
    "AUTH_NOT_YET_VALID", "AUTH_EXPIRED", "AUTH_REVOKED", "SCOPE_VIOLATION",
    "FOUR29_DAILY_STOP", "SUBSCRIPTION_MISMATCH", "SDK_LOCK_VIOLATION",
    "LEDGER_CORRUPT", "STATE_ROOT_REQUIRED", "ADAPTER_CLOSED",
})
_TERMINAL_TRANSPORT_REASONS = TERMINAL_TRANSPORT_REASONS


class StreamState(StrEnum):
    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    AUTHENTICATING = "AUTHENTICATING"
    AUTHENTICATED = "AUTHENTICATED"
    SUBSCRIBED = "SUBSCRIBED"
    RECONNECTING = "RECONNECTING"
    STOPPED = "STOPPED"


@dataclass(frozen=True)
class StreamMessage:
    """One vendor-framed message (already decoded from the wire)."""

    kind: str                    # "status" | "bar" | "correction" | "error"
    payload: Mapping[str, Any]
    received_at: dt.datetime     # aware UTC — local receipt (honest clock)
    code: int | None = None      # vendor error code when kind == "error"


class StreamTransport(Protocol):
    """Non-blocking vendor seam: poll returns the next pending message
    or None (nothing pending). Deterministic offline tests drive it
    with scripted queues; a live bridge drains its SDK queue into it."""

    def poll(self) -> StreamMessage | None: ...
    def subscribe(self, symbols: tuple[str, ...], feed: str) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class StreamConfig:
    symbols: tuple[str, ...] = ("SPY", "QQQ")
    feed: str = "iex"
    auth_timeout_s: float = 10.0          # AUTH-A-RT: auth within 10 s
    staleness_timeout_s: float = 90.0     # data-staleness detection window
    backoff_base_s: float = 1.0
    backoff_max_s: float = 60.0
    max_reconnects: int = 8
    poll_interval_s: float = 0.5          # idle poll pacing (injected clock)


@dataclass(frozen=True)
class StreamStats:
    connects: int = 0
    reconnects: int = 0
    auth_timeouts: int = 0
    errors: int = 0
    messages: int = 0
    consecutive_auth_like_failures: int = 0
    last_message_at: dt.datetime | None = None
    stop_reason: str | None = None
    last_transport_failure: str | None = None


@dataclass
class _MutableStats:
    connects: int = 0
    reconnects: int = 0
    auth_timeouts: int = 0
    errors: int = 0
    messages: int = 0
    consecutive_auth_like_failures: int = 0
    last_message_at: dt.datetime | None = None
    stop_reason: str | None = None
    last_transport_failure: str | None = None

    def frozen(self) -> StreamStats:
        return StreamStats(**self.__dict__)


class ReconnectingStream:
    """Deterministic lifecycle driver over a transport factory.

    ``step()`` performs exactly one transition (connect / poll one
    message / timers / backoff sleep); ``run()`` loops it until
    ``until()`` is true or the stream stops. Never spawns threads.
    """

    def __init__(
        self,
        config: StreamConfig,
        factory: Callable[[], StreamTransport],
        *,
        clock: Callable[[], dt.datetime],
        sleep: Callable[[float], None],
        rng_backoff: Callable[[], float] | None = None,
        pump: Callable[[StreamMessage], None] | None = None,
    ) -> None:
        self._config = config
        self._factory = factory
        self._clock = clock
        self._sleep = sleep
        self._rng_backoff = rng_backoff or (lambda: 0.0)
        self._pump: Callable[[StreamMessage], None] | None = pump
        self._stats = _MutableStats()
        self._state = StreamState.DISCONNECTED
        self._transport: StreamTransport | None = None
        self._connect_started: dt.datetime | None = None
        self._reconnects_used = 0
        self._backoff_step = 0

    # -- public surface --------------------------------------------------------

    @property
    def state(self) -> StreamState:
        return self._state

    @property
    def stats(self) -> StreamStats:
        return self._stats.frozen()

    @property
    def transport(self) -> StreamTransport | None:
        """The live transport (guard-wrapped adapter), or None before the
        first connect — D2 observability reads diagnostics through it."""
        return self._transport

    def is_stale(self, now: dt.datetime) -> bool:
        """True while connected but no message has arrived within the
        staleness window (detection only — never auto-stops)."""
        if self._state not in (StreamState.AUTHENTICATED, StreamState.SUBSCRIBED):
            return False
        if self._stats.last_message_at is None:
            return False
        return (now - self._stats.last_message_at).total_seconds() > \
            self._config.staleness_timeout_s

    def run(self, pump: Callable[[StreamMessage], None], *,
            until: Callable[[], bool] | None = None) -> None:
        self._pump = pump
        while not (until is not None and until()):
            if not self.step():
                break

    def stop(self, reason: str = "STOPPED_BY_CALLER") -> None:
        """Public lifecycle stop: closes the active transport (a left-open
        WS would exhaust the vendor's 1-connection-per-key limit on the
        next session)."""
        self._stop(reason)

    def step(self) -> bool:
        """One transition; False once the stream has STOPPED."""
        if self._state is StreamState.STOPPED:
            return False
        if self._transport is None:
            self._connect()
            return self._state is not StreamState.STOPPED
        try:
            message = self._transport.poll()
        except Exception as exc:
            self._handle_transport_failure(exc)
            return self._state is not StreamState.STOPPED
        if message is None:
            self._handle_idle()
            return self._state is not StreamState.STOPPED
        self._handle_message(message)
        return self._state is not StreamState.STOPPED

    # -- transitions -----------------------------------------------------------

    def _connect(self) -> None:
        try:
            self._transport = self._factory()
        except Exception as exc:
            # a connect that cannot even be established is a transport
            # failure like any other: backoff/reconnect budget applies
            self._transport = None
            self._handle_transport_failure(exc)
            return
        self._stats.connects += 1
        self._connect_started = self._clock()
        self._state = StreamState.AUTHENTICATING

    def _handle_message(self, message: StreamMessage) -> None:
        self._stats.messages += 1
        self._stats.last_message_at = message.received_at
        if message.kind == "status":
            state = str(message.payload.get("state", ""))
            if state == "authenticated" and \
                    self._state is StreamState.AUTHENTICATING:
                self._state = StreamState.AUTHENTICATED
                assert self._transport is not None
                try:
                    self._transport.subscribe(self._config.symbols,
                                              self._config.feed)
                except Exception as exc:
                    self._handle_transport_failure(exc)
                    return
            elif state == "subscribed" and \
                    self._state is StreamState.AUTHENTICATED:
                self._state = StreamState.SUBSCRIBED
                # healthy subscription reached: backoff starts from base again
                self._backoff_step = 0
            return
        if message.kind == "error":
            self._stats.errors += 1
            self._handle_error(message)
            return
        if message.kind in ("bar", "correction") and \
                self._state in (StreamState.AUTHENTICATED, StreamState.SUBSCRIBED):
            # only a REAL market-data delivery in a live session resets
            # the auth-like streak — a pre-auth or unknown frame must not
            self._stats.consecutive_auth_like_failures = 0
            if self._pump is not None:
                self._pump(message)

    def _close_transport(self) -> None:
        if self._transport is not None:
            transport = self._transport
            self._transport = None
            try:
                transport.close()
            except Exception:
                # cleanup must never abort the state machine mid-stop
                pass

    def _handle_error(self, message: StreamMessage) -> None:
        code = message.code
        if code in _AUTH_LIKE_STOP_CODES:
            self._stats.consecutive_auth_like_failures += 1
            if self._stats.consecutive_auth_like_failures >= 3:
                self._stop("AUTO_DISCONNECT_AUTH")
            return
        # any other vendor error is a transient failure of the connection
        self._handle_transport_failure()

    def _handle_idle(self) -> None:
        assert self._clock is not None and self._connect_started is not None
        now = self._clock()
        if self._state is StreamState.AUTHENTICATING and \
                (now - self._connect_started).total_seconds() >= \
                self._config.auth_timeout_s:
            self._stats.auth_timeouts += 1
            self._handle_transport_failure()
            return
        self._sleep(self._config.poll_interval_s)

    def _handle_transport_failure(self, exc: BaseException | None = None) -> None:
        if exc is not None:
            # live-run diagnosability (§6): the heartbeat must be able to
            # say WHY the stream keeps failing
            self._stats.last_transport_failure = (
                f"{type(exc).__name__}: {getattr(exc, 'reason', '')} {exc}"[:300])
        reason = getattr(exc, "reason", None)
        if isinstance(reason, str) and reason in _TERMINAL_TRANSPORT_REASONS:
            # a refusal that cannot recover by reconnecting (expired or
            # revoked authorization, scope violation, persisted 429 day
            # stop, receipt mismatch, SDK lock) STOPS fail-closed with the
            # reason carried — the reconnect budget is never burned on it
            self._stop(reason)
            return
        self._close_transport()
        if self._reconnects_used >= self._config.max_reconnects:
            self._stop("RECONNECT_BUDGET_EXHAUSTED")
            return
        delay = min(
            self._config.backoff_base_s * (2 ** self._backoff_step)
            * (1.0 + self._rng_backoff()),
            self._config.backoff_max_s,
        )
        self._backoff_step += 1
        self._reconnects_used += 1
        self._stats.reconnects += 1
        self._state = StreamState.RECONNECTING
        self._sleep(delay)
        self._connect()

    def _stop(self, reason: str) -> None:
        self._close_transport()
        self._stats.stop_reason = reason
        self._state = StreamState.STOPPED


class AlpacaStreamTransport:
    """RETIRED (round-3): the GUARD-ONLY placeholder this class once was
    is superseded by ``apps.market_gateway.alpaca_real_factory``
    (``real_sdk_stream_factory`` + ``RealSdkBridge``) driving the round-2
    ``AlpacaDataStreamAdapter``. Kept as a name only so stale imports fail
    loudly; constructing it refuses."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise BlockedEnv(
            "GUARD_RETIRED",
            "AlpacaStreamTransport was the round-1 GUARD-ONLY placeholder — "
            "the real seam is apps.market_gateway.alpaca_real_factory"
            ".real_sdk_stream_factory + AlpacaDataStreamAdapter")
