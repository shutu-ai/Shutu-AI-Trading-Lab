"""Review-fix regression tests (2026-12-08 review findings #2 #3 #8).

Each test reproduces a reviewer-found defect before the fix (RED) and
pins the corrected behavior (GREEN):
- later-receipt duplicate re-delivery must classify DUPLICATE (not REVISED);
- premature frame followed by the complete bar must ingest + watermark;
- restore_checkpoint must seed monitor watermarks (re-save preserves);
- corrupt checkpoint variants must raise CHECKPOINT_CORRUPT (no raw leaks);
- canonical_decimal must collapse -0.0, refuse non-finite; naive vendor
  timestamps refuse cleanly; watermark never moves backwards.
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
    canonical_decimal,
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
             *, close: str = "600.20", volume: str = "12500",
             timestamp: str | None = None) -> StreamMessage:
    open_ = Decimal(close) - Decimal("0.20")
    ts = timestamp if timestamp is not None else \
        minute_open.isoformat().replace("+00:00", "Z")
    return StreamMessage(
        kind="bar",
        payload={"symbol": symbol, "timestamp": ts,
                 "open": str(open_), "high": str(open_ + Decimal("0.30")),
                 "low": str(open_ - Decimal("0.30")), "close": close,
                 "volume": volume},
        received_at=received_at,
    )


def _collector(state_root: DevStateRoot) -> tuple[StreamCollector, MinuteBarStore]:
    store = MinuteBarStore()
    return StreamCollector(store, state_root, symbols=("SPY", "QQQ")), store


# ---- finding 2a: later-receipt identical re-delivery is a DUPLICATE ----

def test_later_receipt_identical_redelivery_is_duplicate(
        state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    slot = BASE
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=1, seconds=2)))
    # reconnect re-delivers the SAME economics minutes later with an
    # honest (different) local receipt time
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=6)))
    monitor = collector.monitor.snapshot()
    assert monitor["duplicates"] == 1
    assert monitor["revisions"] == 0, (
        "identical economics at a later receipt must not masquerade as a "
        "revision — the availability fact belongs to the original delivery")
    assert len(store.load_all()) == 1
    assert monitor["last_bar_close"]["SPY"] == slot + dt.timedelta(minutes=1)


# ---- finding 2b: premature frame then the complete bar ingests ----

def test_premature_then_complete_bar_ingests_and_watermarks(
        state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    slot = BASE
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(seconds=30)))  # premature
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=1)))   # complete
    monitor = collector.monitor.snapshot()
    assert monitor["refusals_premature"] == 1
    assert monitor["bars_ingested"] == 1
    assert monitor["revisions"] == 0
    assert monitor["last_bar_close"]["SPY"] == slot + dt.timedelta(minutes=1)
    asof = slot + dt.timedelta(minutes=2)
    visible = [b for b in store.history_view(asof) if b.asset_id == "SPY"]
    assert len(visible) == 1 and visible[0].close == Decimal("600.20")


def test_genuine_economic_revision_still_revises(state_root: DevStateRoot) -> None:
    collector, _store = _collector(state_root)
    slot = BASE
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=1),
                              close="600.20"))
    collector.handle(_bar_msg("SPY", slot, slot + dt.timedelta(minutes=4),
                              close="601.00"))
    monitor = collector.monitor.snapshot()
    assert monitor["revisions"] == 1
    assert monitor["bars_ingested"] == 1


# ---- finding 3: restore seeds monitor; re-save preserves watermarks ----

def test_restore_seeds_monitor_and_resave_preserves(state_root: DevStateRoot) -> None:
    store_a = MinuteBarStore()
    collector_a = StreamCollector(store_a, state_root, symbols=("SPY", "QQQ"))
    collector_a.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1)))
    collector_a.handle(_bar_msg("QQQ", BASE, BASE + dt.timedelta(minutes=1, seconds=5)))
    collector_a.save_checkpoint()

    store_b = MinuteBarStore()
    collector_b = StreamCollector(store_b, state_root, symbols=("SPY", "QQQ"))
    collector_b.restore_checkpoint()
    monitor = collector_b.monitor.snapshot()
    assert monitor["last_bar_close"]["SPY"] == BASE + dt.timedelta(minutes=1)
    assert monitor["last_bar_close"]["QQQ"] == BASE + dt.timedelta(minutes=1)
    # re-saving BEFORE day-2 bars arrive must not wipe the restored marks
    collector_b.save_checkpoint()
    doc = json.loads(
        state_root.resolve("stream/checkpoint.json").read_text(encoding="utf-8"))
    assert set(doc["watermarks"]) == {"SPY", "QQQ"}


def test_restore_survives_immediate_resave_empty_store(state_root: DevStateRoot) -> None:
    store_a = MinuteBarStore()
    collector_a = StreamCollector(store_a, state_root, symbols=("SPY", "QQQ"))
    collector_a.handle(_bar_msg("QQQ", BASE, BASE + dt.timedelta(minutes=1)))
    collector_a.save_checkpoint()
    collector_b = StreamCollector(MinuteBarStore(), state_root,
                                  symbols=("SPY", "QQQ"))
    collector_b.restore_checkpoint()
    collector_b.save_checkpoint()   # SPY has no watermark yet
    doc = json.loads(
        state_root.resolve("stream/checkpoint.json").read_text(encoding="utf-8"))
    assert set(doc["watermarks"]) == {"QQQ"}


@pytest.mark.parametrize("content", [
    b"\xff\xfe not utf8",
    b'{"schema": "r10_stream_checkpoint_v1", "watermarks": {"SPY": "not-a-date"}}',
    b'{"schema": "r10_stream_checkpoint_v1", "watermarks": {"SPY": null}}',
    b'{"schema": "r10_stream_checkpoint_v1", "watermarks": {"AAPL": "2026-12-07T14:31:00+00:00"}}',
])
def test_corrupt_checkpoint_variants_fail_closed(
        state_root: DevStateRoot, content: bytes) -> None:
    checkpoint = state_root.resolve("stream/checkpoint.json")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_bytes(content)
    collector = StreamCollector(MinuteBarStore(), state_root,
                                symbols=("SPY", "QQQ"))
    with pytest.raises(CheckpointError, match="CHECKPOINT_CORRUPT"):
        collector.restore_checkpoint()


# ---- finding 8: canonical_decimal edges + naive timestamps + watermark ----

def test_canonical_decimal_collapses_negative_zero() -> None:
    assert str(canonical_decimal("-0.0")) == str(canonical_decimal("0.0")) == "0"


def test_canonical_decimal_refuses_non_finite() -> None:
    with pytest.raises(ValueError, match="NON_FINITE"):
        canonical_decimal("Infinity")


def test_naive_vendor_timestamp_refused_cleanly(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1),
                              timestamp="2026-12-07T14:30:00"))
    monitor = collector.monitor.snapshot()
    assert monitor["malformed_refused"] == 1
    assert len(store.load_all()) == 0


def test_non_finite_volume_refused_cleanly(state_root: DevStateRoot) -> None:
    collector, store = _collector(state_root)
    collector.handle(_bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=1),
                              volume="Infinity"))
    monitor = collector.monitor.snapshot()
    assert monitor["malformed_refused"] == 1
    assert len(store.load_all()) == 0


def test_watermark_never_moves_backwards(state_root: DevStateRoot) -> None:
    collector, _store = _collector(state_root)
    collector.handle(_bar_msg("SPY", BASE + dt.timedelta(minutes=10),
                              BASE + dt.timedelta(minutes=11)))
    late = _bar_msg("SPY", BASE, BASE + dt.timedelta(minutes=10, seconds=30))
    collector.handle(late)   # delayed older minute arrives after a newer one
    monitor = collector.monitor.snapshot()
    assert monitor["last_bar_close"]["SPY"] == BASE + dt.timedelta(minutes=11), (
        "a delayed older bar must never move the checkpoint watermark back")
