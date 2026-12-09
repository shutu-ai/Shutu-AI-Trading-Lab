"""A-line REAL alpaca-py stream adapter — offline-mock verified.

Replaces the Round-1 GUARD-ONLY placeholder. The adapter implements the
existing ``StreamTransport`` protocol over alpaca-py 0.45.0's data-stream
surface:

- **Responsibility split (pinned by tests)**: the SDK owns TCP/auth-level
  connect and reconnect; our ``ReconnectingStream`` (Round 1) owns
  session-level recovery — auth window, (re)subscription, staleness,
  stop conditions. SDK construction/subscribe failures therefore
  PROPAGATE out of this adapter and are handled by the session layer.
- **Message mapping**: real vendor bar/correction frames (`S/t/o/h/l/c/v`,
  minute-open ``t``) map to ``bar``/``correction`` StreamMessages with the
  vendor payload preserved; a correction keeps the SAME slot and flows
  into the collector's revision path — never a phantom slot.
- **Subscription receipt cross-check**: after subscribing, the vendor's
  receipt must cover EXACTLY the requested symbols — a silently dropped
  symbol stops the adapter fail-closed (never run a half-feed).
- **429 daily stop**: ≥3 vendor 429s per UTC day → refuse further polls;
  the counter is persisted under the DevStateRoot and survives restart.
- **Authorization gates** (before any SDK construction): SDK lock,
  Batch-1 scope (SPY/QQQ, feed iex), validity window, revocation.

The real alpaca-py factory is code-present but is exercised only after
AUTH-A-RT Batch 1 is granted and the operator supplies credentials; all
verification in this round runs against the offline fake implementing
exactly the surface used here. No real connection occurs in tests.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections import deque
from typing import Any, Callable, Mapping

from apps.market_gateway.collection_session import (
    MAX_STREAM_SUBSCRIPTIONS,
    AuthorizationRecord,
    STREAM_SYMBOL_UNIVERSE,
)
from apps.market_gateway.stream_sdk_lock import SDKLockError, verify_sdk_lock
from trading_lab.data.dev_root import DevStateRoot

__all__ = [
    "AdapterAuthorization", "AdapterRefused", "AlpacaDataStreamAdapter",
    "MAX_STREAM_SUBSCRIPTIONS", "STREAM_SYMBOL_UNIVERSE",
]

_MAX_STREAM_SUBSCRIPTIONS = MAX_STREAM_SUBSCRIPTIONS   # 30 — Batch-2 pinned
_BATCH1_FEED = "iex"
_LEDGER_SCHEMA = "r10_four29_ledger_v1"


class AdapterRefused(RuntimeError):
    """An adapter-level gate refused — no SDK use, fail-closed."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class AdapterAuthorization:
    """Batch-1 authorization facts bound to a parsed AuthorizationRecord:
    live status (validity window, revocation) plus the scope the adapter
    may enforce at construction."""

    def __init__(self, record: AuthorizationRecord, *, symbols: tuple[str, ...],
                 feed: str, valid_from: dt.datetime, valid_until: dt.datetime,
                 revoked: bool) -> None:
        self.record = record
        self.symbols = tuple(symbols)
        self.feed = feed
        self.valid_from = valid_from
        self.valid_until = valid_until
        self.revoked = revoked

    def validate(self, now: dt.datetime) -> None:
        if now.tzinfo is None:
            raise AdapterRefused(
                "NAIVE_CLOCK",
                "authorization validation requires a timezone-aware clock")
        record_scope = self.record.license.scope
        if not self.symbols or \
                len(set(self.symbols)) > _MAX_STREAM_SUBSCRIPTIONS:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"adapter subscriptions {len(set(self.symbols))} violate "
                f"the signed ceiling of {_MAX_STREAM_SUBSCRIPTIONS}")
        if set(self.symbols) - STREAM_SYMBOL_UNIVERSE:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"adapter symbols {sorted(set(self.symbols) - STREAM_SYMBOL_UNIVERSE)} "
                "outside the signed AUTH-A-RT stream universe")
        if self.feed != _BATCH1_FEED:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"feed {self.feed!r} violates the signed IEX-only scope")
        if set(record_scope.symbols) - STREAM_SYMBOL_UNIVERSE:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"authorization record scope {sorted(set(record_scope.symbols))} "
                "exceeds the signed AUTH-A-RT stream universe")
        if str(record_scope.feed) != _BATCH1_FEED:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"authorization record feed {record_scope.feed!r} is not "
                f"{_BATCH1_FEED!r}")
        if set(self.symbols) - set(record_scope.symbols):
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                "adapter symbols exceed the authorization record's scope")
        if now < self.valid_from:
            raise AdapterRefused(
                "AUTH_NOT_YET_VALID",
                f"authorization valid from {self.valid_from.isoformat()} "
                f"(now {now.isoformat()})")
        if now > self.valid_until:
            raise AdapterRefused(
                "AUTH_EXPIRED",
                f"authorization expired {self.valid_until.isoformat()} "
                f"(now {now.isoformat()})")
        if self.revoked:
            raise AdapterRefused(
                "AUTH_REVOKED",
                "authorization record is marked revoked — refusing")


