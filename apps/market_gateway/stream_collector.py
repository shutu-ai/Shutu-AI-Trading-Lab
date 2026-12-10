"""A2 stream collector: vendor bar frames → MinuteBarStore admission,
monitoring counters, fail-closed checkpoint for cross-day recovery.

Availability honesty: every bar carries ``ts_available_utc = received_at``
— when WE could first use it — never the vendor's ideal schedule. The
admission layer (``bars_r10``) then decides visibility, so premature or
future-stamped frames are audited but never enter a history view, and
watermarks advance only on bars complete at receipt (the checkpoint
never records a minute we could not actually use) and never move
backwards (a delayed older bar cannot rewind recovery).

Duplicate vs revision is decided on ECONOMIC identity — asset, minute,
OHLCV — never on the availability fact: a reconnect re-delivering the
same bar minutes later is a DUPLICATE (the original delivery already
carries the honest availability), while changed economics is a REVISED
slot. Vendor precision churn ("12500" vs "12500.0", "-0.0" vs "0")
fingerprints identically. Malformed frames (naive timestamps, non-finite
decimals) refuse cleanly into a monitor counter — one bad frame never
crashes the pump, and nothing is silently dropped.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal
from typing import Any, Mapping

from apps.market_gateway.stream_transport import StreamMessage
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import BarIngestStatus, MinuteBarStore, bar_close_utc
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.security.canonical import canonical_digest

__all__ = ["CheckpointError", "StreamCollector", "StreamMonitor",
           "canonical_decimal", "economic_fingerprint"]

_CHECKPOINT_SCHEMA = "r10_stream_checkpoint_v1"
# D3 (2026-12-09): a restored watermark may sit a couple of seconds ahead
# of the reading clock (ordinary writer/reader skew); anything further in
# the future is contamination — a simulated session wrote minutes that
# had not happened. Declared threshold, fail-closed.
FUTURE_WATERMARK_TOLERANCE_S = 120.0


class CheckpointError(RuntimeError):
    """The stream checkpoint is unusable — fail closed, never guess."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


def canonical_decimal(raw: str | Decimal) -> Decimal:
    """Vendor-precision-invariant Decimal: trailing zeros and signed
    zero are spelling, not economics ("12500.0" == "12500", "-0.0" ==
    "0"; integral values never fall into scientific notation). Non-finite
    values are refused — an infinite price is not a price."""
    value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    if not value.is_finite():
        raise ValueError(
            f"NON_FINITE_DECIMAL: {raw!r} is not a finite quantity — refusing")
    value = value.normalize()
    if value == 0:
        return Decimal(0)
    if value == value.to_integral_value():
        try:
            value = value.quantize(Decimal(1))
        except ArithmeticError:
            pass   # enormous magnitude: keep the normalized form, still stable
    return value


def economic_fingerprint(bar: MarketBar) -> str:
    """Content identity of a bar's ECONOMICS (asset, minute, OHLCV) —
    deliberately excluding ``ts_available_utc``/source/quality, which are
    delivery facts, not economics."""
    return canonical_digest({
        "asset_id": bar.asset_id,
        "ts_event_utc": bar.ts_event_utc.isoformat(),
        "interval": bar.interval,
        "open": str(bar.open), "high": str(bar.high),
        "low": str(bar.low), "close": str(bar.close),
        "volume": str(bar.volume),
    })


class StreamMonitor:
    """Connection/latency/quality counters (frozen dict snapshots)."""

    def __init__(self, symbols: tuple[str, ...]) -> None:
        self.messages = 0
        self.bars_ingested = 0
        self.duplicates = 0
        self.revisions = 0
        self.refusals_premature = 0
        self.symbols_refused = 0
        self.malformed_refused = 0
        self.last_bar_close: dict[str, dt.datetime | None] = {
            s: None for s in symbols}
        self._latencies: list[float] = []

    def record(self, message: StreamMessage) -> None:
        self.messages += 1

    def record_premature(self) -> None:
        self.refusals_premature += 1

    def record_ingest(self, bar: MarketBar) -> None:
        self.bars_ingested += 1
        close = bar_close_utc(bar)
        prev = self.last_bar_close.get(bar.asset_id)
        # monotonic: a delayed older bar must never rewind the watermark
        self.last_bar_close[bar.asset_id] = close if prev is None else max(prev, close)
        self._latencies.append((bar.ts_available_utc - close).total_seconds())

    def snapshot(self) -> dict[str, Any]:
        max_latency = max(self._latencies) if self._latencies else None
        avg_latency = (sum(self._latencies) / len(self._latencies)
                       if self._latencies else None)
        return {
            "messages": self.messages,
            "bars_ingested": self.bars_ingested,
            "duplicates": self.duplicates,
            "revisions": self.revisions,
            "refusals_premature": self.refusals_premature,
            "symbols_refused": self.symbols_refused,
            "malformed_refused": self.malformed_refused,
            "last_bar_close": dict(self.last_bar_close),
            "max_close_latency_s": max_latency,
            "avg_close_latency_s": avg_latency,
        }


