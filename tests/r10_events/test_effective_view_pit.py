"""P0-A: effective_view PIT revision semantics.

Visibility-first: an event is superseded AT asof only when the revision
that replaces it is ITSELF visible (actual_available_at <= asof). A global
supersede map hides originals before their revisions exist — the defect
this file pins.
"""

from __future__ import annotations

import datetime as dt

from trading_lab.data.event_store import EventStore, IngestStatus

from .conftest import BASE, build_activation, build_event, vts


def _shifted_event(event_id: str, *, revision_of: str | None, avail_s: int,
                   fingerprint: str) -> object:
    return build_event(
        event_id=event_id,
        revision_of=revision_of,
        content_fingerprint=fingerprint,
        first_observed_at=vts(BASE + dt.timedelta(seconds=avail_s - 1)),
        ingested_at=vts(BASE + dt.timedelta(seconds=avail_s)),
        actual_available_at=vts(BASE + dt.timedelta(seconds=avail_s)),
    )


def _id_at(view, asof: dt.datetime) -> list[str]:
    return [e.event_id for e in view]


def _seeded_store(tmp_path):
    store = EventStore(tmp_path / "events.jsonl")
    store.register_activation(build_activation())
    return store


class TestPitRevisionVisibility:
    def test_before_revision_effective_returns_original(self, tmp_path, event_factory):
        store = _seeded_store(tmp_path)
        original = event_factory()   # available BASE+2s
        revision = _shifted_event("evt-0001-rev1", revision_of="evt-0001",
                                  avail_s=61, fingerprint="b" * 64)
        assert store.append(original).status is IngestStatus.INGESTED
        assert store.append(revision).status is IngestStatus.INGESTED

        view = store.effective_view(BASE + dt.timedelta(seconds=30))
        assert _id_at(view, BASE) == ["evt-0001"]

    def test_at_revision_effective_returns_revision(self, tmp_path, event_factory):
        store = _seeded_store(tmp_path)
        store.append(event_factory())
        store.append(_shifted_event("evt-0001-rev1", revision_of="evt-0001",
                                    avail_s=61, fingerprint="b" * 64))

        view = store.effective_view(BASE + dt.timedelta(seconds=61))
        assert _id_at(view, BASE) == ["evt-0001-rev1"]

    def test_multilevel_chain_resolved_by_time(self, tmp_path, event_factory):
        store = _seeded_store(tmp_path)
        store.append(event_factory())
        store.append(_shifted_event("evt-0001-rev1", revision_of="evt-0001",
                                    avail_s=61, fingerprint="b" * 64))
        store.append(_shifted_event("evt-0001-rev2", revision_of="evt-0001-rev1",
                                    avail_s=121, fingerprint="c" * 64))

        at_30 = store.effective_view(BASE + dt.timedelta(seconds=30))
        at_90 = store.effective_view(BASE + dt.timedelta(seconds=90))
        at_150 = store.effective_view(BASE + dt.timedelta(seconds=150))
        assert _id_at(at_30, BASE) == ["evt-0001"]
        assert _id_at(at_90, BASE) == ["evt-0001-rev1"]
        assert _id_at(at_150, BASE) == ["evt-0001-rev2"]

    def test_reopened_store_same_result(self, tmp_path, event_factory):
        store = _seeded_store(tmp_path)
        store.append(event_factory())
        store.append(_shifted_event("evt-0001-rev1", revision_of="evt-0001",
                                    avail_s=61, fingerprint="b" * 64))
        asof = BASE + dt.timedelta(seconds=30)
        before = _id_at(store.effective_view(asof), BASE)

        reopened = EventStore(tmp_path / "events.jsonl")
        assert _id_at(reopened.effective_view(asof), BASE) == before

    def test_unrelated_events_unaffected_by_later_revision(self, tmp_path, event_factory):
        store = _seeded_store(tmp_path)
        store.append(event_factory())   # evt-0001, BASE+2s
        other = event_factory(
            event_id="evt-other", dedup_group_id="g-other",
            content_fingerprint="9" * 64,
            actual_available_at=vts(BASE + dt.timedelta(seconds=5)),
            ingested_at=vts(BASE + dt.timedelta(seconds=5)),
        )
        store.append(other)
        store.append(_shifted_event("evt-0001-rev1", revision_of="evt-0001",
                                    avail_s=61, fingerprint="b" * 64))

        view = store.effective_view(BASE + dt.timedelta(seconds=30))
        assert _id_at(view, BASE) == ["evt-0001", "evt-other"]