class _Four29Ledger:
    """Persisted per-UTC-day 429 counts (reload-before-read: the stop
    condition survives process restarts)."""

    def __init__(self, state_root: DevStateRoot) -> None:
        self._path = state_root.resolve("stream/four29_ledger.json")
        self._days: dict[str, int] = {}
        self._reload()

    def _reload(self) -> None:
        self._days = {}
        if not self._path.exists():
            return
        try:
            doc = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AdapterRefused(
                "LEDGER_CORRUPT",
                f"429 ledger at {self._path} unreadable: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != _LEDGER_SCHEMA:
            raise AdapterRefused(
                "LEDGER_CORRUPT", "429 ledger has an unrecognized schema")
        for key, value in doc.get("days", {}).items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise AdapterRefused(
                    "LEDGER_CORRUPT", f"day {key!r} count malformed")
        self._days = {str(k): int(v) for k, v in doc.get("days", {}).items()}

    def bump(self, day: dt.date) -> int:
        self._reload()
        key = day.isoformat()
        self._days[key] = self._days.get(key, 0) + 1
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"schema": _LEDGER_SCHEMA,
                                   "days": self._days},
                                  sort_keys=True, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self._path)
        return self._days[key]

    def count(self, day: dt.date) -> int:
        """Reload-before-read: a restarted/reconnected adapter instance
        sees the count the WHOLE DAY accumulated — the daily stop is day
        state, never instance state."""
        self._reload()
        return self._days.get(day.isoformat(), 0)