class StreamCollector:
    """Pump target for bar/correction messages; state persists only
    through the bound ``DevStateRoot`` (production roots are refused by
    the gate, fail-closed)."""

    def __init__(self, store: MinuteBarStore, state_root: DevStateRoot, *,
                 symbols: tuple[str, ...] = ("SPY", "QQQ"),
                 source: str = "alpaca_iex") -> None:
        self._store = store
        self._state_root = state_root
        self._symbols = tuple(symbols)
        self._source = source
        self.monitor = StreamMonitor(self._symbols)
        self.checkpoint_loaded = False
        self._economic_digests: dict[tuple[str, dt.datetime], str] = {}

    @property
    def store(self) -> MinuteBarStore:
        """The admission store this collector feeds (read-only access)."""
        return self._store

    # -- message handling -------------------------------------------------------

    def handle(self, message: StreamMessage) -> None:
        self.monitor.record(message)
        if message.kind not in ("bar", "correction"):
            return
        symbol = str(message.payload.get("symbol", ""))
        if symbol not in self._symbols:
            self.monitor.symbols_refused += 1
            return
        try:
            raw_ts = str(message.payload["timestamp"]).replace("Z", "+00:00")
            event_ts = dt.datetime.fromisoformat(raw_ts)
        except (KeyError, ValueError, TypeError):
            self.monitor.malformed_refused += 1
            return
        if event_ts.tzinfo is None:
            self.monitor.malformed_refused += 1
            return
        if event_ts > message.received_at:
            # future-stamped frame (vendor clock skew): the frozen
            # MarketBar contract cannot represent it (ts_available must
            # not precede ts_event) — refused BEFORE contract
            # construction, never backdated into representability
            self.monitor.record_premature()
            return
        try:
            bar = self._to_market_bar(message.payload, message.received_at)
        except (ValueError, ArithmeticError, KeyError, TypeError):
            # NON_FINITE decimals, contract-validation failures — one
            # malformed frame is counted and refused, never a crash
            self.monitor.malformed_refused += 1
            return
        self._admit(bar)

    def _admit(self, bar: MarketBar) -> None:
        if bar.ts_available_utc < bar_close_utc(bar):
            # premature: audited (append keeps it) but not usable —
            # visibility is the admission layer's call; no watermark
            self._store.append(bar)
            self.monitor.record_premature()
            return
        key = (bar.asset_id, bar.ts_event_utc)
        digest = economic_fingerprint(bar)
        prev_digest = self._economic_digests.get(key)
        if prev_digest is not None and prev_digest == digest:
            # identical economics re-delivered at a later receipt: the
            # original delivery already carries the honest availability —
            # never re-append, never masquerade as a revision
            self.monitor.duplicates += 1
            return
        result = self._store.append(bar)
        self._economic_digests[key] = digest
        if prev_digest is None and result.status is not BarIngestStatus.DUPLICATE:
            # first COMPLETE bar for this slot (even when a premature
            # frame was audited earlier in the slot) — this is an ingest
            self.monitor.record_ingest(bar)
        elif result.status is BarIngestStatus.DUPLICATE:
            self.monitor.duplicates += 1
        else:
            self.monitor.revisions += 1

    def _to_market_bar(self, payload: Mapping[str, Any],
                       received_at: dt.datetime) -> MarketBar:
        timestamp = str(payload["timestamp"]).replace("Z", "+00:00")
        return MarketBar(
            asset_id=str(payload["symbol"]),
            ts_event_utc=dt.datetime.fromisoformat(timestamp),
            ts_available_utc=received_at,
            interval="1m",
            open=canonical_decimal(str(payload["open"])),
            high=canonical_decimal(str(payload["high"])),
            low=canonical_decimal(str(payload["low"])),
            close=canonical_decimal(str(payload["close"])),
            volume=canonical_decimal(str(payload["volume"])),
            source=self._source,
            adjustment=AdjustmentKind.RAW,
            quality="OK",
        )

    # -- cross-day checkpoint ----------------------------------------------------

    def _checkpoint_path(self):
        return self._state_root.resolve("stream/checkpoint.json")

    def save_checkpoint(self) -> None:
        path = self._checkpoint_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = self.monitor.snapshot()
        watermarks = {
            symbol: stamp.isoformat()
            for symbol, stamp in snapshot["last_bar_close"].items()
            if stamp is not None
        }
        doc = {
            "schema": _CHECKPOINT_SCHEMA,
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "watermarks": watermarks,
        }
        # atomic replace: a torn checkpoint must never exist on disk
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, sort_keys=True, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)

    def restore_checkpoint(
            self, *,
            now: dt.datetime | None = None) -> dict[str, dt.datetime]:
        """Restore cross-day watermarks. ``now`` is injectable for tests;
        default is wall-clock. A watermark further ahead of ``now`` than
        the declared skew tolerance raises ``FUTURE_WATERMARK`` — fail
        closed (D3, 2026-12-09): restoring simulated-session minutes
        would fake freshness and re-persist the contamination."""
        path = self._checkpoint_path()
        if not path.exists():
            self.checkpoint_loaded = False
            return {}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError,
                ValueError, TypeError) as exc:
            raise CheckpointError(
                "CHECKPOINT_CORRUPT",
                f"checkpoint at {path} is not valid JSON: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != _CHECKPOINT_SCHEMA:
            raise CheckpointError(
                "CHECKPOINT_CORRUPT",
                f"checkpoint at {path} has an unrecognized schema — refusing "
                "to resume from a guessed watermark")
        raw_marks = doc.get("watermarks")
        if not isinstance(raw_marks, dict):
            raise CheckpointError(
                "CHECKPOINT_CORRUPT", "watermarks block missing or malformed")
        restore_now = (now or dt.datetime.now(dt.timezone.utc))
        if restore_now.tzinfo is None:
            raise CheckpointError(
                "NAIVE_RESTORE_CLOCK",
                "restore_checkpoint requires a timezone-aware now")
        restore_now = restore_now.astimezone(dt.timezone.utc)
        watermarks: dict[str, dt.datetime] = {}
        for symbol, raw in raw_marks.items():
            if symbol not in self._symbols or not isinstance(raw, str):
                raise CheckpointError(
                    "CHECKPOINT_CORRUPT",
                    f"watermark for {symbol!r} is not a known symbol's string "
                    "timestamp")
            try:
                stamp = dt.datetime.fromisoformat(raw)
            except (ValueError, TypeError) as exc:
                raise CheckpointError(
                    "CHECKPOINT_CORRUPT",
                    f"watermark for {symbol!r} is not a valid timestamp") from exc
            if stamp.tzinfo is None:
                raise CheckpointError(
                    "CHECKPOINT_CORRUPT",
                    f"watermark for {symbol!r} is timezone-naive")
            if stamp > restore_now + dt.timedelta(
                    seconds=FUTURE_WATERMARK_TOLERANCE_S):
                raise CheckpointError(
                    "FUTURE_WATERMARK",
                    f"watermark for {symbol!r} claims {stamp.isoformat()} — "
                    f"more than {FUTURE_WATERMARK_TOLERANCE_S:.0f}s ahead of "
                    f"now ({restore_now.isoformat()}): simulated-session "
                    "contamination or a corrupt clock; the checkpoint is "
                    "refused fail-closed, never trusted")
            watermarks[symbol] = stamp
        # a restored collector must carry its watermarks: the next
        # save_checkpoint() otherwise wipes them before any bar arrives
        for symbol, stamp in watermarks.items():
            self.monitor.last_bar_close[symbol] = stamp
        self.checkpoint_loaded = True
        return watermarks
