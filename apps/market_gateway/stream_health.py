"""Session-aware stream data-health classification (D2, 2026-12-09).

The 12-09 defect: the resident stream sat in ``SUBSCRIBED`` while
delivering zero bars — open+7min and beyond — and nothing in-process
could say so. Connection or subscription state alone is NEVER a health
claim; this module classifies DATA health against the trading session:

- outside a session window → ``EXPECTED_QUIET`` (a quiet subscription is
  normal; never an outage);
- in-session beyond the open grace with zero admitted bars →
  ``NO_BARS_SINCE_OPEN``, and the detail separates ``NO_FRAMES`` (nothing
  delivered — transport/vendor problem) from ``FRAMES_NO_BARS`` (frames
  delivered but none survived admission — parse/acceptance problem,
  the exact 12-09 root-cause fingerprint);
- in-session, frames gone mute longer than the staleness window →
  ``STALE_NO_FRAMES``;
- otherwise ``HEALTHY``.

Declared thresholds (declared before execution): the open grace and the
staleness window are constructor parameters — the runtime passes the
same 90 s staleness the view already uses, and a 5-minute open grace
(the first closed minute cannot exist before open+~60 s; five minutes
absorbs IEX delivery delay without crying wolf).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

__all__ = ["StreamHealthVerdict", "classify_stream_health"]

_SESSION_PHASES = frozenset({"SESSION_START", "IN_SESSION"})
_STREAM_ACTIVE_STATES = frozenset({"AUTHENTICATED", "SUBSCRIBED"})


@dataclass(frozen=True)
class StreamHealthVerdict:
    label: str        # HEALTHY | NO_BARS_SINCE_OPEN | STALE_NO_FRAMES |
                      # EXPECTED_QUIET | NOT_SUBSCRIBED
    detail: str = ""


def classify_stream_health(
    *,
    transport_state: str,
    session_phase: str,
    session_open_utc: dt.datetime | None,
    now: dt.datetime,
    last_frame_at: dt.datetime | None,
    frames_received: int,
    bars_ingested: int,
    staleness_timeout_s: float = 90.0,
    open_grace_s: float = 300.0,
) -> StreamHealthVerdict:
    """One data-health verdict for the current instant. Pure function —
    the runtime calls it every tick with live counters. Session context
    is judged FIRST: a stream still connecting before the open (or
    quiet because the market is closed) is EXPECTED_QUIET, not an
    outage; mid-session a non-active transport is NOT_SUBSCRIBED."""
    if session_phase not in _SESSION_PHASES:
        return StreamHealthVerdict("EXPECTED_QUIET",
                                   f"session_phase={session_phase}")
    if transport_state not in _STREAM_ACTIVE_STATES:
        return StreamHealthVerdict("NOT_SUBSCRIBED",
                                   f"transport_state={transport_state}")
    now = now.astimezone(dt.timezone.utc)
    within_open_grace = (
        session_open_utc is not None
        and (now - session_open_utc.astimezone(dt.timezone.utc))
        .total_seconds() <= open_grace_s)
    if bars_ingested == 0 and not within_open_grace:
        if frames_received == 0:
            return StreamHealthVerdict(
                "NO_BARS_SINCE_OPEN",
                "NO_FRAMES: subscribed in-session but the vendor has "
                "delivered no market frame — transport or subscription "
                "problem")
        return StreamHealthVerdict(
            "NO_BARS_SINCE_OPEN",
            f"FRAMES_NO_BARS: {frames_received} market frame(s) delivered "
            "but none survived admission — parse or acceptance-layer "
            "problem (the 2026-12-09 D2 fingerprint)")
    if last_frame_at is not None:
        silence_s = (now - last_frame_at.astimezone(dt.timezone.utc)) \
            .total_seconds()
        if silence_s > staleness_timeout_s:
            return StreamHealthVerdict(
                "STALE_NO_FRAMES",
                f"no frame for {silence_s:.0f}s (> {staleness_timeout_s:.0f}s "
                "staleness window) while in-session")
    return StreamHealthVerdict("HEALTHY")
