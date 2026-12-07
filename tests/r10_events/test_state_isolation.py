"""DEV_PRODUCTION_ISOLATION_GATE foundations: every R10 write lands inside
the declared dev state root; nothing writes to production paths."""

from __future__ import annotations

import pytest

from trading_lab.data.event_store import EventStore

from .conftest import build_activation, build_event


class TestWriteConfinement:
    def test_store_writes_only_its_two_files(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation())
        store.append(event_factory())
        store.append(event_factory(source_id="gdelt", event_id="evt-gdelt-1",
                                   dedup_group_id="g-gdelt",
                                   content_fingerprint="7" * 64))
        names = sorted(p.name for p in tmp_path.iterdir())
        assert names == ["events.jsonl", "events.jsonl.refusals.jsonl"]

    def test_store_rejects_empty_path_directory_assumptions(self, tmp_path):
        store = EventStore(tmp_path / "nested" / "events.jsonl")
        store.register_activation(build_activation())
        store.append(build_event())
        assert (tmp_path / "nested" / "events.jsonl").exists()

    def test_no_state_outside_declared_root(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "root" / "events.jsonl")
        store.register_activation(build_activation())
        store.append(event_factory())
        outside = [p for p in tmp_path.rglob("*") if "root" not in str(p)]
        assert outside == []