class AlpacaDataStreamAdapter:
    """StreamTransport over the alpaca-py data stream (offline-verified)."""

    def __init__(self, authorization: AdapterAuthorization,
                 state_root: DevStateRoot | None, *,
                 sdk_stream_factory: Callable[[], Any],
                 symbols: tuple[str, ...] = ("SPY", "QQQ"),
                 feed: str = "iex",
                 _now: Callable[[], dt.datetime] | None = None) -> None:
        try:
            verify_sdk_lock()
        except SDKLockError as exc:
            raise AdapterRefused("SDK_LOCK_VIOLATION", str(exc)) from exc
        now = (_now or (lambda: dt.datetime.now(dt.timezone.utc)))()
        authorization.validate(now)
        if state_root is None:
            raise AdapterRefused(
                "STATE_ROOT_REQUIRED",
                "a DevStateRoot is required — the 429 ledger must persist")
        # the ADAPTER's own requested scope is validated too — it may
        # narrow the record's scope, never widen it
        if not symbols or \
                len(set(symbols)) > _MAX_STREAM_SUBSCRIPTIONS:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"adapter subscriptions {len(set(symbols))} violate "
                f"the signed ceiling of {_MAX_STREAM_SUBSCRIPTIONS}")
        if set(symbols) - STREAM_SYMBOL_UNIVERSE:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"adapter symbols {sorted(set(symbols) - STREAM_SYMBOL_UNIVERSE)} "
                "outside the signed AUTH-A-RT stream universe")
        if feed != _BATCH1_FEED:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"adapter feed {feed!r} violates the signed IEX-only scope")
        if set(symbols) - set(authorization.symbols):
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                "adapter symbols exceed the authorization record's scope")
        self._auth = authorization
        self._symbols = tuple(symbols)
        self._feed = feed
        self._sdk_factory = sdk_stream_factory
        self._sdk: Any = None
        self._now = _now or (lambda: dt.datetime.now(dt.timezone.utc))
        self._raw: deque[dict[str, Any]] = deque()
        self._out: deque[Any] = deque()
        self._subscribed: tuple[tuple[str, ...], str] | None = None
        self._closed = False
        self._stopped_429 = False
        self._ledger = _Four29Ledger(state_root)

    # -- transport protocol ----------------------------------------------------

    def subscribe(self, symbols: tuple[str, ...], feed: str) -> None:
        if self._closed:
            raise AdapterRefused("ADAPTER_CLOSED", "cannot subscribe after close")
        if set(symbols) - set(self._symbols) or feed != self._feed:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"subscribe request (symbols={sorted(set(symbols))}, "
                f"feed={feed!r}) exceeds the adapter's validated scope "
                f"(symbols={sorted(set(self._symbols))}, feed={self._feed!r})")
        if self._subscribed == (tuple(symbols), feed):
            return   # session layer re-subscribes after reconnects: idempotent
        if self._sdk is None:
            self._sdk = self._sdk_factory()
        for symbol in symbols:
            self._sdk.subscribe_bars(self._on_frame, symbol, feed)
        receipts = self._sdk.subscription_receipts()
        receipt_symbols = set(receipts.get("bars", []))
        if receipt_symbols != set(symbols):
            self._sdk.close()
            raise AdapterRefused(
                "SUBSCRIPTION_MISMATCH",
                f"vendor receipt {sorted(receipt_symbols)} != requested "
                f"{sorted(set(symbols))} — refusing a half-feed")
        self._subscribed = (tuple(symbols), feed)
        # the receipt cross-check PASSED — our subscribe is a verified
        # fact, so the adapter emits the subscribed state itself (the
        # real vendor ack frames are consumed inside the SDK and never
        # dispatched)
        from apps.market_gateway.stream_transport import StreamMessage

        self._out.append(StreamMessage(
            kind="status", payload={"state": "subscribed"},
            received_at=self._now()))

    def poll(self) -> Any | None:
        if not self._out:
            if self._sdk is None:
                # the SDK connects/authenticates on construction; the
                # session layer may poll before ever subscribing
                self._sdk = self._sdk_factory()
            self._drain_sdk()
        if self._out:
            # already-delivered messages (incl. the 3 counted 429s) flow
            # first — the daily stop refuses only once everything seen
            # has been surfaced
            return self._out.popleft()
        if not self._stopped_429 and self._sdk is not None:
            # the stop is DAY state: a restarted/reconnected instance
            # inherits the persisted count (directive §2 — 429 计数在启动、
            # 重连及运行期间持续有效)
            today = self._now().astimezone(dt.timezone.utc).date()
            if self._ledger.count(today) >= 3:
                self._stopped_429 = True
        if self._stopped_429:
            raise AdapterRefused(
                "FOUR29_DAILY_STOP",
                "3 vendor 429s counted today — auto-disconnect (stop condition)")
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._sdk is not None:
            self._sdk.close()

    def diagnostics(self) -> dict[str, Any]:
        """D2 observability (2026-12-09): frame depths at this adapter's
        boundaries — the heartbeat shows WHERE frames sit instead of a
        bare SUBSCRIBED while data silently starves."""
        sdk_depth: int | None = None
        if self._sdk is not None:
            pending = getattr(self._sdk, "pending_frames", None)
            if callable(pending):
                sdk_depth = int(pending())
        return {
            "sdk_queue_depth": sdk_depth,
            "adapter_raw_pending": len(self._raw),
            "adapter_out_pending": len(self._out),
        }

    # -- internals ---------------------------------------------------------------

    def _on_frame(self, frame: Mapping[str, Any]) -> None:
        """The SDK's bar/correction/error/state callback — raw vendor
        shapes are queued untouched and converted at poll() time."""
        self._raw.append(dict(frame))

    def _drain_sdk(self) -> None:
        if self._sdk is None:
            return
        while True:
            frame = self._sdk.next_frame()
            if frame is None:
                break
            self._raw.append(dict(frame))
        while self._raw:
            self._out.append(self._convert(self._raw.popleft()))

    def _convert(self, frame: Mapping[str, Any]) -> Any:
        from apps.market_gateway.stream_transport import StreamMessage

        kind = str(frame.get("kind", ""))
        received = self._now()
        if kind == "connection":
            return StreamMessage(kind="status",
                                 payload={"state": "authenticated"},
                                 received_at=received)
        if kind == "error":
            code = frame.get("code")
            message = StreamMessage(kind="error", payload=dict(frame),
                                    received_at=received, code=code)
            if code == 429:
                day = received.astimezone(dt.timezone.utc).date()
                if self._ledger.bump(day) >= 3:
                    self._stopped_429 = True
            return message
        if kind in ("bar", "correction"):
            # real SDK message-shape adaptation: vendor keys (S/t/o/h/l/c/v)
            # → the collector-normalized payload (symbol/timestamp/open/...)
            # — a correction keeps the SAME minute-open t, so the
            # collector's revision path owns late updates
            payload = {
                "symbol": str(frame["S"]),
                "timestamp": str(frame["t"]),
                "open": str(frame["o"]),
                "high": str(frame["h"]),
                "low": str(frame["l"]),
                "close": str(frame["c"]),
                "volume": str(frame["v"]),
            }
            return StreamMessage(kind=kind, payload=payload,
                                 received_at=received)
        return StreamMessage(kind="status", payload={"state": "subscribed"},
                             received_at=received)
