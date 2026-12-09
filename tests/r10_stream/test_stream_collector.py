"""A2 stream collector: bars → MinuteBarStore admission, monitor,
fail-closed checkpoint (cross-day recovery), honest receipt clock.

Bars carry ``ts_available_utc = received_at`` (the honest availability:
when WE could first use the bar) — the admission layer then decides
visibility, so premature/future-stamped bars are audited but never
enter a history view.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest

from apps.market_gateway.stream_collector import (
    CheckpointError,
    StreamCollector,
)
from apps.market_gateway.stream_transport import StreamMessage
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot

BASE = dt.datetime(2026, 12, 7, 14, 30, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _bar_msg(symbol: str, minute_open: dt.datetime, received_at: dt.datetime,
             *, close: str = "600.20", volume: str = "12500") -> StreamMessage:
    """A vendor-shaped minute bar message (minute-open timestamp)."""
    open_ = Decimal(close) - Decimal("0.20")
    return StreamMessage(
        kind="bar",
        payload={
            "symbol": symbol,
            "timestamp": minute_open.isoformat().replace("+00:00", "Z"),
            "open": str(open_), "high": str(open_ + Decimal("0.30")),
            "low": str(open_ - Decimal("0.30")), "close": close,
            "volume": volume,
        },
        received_at=received_at,
    )


def _collector(state_root: DevStateRoot) -> tuple[StreamCollector, MinuteBarStore]:
    store = MinuteBarStore()
    return StreamCollector(store, state_root, symbols=("SPY", "QQQ")), store


def test_complete_bars_ingest_and_become_visible(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    for minute in range(3):
        collector.handle(_bar_msg("SPY", BASE + dt.timedelta(minutes=minute),
                                  BASE + dt.timedelta(minutes=minute + 1)))
    asof = BASE + dt.timedelta(minutes=5)
    visible = store.history_view(asof)
    assert len(visible) == 3
    assert all(b.asset_id == "SPY" for b in visible)
    monitor = collector.monitor.snapshot()
    assert monitor["bars_ingested"] == 3
    assert monitor["refusals_premature"] == 0
    assert monitor["last_bar_close"]["SPY"] == BASE + dt.timedelta(minutes=3)


def test_duplicate_redelivery_counts_once(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1)))
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1)))
    monitor = collector.monitor.snapshot()
    assert monitor["bars_ingested"] == 1
    assert monitor["duplicates"] == 1
    assert len(store.load_all()) == 1


def test_duplicate_with_different_decimal_precision_is_duplicate(
        state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1),
                              volume="12500"))
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1),
                              volume="12500.0"))
    monitor = collector.monitor.snapshot()
    assert monitor["duplicates"] == 1, (
        "same economics at different vendor precision must fingerprint "
        "identically — precision churn must not look like a revision")
    assert monitor["revisions"] == 0
    assert len(store.load_all()) == 1


def test_late_revision_supersedes_once_admissible(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    slot = BASE + dt.timedelta(minutes=2)
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=1),
                              close="600.20"))
    revision = _bar_msg("SPY", slot, slot + dt.timedelta(minutes=4),
                        close="601.00")
    collector.handle(revision)
    monitor = collector.monitor.snapshot()
    assert monitor["revisions"] == 1
    asof = slot + dt.timedelta(minutes=5)
    visible = [b for b in store.history_view(asof) if b.asset_id == "SPY"]
    assert visible[-1].close == Decimal("601.00")


def test_premature_bar_audited_but_never_visible(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    # minute 14:30's bar delivered at 14:30:30 — before its own close
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(seconds=30)))
    monitor = collector.monitor.snapshot()
    assert monitor["refusals_premature"] == 1
    assert len(store.load_all()) == 1          # audit retains it
    assert store.history_view(BASE + dt.timedelta(minutes=2)) == ()
    assert monitor["bars_ingested"] == 0       # never counted as usable


def test_future_timestamped_bar_refused_but_counted(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    # vendor sends a bar whose event time is 10 minutes AHEAD of receipt
    # (clock skew): the frozen MarketBar contract cannot represent it
    # (ts_available_utc must not precede ts_event_utc) — the collector
    # refuses it before contract construction; the monitor is its audit.
    collector.handle(_bar_msg("SPY", BASE + dt.timedelta(minutes=10), BASE))
    monitor = collector.monitor.snapshot()
    assert monitor["refusals_premature"] == 1
    assert len(store.load_all()) == 0
    assert store.history_view(BASE + dt.timedelta(minutes=12)) == ()
    # a contract-valid premature frame, by contrast, IS audited in the
    # store (tested in test_premature_bar_audited_but_never_visible)


def test_latency_tracked_from_receipt_minus_close(state_root: DevStateRoot) -> None:
    collector, _ = _collector(state_root)
    # bar 14:30 (closes 14:31) received at 14:32:05 → latency 65s;
    # bar 14:31 (closes 14:32) received at 14:33:00 → latency 60s
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=2, seconds=5)))
    collector.handle(_bar_msg("SPY", BASE + dt.timedelta(minutes=1),
                              BASE + dt.timedelta(minutes=3)))
    monitor = collector.monitor.snapshot()
    assert monitor["max_close_latency_s"] == pytest.approx(65.0)
    assert monitor["avg_close_latency_s"] == pytest.approx(62.5)


def test_checkpoint_round_trip(state_root: DevStateRoot) -> None:
    store_a = MinuteBarStore()
    collector_a = StreamCollector(store_a, state_root, symbols=("SPY", "QQQ"))
    for minute in range(3):
        collector_a.handle(_bar_msg("SPY", BASE + dt.timedelta(minutes=minute),
                                    BASE + dt.timedelta(minutes=minute + 1)))
    collector_a.save_checkpoint()
    snapshot_a = collector_a.monitor.snapshot()

    store_b = MinuteBarStore()
    collector_b = StreamCollector(store_b, state_root, symbols=("SPY", "QQQ"))
    watermarks = collector_b.restore_checkpoint()
    assert collector_b.checkpoint_loaded is True
    assert watermarks == {"SPY": BASE + dt.timedelta(minutes=3)}
    assert snapshot_a["last_bar_close"]["SPY"] == watermarks["SPY"]


def test_corrupt_checkpoint_refuses(state_root: DevStateRoot) -> None:
    checkpoint = state_root.resolve("stream/checkpoint.json")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text('{"watermarks": {"SPY": "TRUNC', encoding="utf-8")
    store = MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY", "QQQ"))
    with pytest.raises(CheckpointError, match="CHECKPOINT_CORRUPT"):
        collector.restore_checkpoint()


def test_future_watermark_refused_fail_closed(state_root: DevStateRoot) -> None:
    """D3 (2026-12-09): the 12-08 acceptance walk wrote SIMULATED session
    watermarks into the real state root — a checkpoint claiming minutes
    that had not yet happened. Restore must refuse any watermark further
    ahead of wall-clock than the declared skew tolerance (a real closed
    minute always carries delivery delay; a future stamp is contamination,
    and restoring it would fake freshness and re-persist the lie)."""
    checkpoint = state_root.resolve("stream/checkpoint.json")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps({
        "schema": "r10_stream_checkpoint_v1",
        "updated_at": "2026-12-08T12:40:51+00:00",
        "watermarks": {"SPY": "2026-12-09T14:36:00+00:00"},
    }, sort_keys=True), encoding="utf-8")
    store = MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY", "QQQ"))
    with pytest.raises(CheckpointError, match="FUTURE_WATERMARK"):
        collector.restore_checkpoint(now=dt.datetime(2026, 12, 9, 14, 30,
                                                     tzinfo=dt.timezone.utc))


def test_future_watermark_within_skew_tolerance_accepted(
        state_root: DevStateRoot) -> None:
    """A watermark a couple of seconds ahead of wall-clock is ordinary
    clock skew between writer and reader — only ABNORMAL future stamps
    are refused."""
    checkpoint = state_root.resolve("stream/checkpoint.json")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps({
        "schema": "r10_stream_checkpoint_v1",
        "updated_at": "2026-12-09T14:31:00+00:00",
        "watermarks": {"SPY": "2026-12-09T14:31:30+00:00"},
    }, sort_keys=True), encoding="utf-8")
    store = MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY", "QQQ"))
    watermarks = collector.restore_checkpoint(
        now=dt.datetime(2026, 12, 9, 14, 31, 28, tzinfo=dt.timezone.utc))
    assert watermarks["SPY"] == dt.datetime(2026, 12, 9, 14, 31, 30,
                                            tzinfo=dt.timezone.utc)


def test_absent_checkpoint_is_clean_start(state_root: DevStateRoot) -> None:
    store = MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY", "QQQ"))
    watermarks = collector.restore_checkpoint()
    assert collector.checkpoint_loaded is False
    assert watermarks == {}


def test_unexpected_symbol_refused(state_root: DevStateRoot) -> None:
    store = MinuteBarStore()
    collector = StreamCollector(store, state_root, symbols=("SPY", "QQQ"))
    collector.handle(_bar_msg("AAPL", BASE, BASE + dt.timedelta(minutes=1)))
    monitor = collector.monitor.snapshot()
    assert monitor["symbols_refused"] == 1
    assert len(store.load_all()) == 0
