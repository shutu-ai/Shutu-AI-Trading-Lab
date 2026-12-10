"""Real alpaca-py SDK factory + async→sync bridge (offline-verified).

Directive §2: the real SDK run loop, async callbacks and subscription
receipts — verified against the INSTALLED alpaca-py 0.45.0 surface, not
only custom mocks.

- **Surface translation**: the round-2 ``AlpacaDataStreamAdapter`` consumes
  a sync fake-SDK surface (per-symbol ``subscribe_bars(handler, symbol,
  feed)``, ``subscription_receipts()``, ``next_frame()``, ``close()``).
  The real SDK is asyncio-based: coroutine handlers (``_ensure_coroutine``),
  variadic subscribe with the feed chosen at construction, a BLOCKING
  ``run()``, a thread-safe ``stop()`` and a coroutine ``close()``. This
  module wraps the real SDK in :class:`RealSdkBridge` implementing the
  adapter's surface — the adapter itself is unchanged.
- **Receipts are server acks, never the request**: alpaca-py 0.45.0 has no
  receipt API — ``DataStream._consume`` routes every frame (including the
  control frames ``T=subscription`` and ``T=error``, which are NOT in
  ``_CHANNEL_TYPES``) through ``_dispatch``, which logs control frames and
  drops them. A minimal ``_dispatch`` override
  (:class:`_AckCapturingStockDataStream`) captures them into a sink before
  they are dropped. ``subscription_receipts()`` reports ONLY what the
  server acked (feed suffix stripped); before an ack arrives it reports
  nothing — the adapter's cross-check then fails closed
  (``SUBSCRIPTION_MISMATCH``), never a silently running half-feed.
- **Late minute-bar updates**: the vendor's updatedBars channel (``T=u``)
  is tagged ``kind="correction"`` — the same minute-open ``t`` flows into
  the collector's revision path, never a phantom slot.
- **Vendor errors**: ``T=error`` frames (incl. rate limits) flow through as
  ``kind="error"`` frames with the vendor code — the adapter's persisted
  429 day-stop sees real vendor codes across startup/reconnect/running.
- **Run-thread liveness**: the SDK's blocking ``run()`` executes on a
  daemon thread owned by the bridge; a dead thread yields a single
  ``RUN_THREAD_DEAD`` error frame so the session layer recovers — never a
  silent ``None``-forever stale feed.
- **Thread model**: callbacks run on the SDK's asyncio thread;
  ``queue.Queue`` hands frames to the sync ``next_frame()`` caller.
  ``close()`` = thread-safe ``stop()`` + thread join + ``asyncio.run`` of
  the SDK's ``close()`` coroutine, idempotent.

The real ``StockDataStream`` construction is OFFLINE-safe (connect happens
at ``run()``); construction + signature introspection are exercised in
tests. A real connection happens solely when the operator runs the
acceptance harness with credentials present. No key value is ever logged.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import queue
import threading
import time
from collections import deque
from typing import Any, Callable

from alpaca.data.enums import DataFeed
from alpaca.data.live.stock import StockDataStream

from apps.market_gateway.alpaca_stream_adapter import AdapterRefused
from apps.market_gateway.stream_sdk_lock import SDKLockError, verify_sdk_lock

__all__ = ["RealSdkBridge", "real_sdk_stream_factory"]

_ACK_POLL_S = 0.05
_CONTROL_TYPES = ("subscription", "error")


class _AckCapturingStockDataStream(StockDataStream):
    """StockDataStream with one minimal override: vendor control frames
    (``T=subscription`` acks, ``T=error``) are recorded into ``ack_sink``
    — and errors are FORWARDED to ``frames_queue`` as kind=error frames
    (the adapter's 429 day-stop sees real vendor codes) — before the
    parent logs-and-drops them. Market data dispatches to the registered
    handlers exactly as stock."""

    def __init__(self, api_key: str, secret_key: str, *, raw_data: bool,
                 feed: Any, ack_sink: deque,
                 frames_queue: "queue.Queue[Any] | None" = None,
                 **kwargs: Any) -> None:
        if isinstance(feed, str):
            feed = DataFeed(feed.lower())
        super().__init__(api_key, secret_key, raw_data=raw_data, feed=feed,
                         **kwargs)
        self._ack_sink = ack_sink
        self._frames_queue = frames_queue

    async def _dispatch(self, msg: dict) -> None:
        msg_type = str(msg.get("T", ""))
        if msg_type in _CONTROL_TYPES:
            self._ack_sink.append(dict(msg))
            if msg_type == "error" and self._frames_queue is not None:
                frame = dict(msg)
                frame["kind"] = "error"
                self._frames_queue.put(frame)
            return
        await super()._dispatch(msg)


class RealSdkBridge:
    """The adapter's fake-SDK surface over a real-surface client."""

    def __init__(self, client: Any, *, feed: str = "iex",
                 receipt_timeout_s: float = 15.0,
                 acks: deque | None = None,
                 frames_queue: "queue.Queue[Any] | None" = None) -> None:
        self._client = client
        self._feed = feed
        self._receipt_timeout_s = receipt_timeout_s
        self._acks: deque = acks if acks is not None else deque()
        self._frames: queue.Queue = frames_queue if frames_queue is not None \
            else queue.Queue()
        self._closed = False
        self._dead_reported = False
        self._run_error: Exception | None = None
        # the run thread starts at CONSTRUCTION and the lifecycle frame is
        # queued immediately: the real SDK consumes its own
        # connected/authenticated control frames inside _connect()/_auth()
        # (they never reach _dispatch), so without this synthesized frame
        # the session machine would wait for "authenticated" forever and
        # never subscribe. The SDK itself owns the actual TCP/auth — this
        # frame says "the run loop is up; vendor frames may flow".
        self._thread: threading.Thread = threading.Thread(
            target=self._run_client, name="r10-alpaca-sdk-run", daemon=True)
        self._thread.start()
        self._frames.put({"kind": "connection"})

    # -- control-frame capture (called by the ack-capturing subclass) ------

    def record_control_frame(self, msg: dict) -> None:
        self._acks.append(dict(msg))
        if str(msg.get("T", "")) == "error":
            frame = dict(msg)
            frame["kind"] = "error"
            self._frames.put(frame)

    # -- adapter surface ------------------------------------------------------

    def subscribe_bars(self, handler: Any, symbol: str, feed: str) -> None:
        if self._closed:
            raise AdapterRefused("ADAPTER_CLOSED",
                                 "cannot subscribe after close")
        if feed != self._feed:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"subscribe feed {feed!r} violates the factory feed "
                f"{self._feed!r} (Batch-1 IEX-only)")
        self._client.subscribe_bars(self._on_bar, symbol)
        self._client.subscribe_updated_bars(self._on_updated_bar, symbol)

    def subscription_receipts(self) -> dict[str, list[str]]:
        """Symbols the SERVER acked on the bars channel (feed suffix
        stripped), bounded-waiting for the ack. No ack within the window →
        empty receipt → the adapter fails closed."""
        deadline = time.monotonic() + self._receipt_timeout_s
        while time.monotonic() < deadline:
            receipts = self._ack_receipts()
            if receipts is not None:
                return receipts
            time.sleep(_ACK_POLL_S)
        return {}

    def next_frame(self) -> dict[str, Any] | None:
        try:
            return self._frames.get_nowait()
        except queue.Empty:
            pass
        if (not self._dead_reported and self._thread is not None
                and not self._thread.is_alive()):
            self._dead_reported = True
            detail = "sdk run thread exited"
            if self._run_error is not None:
                detail += f": {type(self._run_error).__name__}"
            return {"kind": "error", "code": "RUN_THREAD_DEAD",
                    "message": detail}
        return None

    def pending_frames(self) -> int:
        """D2 observability (2026-12-09): queue depth of vendor frames
        received from the SDK thread but not yet taken by the adapter —
        a backlog growing while the pump starves (or an always-empty
        queue while subscribed) is the boundary evidence that separates
        a transport problem from a drain problem."""
        return self._frames.qsize()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._client.stop()   # sync + thread-safe (safe even pre-run)
        if self._thread is not None:
            self._thread.join(timeout=5)
        asyncio.run(self._client.close())

    # -- internals ---------------------------------------------------------------

    @staticmethod
    def _normalize(frame: dict) -> dict:
        """The real SDK (raw_data=True over the msgpack transport)
        delivers ``t`` in vendor-decoded shapes — normalize it to an AWARE
        UTC ISO-8601 string so the adapter/collector path (which expects
        RFC-3339 strings and refuses naive timestamps fail-closed) parses
        it. Found LIVE 2026-12-09 (D2 silent starvation root cause): the
        msgpack ext decodes to a ``msgpack.Timestamp`` OBJECT whose
        ``str()`` is "Timestamp(seconds=...)" — every real bar was
        silently refused as malformed for hours (SUBSCRIBED, zero bars,
        zero errors; the 12-08 acceptance logged latency -1.0 for all 30
        real bars from the same defect). Shapes handled:
        - ``msgpack.Timestamp`` (has ``to_datetime()``, UTC values naive)
        - naive ``datetime`` (msgpack timestamps are UTC by protocol)
        - aware ``datetime`` / pandas Timestamp (isoformat keeps offset)
        - ``str`` → untouched."""
        t = frame.get("t")
        if t is None or isinstance(t, str):
            return frame
        stamp = t.to_datetime() if hasattr(t, "to_datetime") else t
        if isinstance(stamp, dt.datetime):
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.timezone.utc)
            frame["t"] = stamp.isoformat()
        else:
            frame["t"] = str(t)
        return frame

    async def _on_bar(self, frame: dict) -> None:
        tagged = self._normalize(dict(frame))
        tagged.setdefault("kind", "bar")
        self._frames.put(tagged)

    async def _on_updated_bar(self, frame: dict) -> None:
        tagged = self._normalize(dict(frame))
        tagged["kind"] = "correction"   # channel provenance: late update
        self._frames.put(tagged)

    def _run_client(self) -> None:
        try:
            self._client.run()
        except Exception as exc:   # surfaced via the liveness check
            self._run_error = exc

    def _ack_receipts(self) -> dict[str, list[str]] | None:
        # snapshot iteration: the SDK thread appends concurrently — the
        # hot receipts path must never raise "deque mutated during
        # iteration" (fix: race safety)
        for msg in reversed(list(self._acks)):
            if msg.get("T") == "subscription" and msg.get("bars"):
                bars = msg.get("bars") or []
                symbols = sorted({str(s).split("/")[0] for s in bars})
                return {"bars": symbols}
        return None


