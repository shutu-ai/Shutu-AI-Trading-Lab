"""ScriptedEventStream: deterministic offline SPY/QQQ minute bars + Fed
event fixture driving dedup/out-of-order/revision scenarios end-to-end."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from apps.market_gateway.sim_stream import BASE, ScriptedEventStream
from trading_lab.contracts.events import MarketBar
from trading_lab.data.events_r10 import DatasetClass, EventCategory


class TestDefaultScript:
    def test_default_script_has_spy_qqq_bars_and_fed_event(self):
        stream = ScriptedEventStream.default_spy_qqq()
        symbols = {bar.asset_id for bar in stream.bars}
        assert symbols == {"SPY", "QQQ"}
        assert all(bar.interval == "1m" for bar in stream.bars)
        assert len(stream.bars) >= 4
        fed = [e for e in stream.events if e.category == EventCategory.MONETARY]
        assert len(fed) == 1
        assert fed[0].source_id == "fed_press"
        assert fed[0].license_scope == "PUBLIC_DOMAIN"

    def test_bars_available_at_or_after_event_time(self):
        stream = ScriptedEventStream.default_spy_qqq()
        for bar in stream.bars:
            assert bar.ts_available_utc >= bar.ts_event_utc

    def test_fixture_events_are_sim_synthetic(self):
        """Round-3 P0-2: a scripted fixture is SIM_SYNTHETIC — it never
        labels itself LIVE_FORWARD."""
        stream = ScriptedEventStream.default_spy_qqq()
        assert stream.events
        assert all(e.dataset_class is DatasetClass.SIM_SYNTHETIC
                   for e in stream.events)

    def test_fixture_is_pure_in_memory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ScriptedEventStream.default_spy_qqq()
        assert list(tmp_path.iterdir()) == []


class TestScenarioKnobs:
    def test_out_of_order_delivery_preserves_multiset(self):
        stream = ScriptedEventStream.default_spy_qqq()
        ordered = stream.events
        shuffled = stream.delivered_events(out_of_order=True)
        assert sorted(e.event_id for e in shuffled) == sorted(e.event_id for e in ordered)
        assert len(ordered) >= 2
        assert [e.event_id for e in shuffled] != [e.event_id for e in ordered]

    def test_duplicate_delivery_same_fingerprint(self):
        stream = ScriptedEventStream.default_spy_qqq()
        delivered = stream.delivered_events(duplicate_event_ids=("fed-0001",))
        fed = [e for e in delivered if e.event_id == "fed-0001"]
        assert len(fed) == 2
        assert fed[0].content_fingerprint == fed[1].content_fingerprint

    def test_late_revision_points_to_original(self):
        stream = ScriptedEventStream.default_spy_qqq()
        delivered = stream.delivered_events(late_revision=True)
        revisions = [e for e in delivered if e.revision_of is not None]
        assert len(revisions) == 1
        assert revisions[0].revision_of == "fed-0001"
        assert revisions[0].content_fingerprint != next(
            e.content_fingerprint for e in delivered if e.event_id == "fed-0001"
        )
        assert revisions[0].actual_available_at.value > next(
            e.actual_available_at.value for e in delivered if e.event_id == "fed-0001"
        )


class TestFullAftermathWindow:
    """§4 E2E: a FULL aftermath-window fixture — fed-0001's 30m horizon
    COMPLETES inside the data (final result), fed-0002's stays PENDING;
    closes are engineered so the pre-event baseline is unambiguous
    (SPY 600.25 / QQQ 520.10 at 14:31, the last pre-event minute)."""

    def test_bars_cover_forty_minutes_for_both_assets(self):
        stream = ScriptedEventStream.full_aftermath_window()
        bars = stream.bars
        assert {b.asset_id for b in bars} == {"SPY", "QQQ"}
        assert len(bars) == 80
        assert all(b.interval == "1m" for b in bars)
        assert all(b.ts_available_utc == b.ts_event_utc + dt.timedelta(minutes=1)
                   for b in bars)

    def test_baseline_closes_engineered(self):
        stream = ScriptedEventStream.full_aftermath_window()
        by = {(b.asset_id, b.ts_event_utc): b for b in stream.bars}
        pre_boundary = BASE + dt.timedelta(minutes=1)   # 14:31 bar
        assert by[("SPY", pre_boundary)].close == Decimal("600.25")
        assert by[("QQQ", pre_boundary)].close == Decimal("520.10")
        horizon_last = BASE + dt.timedelta(minutes=31)   # 15:01: closes 15:02
        assert by[("SPY", horizon_last)].close == Decimal("597.25")
        assert by[("QQQ", horizon_last)].close == Decimal("521.60")

    def test_events_schedule(self):
        stream = ScriptedEventStream.full_aftermath_window()
        by_id = {e.event_id: e for e in stream.events}
        assert set(by_id) == {"fed-0001", "fed-0002", "geo-0001"}
        assert (by_id["fed-0001"].actual_available_at.value
                == BASE + dt.timedelta(minutes=2))
        assert (by_id["fed-0002"].actual_available_at.value
                == BASE + dt.timedelta(minutes=35, seconds=6))
        assert by_id["fed-0002"].category is EventCategory.MACRO
        assert by_id["fed-0002"].source_id == "fed_press"
        assert by_id["geo-0001"].llm_transmission_allowed is False
        assert all(e.dataset_class is DatasetClass.SIM_SYNTHETIC
                   for e in stream.events)


class TestEndToEndThroughStore:
    def test_fixture_events_ingest_cleanly(self, tmp_path):
        from trading_lab.data.event_store import EventStore, IngestStatus

        from .conftest import build_activation

        stream = ScriptedEventStream.default_spy_qqq()
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation())                       # fed_press
        store.register_activation(build_activation(                         # gdelt_sim
            source_id="gdelt_sim",
            data_categories=("INTERNATIONAL",),
            llm_transmission_allowed=False,   # GDELT metadata -> LLM still unauthorized
            authorization_ref="AUTH-INFO-SOURCES-gdelt-sim-PENDING",
        ))
        for event in stream.events:
            result = store.append(event)
            assert result.status is IngestStatus.INGESTED
        asof = max(e.actual_available_at.value for e in stream.events)
        view = store.effective_view(asof)
        assert any(e.event_id == "fed-0001" for e in view)
        assert any(e.event_id == "geo-0001" for e in view)
