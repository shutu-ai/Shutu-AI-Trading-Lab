"""D-line market state view: honest statuses derived FROM the data
(never hand-set in the renderer) — connection state, per-source
authorization/coverage, assessment presence, sim/real provenance.
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

COCKPIT_DIR = Path(__file__).resolve().parents[2] / "cockpit"
sys.path.insert(0, str(COCKPIT_DIR))   # cockpit is a FLAT module dir, not a package

from blocks_market_intel import render_market_state_page   # noqa: E402

from apps.market_gateway.stream_collector import StreamMonitor
from trading_lab.intel.market_state_view import (
    MarketStateView,
    build_market_state_view,
)

BASE = dt.datetime(2026, 12, 8, 21, 0, tzinfo=dt.timezone.utc)


def _stream_snapshot(*, ingested=20, last_close=None):
    monitor = StreamMonitor(("SPY", "QQQ"))
    monitor.messages = 22
    monitor.bars_ingested = ingested
    if last_close is not None:
        monitor.last_bar_close["SPY"] = last_close
        monitor.last_bar_close["QQQ"] = last_close
    return monitor.snapshot()


def _view(stream, coverage, assessment="present", provenance=("SIM", "SIM")):
    return build_market_state_view(
        stream_snapshot=stream,
        coverage_by_source=coverage,
        coverage_days=["2026-12-08"],
        assessment_status=assessment,
        provenance_by_source={"fed_press": "REAL_LICENSED_SIM_CONTENT",
                              "gdelt_doc": "SIM_CONTENT",
                              "edgar": "REAL_LICENSED_SIM_CONTENT"},
        generated_at=BASE,
        last_bar_close=stream.get("last_bar_close") or {},
    )


def test_authorized_vs_unauthorized_sources() -> None:
    coverage = {
        "fed_press": {"status": "OK", "converted": 2, "requests_spent": 1},
        "gdelt_doc": {"status": "OK", "converted": 1, "requests_spent": 1},
        "edgar": {"status": "OK", "converted": 1, "requests_spent": 1},
        "bls_bd": {"status": "NOT_AUTHORIZED", "converted": 0,
                   "requests_spent": 0},
    }
    view = build_market_state_view(
        stream_snapshot=_stream_snapshot(), coverage_by_source=coverage,
        coverage_days=["2026-12-08"], assessment_status="present",
        provenance_by_source={}, generated_at=BASE, last_bar_close={})
    assert view.source_status["fed_press"] == "OK"
    assert view.source_status["bls_bd"] == "NOT_AUTHORIZED"


def test_stale_stream_detected_from_snapshot() -> None:
    stale_snapshot = _stream_snapshot(last_close=BASE - dt.timedelta(minutes=30))
    view = build_market_state_view(
        stream_snapshot=stale_snapshot, coverage_by_source={},
        coverage_days=[], assessment_status="MISSING",
        provenance_by_source={}, generated_at=BASE,
        last_bar_close=stale_snapshot.get("last_bar_close") or {},
        staleness_timeout_s=90.0)
    assert view.connection == "STALE"
    fresh = _stream_snapshot(last_close=BASE - dt.timedelta(seconds=10))
    view2 = build_market_state_view(
        stream_snapshot=fresh, coverage_by_source={}, coverage_days=[],
        assessment_status="MISSING", provenance_by_source={},
        generated_at=BASE,
        last_bar_close=fresh.get("last_bar_close") or {},
        staleness_timeout_s=90.0)
    assert view2.connection == "LIVE"


def test_missing_assessment_and_provenance_badges() -> None:
    view = build_market_state_view(
        stream_snapshot=_stream_snapshot(), coverage_by_source={},
        coverage_days=[], assessment_status="MISSING",
        provenance_by_source={"gdelt_doc": "SIM_CONTENT"},
        generated_at=BASE, last_bar_close={})
    assert view.assessment_status == "MISSING"
    assert view.provenance_by_source["gdelt_doc"] == "SIM_CONTENT"


def test_renderer_emits_unified_blocks() -> None:
    coverage = {
        "fed_press": {"status": "OK", "converted": 2, "requests_spent": 1},
        "bls_bd": {"status": "NOT_AUTHORIZED", "converted": 0,
                   "requests_spent": 0},
    }
    snapshot = _stream_snapshot(last_close=BASE - dt.timedelta(seconds=10))
    view = build_market_state_view(
        stream_snapshot=snapshot, coverage_by_source=coverage,
        coverage_days=["2026-12-08"], assessment_status="PRESENT",
        provenance_by_source={"fed_press": "SIM_CONTENT"},
        generated_at=BASE, last_bar_close=snapshot.get("last_bar_close") or {},
        market_read="SPY=BEARISH, QQQ=BULLISH — conflict carried",
        aftermath="PENDING (0 post-lock bars)", staleness_timeout_s=90.0)
    html = render_market_state_page(view, market_read=view.market_read,
                                    aftermath=view.aftermath)
    assert "SPY=BEARISH" in html
    assert "NOT_AUTHORIZED" in html
    assert "SIM_CONTENT" in html
    assert "OFFLINE" in html        # honest labeling, always