def real_sdk_stream_factory(
    *, api_key_env: str = "APCA_API_KEY_ID",
    secret_key_env: str = "APCA_API_SECRET_KEY",
    feed: str = "iex", receipt_timeout_s: float = 15.0,
    sdk_constructor: Callable[[], Any] | None = None,
) -> Callable[[], RealSdkBridge]:
    """Build the adapter's ``sdk_stream_factory`` against the real SDK.

    Credentials come from the environment (value-blind: names may appear
    in errors, values never do). ``sdk_constructor`` injection exists for
    offline tests; the default builds a real
    :class:`_AckCapturingStockDataStream` with ``raw_data=True``.
    """
    try:
        verify_sdk_lock()
    except SDKLockError as exc:
        raise AdapterRefused("SDK_LOCK_VIOLATION", str(exc)) from exc
    api_key = os.environ.get(api_key_env)
    secret_key = os.environ.get(secret_key_env)
    if not api_key or not secret_key:
        raise AdapterRefused(
            "CREDENTIALS_MISSING",
            f"stream credentials absent: set {api_key_env!r} and "
            f"{secret_key_env!r} in the environment (value-blind: values "
            "are read at construction, never logged)")

    def build() -> RealSdkBridge:
        if sdk_constructor is not None:
            return RealSdkBridge(sdk_constructor(), feed=feed,
                                 receipt_timeout_s=receipt_timeout_s)
        sink: deque = deque()
        try:
            feed_enum = DataFeed(feed.lower())
        except ValueError as exc:
            raise AdapterRefused(
                "SCOPE_VIOLATION",
                f"feed {feed!r} is not a supported DataFeed — Batch-1 is "
                "IEX-only") from exc
        bridge_frames: "queue.Queue[Any]" = queue.Queue()
        client = _AckCapturingStockDataStream(
            api_key, secret_key, raw_data=True, feed=feed_enum, ack_sink=sink,
            frames_queue=bridge_frames)
        return RealSdkBridge(client, feed=feed,
                             receipt_timeout_s=receipt_timeout_s, acks=sink,
                             frames_queue=bridge_frames)

    return build
