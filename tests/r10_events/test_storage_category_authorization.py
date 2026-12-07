"""P0-B: EventStore enforces per-category collection/storage authorization.

An activation may be allowed + storage_allowed yet only for its declared
``data_categories``; events outside them never enter the store and the
refusal is audited.
"""

from __future__ import annotations

from trading_lab.data.events_r10 import EventCategory
from trading_lab.data.event_store import EventStore, IngestStatus

from .conftest import build_activation, build_event


class TestStorageCategoryAuthorization:
    def test_event_category_outside_activation_refused(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation(data_categories=("MACRO",)))
        result = store.append(build_event())   # MONETARY event
        assert result.status is IngestStatus.REFUSED_CATEGORY_NOT_AUTHORIZED
        assert store.load_all() == ()

    def test_category_check_runs_after_source_activation(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        result = store.append(build_event())   # no activation at all
        assert result.status is IngestStatus.REFUSED_SOURCE_NOT_AUTHORIZED

    def test_refused_category_audited_and_chain_intact(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation(data_categories=("MACRO",)))
        store.append(build_event())
        record = store.refusals()[-1]
        assert record["status"] == "REFUSED_CATEGORY_NOT_AUTHORIZED"
        assert record["category"] == "MONETARY"
        ok, _msg = store.verify()
        assert ok is True

    def test_multi_category_activation_admits_declared_only(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation(
            data_categories=("MONETARY", "MACRO")))
        assert store.append(build_event()).status is IngestStatus.INGESTED
        refused = store.append(build_event(
            event_id="evt-corp", dedup_group_id="g-corp",
            category=EventCategory.CORPORATE,
            content_fingerprint="4" * 64))
        assert refused.status is IngestStatus.REFUSED_CATEGORY_NOT_AUTHORIZED
        assert [e.event_id for e in store.load_all()] == ["evt-0001"]
