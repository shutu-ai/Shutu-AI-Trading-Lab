"""D-line unified market state view: one frozen snapshot joining the
A-line stream state, B-line per-source coverage/authorization, and the
C-line assessment status. Every status is DERIVED from the inputs —
the renderer never hand-sets connection, authorization or provenance
states, so the page cannot lie about data it does not have.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = ["MarketStateView", "build_market_state_view"]


@dataclass(frozen=True)
class MarketStateView:
    generated_at: dt.datetime
    connection: str                      # LIVE | STALE | DISCONNECTED
    source_status: Mapping[str, str]     # OK | NO_DATA | NOT_AUTHORIZED
    provenance_by_source: Mapping[str, str]
    coverage_days: tuple[str, ...]
    assessment_status: str               # PRESENT | MISSING
    last_bar_close: Mapping[str, Any]
    staleness_timeout_s: float
    market_read: str
    aftermath: str


def build_market_state_view(*, stream_snapshot: Mapping[str, Any],
                            coverage_by_source: Mapping[str, Mapping[str, Any]],
                            coverage_days: tuple[str, ...] | list[str],
                            assessment_status: str,
                            provenance_by_source: Mapping[str, str],
                            generated_at: dt.datetime,
                            last_bar_close: Mapping[str, Any],
                            staleness_timeout_s: float = 90.0,
                            market_read: str = "",
                            aftermath: str = "") -> MarketStateView:
    # connection state derives from the stream snapshot's freshness:
    # a monitor with zero bars has never been LIVE; a watermark older
    # than the staleness window is STALE; otherwise LIVE
    closes = [v for v in last_bar_close.values() if v is not None]
    if not closes:
        connection = "DISCONNECTED"
    elif min((generated_at - v).total_seconds() for v in closes) \
            > staleness_timeout_s:
        connection = "STALE"
    else:
        connection = "LIVE"
    source_status = {}
    for source_id, entry in coverage_by_source.items():
        source_status[source_id] = str(entry.get("status", "NO_DATA")) \
            if isinstance(entry, dict) else "NO_DATA"
    return MarketStateView(
        generated_at=generated_at,
        connection=connection,
        source_status=source_status,
        provenance_by_source=dict(provenance_by_source),
        coverage_days=tuple(coverage_days),
        assessment_status=assessment_status,
        last_bar_close=dict(last_bar_close),
        staleness_timeout_s=staleness_timeout_s,
        market_read=market_read,
        aftermath=aftermath,
    )
