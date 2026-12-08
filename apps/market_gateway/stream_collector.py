"""A2 stream collector: vendor bar frames → MinuteBarStore admission,
monitoring counters, fail-closed checkpoint for cross-day recovery.

Availability honesty: every bar carries ``ts_available_utc = received_at``
— when WE could first use it — never the vendor's ideal schedule. The
admission layer (``bars_r10``) then decides visibility, so premature or
future-stamped frames are audited but never enter a history view, and
watermarks advance only on bars complete at receipt (the checkpoint
never records a minute we could not actually use).

Decimal canonicalization: vendor precision churn ("12500" vs
"12500.0") must fingerprint identically — economics, not spelling,
decide duplicate vs revision.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Mapping

from apps.market_gateway.stream_transport import StreamMessage
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import BarIngestStatus, MinuteBarStore, bar_close_utc
from trading_lab.data.dev_root import DevStateRoot

__all__ = ["CheckpointError", "StreamCollector", "StreamMonitor"]

_CHECKPOINT_SCHEMA = "r10_stream_checkpoint_v1"


class CheckpointError(RuntimeError):
    """The stream checkpoint is unusable — fail closed, never guess."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


def canonical_decimal(raw: str | Decimal) -> Decimal:
    """Vendor-precision-invariant Decimal: trailing zeros are spelling,
    not economics ("12500.0" == "12500"; integral values never fall into
    scientific notation)."""
    value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    value = value.normalize()
    if value == value.to_integral_value():
        value = value.quantize(Decimal(1))
    return value


class StreamMonitor:
    """Connection/latency/quality counters (frozen dict snapshots)."""

    def __init__(self, symbols: tuple[str, ...]) -> None:
        self.messages = 0
        self.bars_ingested = 0
        self.duplicates = 0
        self.revisions = 0
        self.refusals_premature = 0
        self.symbols_refused = 0
        self.last_bar_close: dict[str, dt.datetime] = {s: None for s in symbols}  # type: ignore[dict-item]
        self._latencies: list[float] = []

    def record(self, message: StreamMessage) -> None:
        self.messages += 1

    def record_premature(self) -> None:
        self.refusals_premature += 1

    def record_ingest(self, bar: MarketBar) -> None:
        self.bars_ingested += 1
        close = bar_close_utc(bar)
        self.last_bar_close[bar.asset_id] = close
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
        event_ts = dt.datetime.fromisoformat(
            str(message.payload["timestamp"]).replace("Z", "+00:00"))
        if event_ts > message.received_at:
            # future-stamped frame (vendor clock skew): the frozen
            # MarketBar contract cannot represent it (ts_available must
            # not precede ts_event) — refused BEFORE contract
            # construction, never backdated into representability
            self.monitor.record_premature()
            return
        bar = self._to_market_bar(message.payload, message.received_at)
        result = self._store.append(bar)
        if bar.ts_available_utc < bar_close_utc(bar):
            # audited (append kept it) but not usable: premature —
            # visibility is the admission layer's call
            self.monitor.record_premature()
            return
        if result.status is BarIngestStatus.DUPLICATE:
            self.monitor.duplicates += 1
        elif result.status is BarIngestStatus.REVISED:
            self.monitor.revisions += 1
        else:
            self.monitor.record_ingest(bar)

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
        path.write_text(json.dumps(doc, sort_keys=True, indent=2),
                        encoding="utf-8")

    def restore_checkpoint(self) -> dict[str, dt.datetime]:
        path = self._checkpoint_path()
        if not path.exists():
            self.checkpoint_loaded = False
            return {}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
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
        watermarks: dict[str, dt.datetime] = {}
        for symbol, raw in raw_marks.items():
            stamp = dt.datetime.fromisoformat(str(raw))
            if stamp.tzinfo is None:
                raise CheckpointError(
                    "CHECKPOINT_CORRUPT",
                    f"watermark for {symbol!r} is timezone-naive")
            watermarks[symbol] = stamp
        self.checkpoint_loaded = True
        return watermarks
