"""D2 stream diagnostics assembly (2026-12-09): one frozen snapshot of
the stream's insides for the heartbeat.

The 12-09 defect made SUBSCRIBED-but-zero-bars invisible in-process —
the counters existed in memory but never reached disk. This module joins
the three observability surfaces the runtime already owns:

- ``ReconnectingStream.stats`` — transport-level messages/errors/
  reconnects/last frame/stop reason/last failure;
- the collector monitor — admitted bars, parse refusals, duplicates,
  revisions, per-symbol watermark freshness;
- the transport's boundary depths (bridge queue / adapter raw / out) via
  the optional ``diagnostics()`` passthrough — a transport without the
  surface degrades to ``None``/empty, never breaks the heartbeat;
- the runtime's own persistence counters (bars appended to
  ``stream/bars/<date>.jsonl``).

Everything is derived — the heartbeat cannot claim a freshness the
counters do not carry.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

__all__ = ["collect_stream_diagnostics"]


def _iso(stamp: dt.datetime | None) -> str | None:
    return stamp.isoformat() if stamp is not None else None


def collect_stream_diagnostics(
    *,
    stream: Any,
    collector: Any,
    now: dt.datetime,
    market_frames_received: int,
    bars_persisted_cumulative: int,
    last_bar_persist_at: dt.datetime | None,
    health: Any,
) -> dict[str, Any]:
    """Build the heartbeat's ``stream_diagnostics`` block. ``stream`` is
    the ``ReconnectingStream``; ``collector`` the ``StreamCollector``;
    ``health`` a ``StreamHealthVerdict`` from
    ``apps.market_gateway.stream_health``."""
    stats = stream.stats
    monitor = collector.monitor.snapshot() if collector is not None else {}
    transport = getattr(stream, "transport", None)
    depths: dict[str, Any] = {}
    if transport is not None:
        transport_diagnostics = getattr(transport, "diagnostics", None)
        if callable(transport_diagnostics):
            try:
                depths = dict(transport_diagnostics() or {})
            except Exception:
                depths = {}
    last_frame = stats.last_message_at
    freshness_s: float | None = None
    if last_frame is not None:
        freshness_s = (now - last_frame).total_seconds()
    return {
        "transport_state": str(stream.state.value),
        "health": {"label": health.label, "detail": health.detail},
        # market frames actually delivered to the pump (control frames
        # excluded — counted separately as control_messages)
        "frames_received": int(market_frames_received),
        "control_messages": stats.messages,
        "transport_errors": stats.errors,
        "reconnects": stats.reconnects,
        "stop_reason": stats.stop_reason,
        "last_transport_failure": stats.last_transport_failure,
        "last_frame_at": _iso(last_frame),
        "freshness_s": freshness_s,
        "bars_ingested": monitor.get("bars_ingested", 0),
        "bars_persisted_cumulative": bars_persisted_cumulative,
        "last_bar_persist_at": _iso(last_bar_persist_at),
        "parse": {
            "malformed_refused": monitor.get("malformed_refused", 0),
            "premature_refused": monitor.get("refusals_premature", 0),
            "symbols_refused": monitor.get("symbols_refused", 0),
            "duplicates": monitor.get("duplicates", 0),
            "revisions": monitor.get("revisions", 0),
        },
        "queues": {
            "sdk_queue_depth": depths.get("sdk_queue_depth"),
            "adapter_raw_pending": depths.get("adapter_raw_pending"),
            "adapter_out_pending": depths.get("adapter_out_pending"),
        },
        "last_bar_close_by_symbol": {
            symbol: _iso(stamp) if stamp is not None else None
            for symbol, stamp in (monitor.get("last_bar_close") or {}).items()
        },
        "close_latency_s": {
            "max": monitor.get("max_close_latency_s"),
            "avg": monitor.get("avg_close_latency_s"),
        },
    }
