"""B-line Fed press executor: RSS/press-feed parsing (offline-verified
against the recorded fixture) and the source polling schedule.

The real wire URL is code-present but is exercised only after
AUTH-INFO-SOURCES Fed Batch 1 is granted; offline runs parse the
recorded fixture only. Information collection is trade-session
INDEPENDENT — weekends and holidays poll like any other day.
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from typing import Any, Mapping

from trading_lab.data.calendar import MarketCalendar

__all__ = ["FedPressFetcher", "should_poll"]

FED_PRESS_FEED_URL = "https://www.federalreserve.gov/feeds/press_all.xml"

_POLL_CADENCE: dict[str, float] = {
    # minimum minutes between scheduled polls (informational; the
    # executor's rate gate remains the enforcing layer)
    "fed_press": 15.0,
    "gdelt_doc": 5.0,
    "edgar": 2.0,
    # 2026-12-09 ruling §3: the structured-facts source polls once a
    # day (fundamentals change on filing events, not on ticks) —
    # without this row the runtime SKIPPed it forever and the
    # fundamentals layer starved (found by the persistence test)
    "edgar_xbrl": 1440.0,
    # 2026-12-09 batch §6: BLS macro series release monthly/6-weekly
    # (employment situation, CPI) — a 12 h poll is far inside any
    # release cadence; more frequent polling is meaningless wire spend
    "bls_bd": 720.0,
    # BEA NIPA releases monthly/quarterly — one poll a day
    "bea_api": 1440.0,
}


class FedPressFetcher:
    """RSS 2.0 press-feed parser → converter-shaped item dicts."""

    def parse(self, xml_text: str) -> list[dict[str, str]]:
        root = ET.fromstring(xml_text)
        items: list[dict[str, str]] = []
        for item in root.iter("item"):
            entry = {}
            for field in ("title", "link", "pubDate", "description"):
                node = item.find(field)
                if node is not None and node.text:
                    entry[field] = node.text.strip()
            if entry.get("pubDate") and entry.get("link"):
                items.append(entry)
        return items


def should_poll(source_id: str, now: dt.datetime, calendar: MarketCalendar) -> bool:
    """Information sources poll on their own cadence — trade sessions do
    not gate them (pre-market/intraday/after-hours/weekend all valid).
    Sources outside the cadence table never poll (fail-closed)."""
    if now.tzinfo is None:
        raise ValueError("should_poll requires a timezone-aware now")
    return source_id in _POLL_CADENCE
