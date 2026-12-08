"""P0-A: illegal revisions never silently override.

A revision must belong to its target: same source, same dedup group, and
a linear chain (the target must not already be superseded). Cross-source,
cross-group and branching revisions are REFUSED and audited — never
ingested.
"""

from __future__ import annotations

import datetime as dt

from trading_lab.data.event_store import EventStore, IngestStatus

from .conftest import BASE, build_activation, build_event, vts


def _revision(event_id: str, revision_of: str, *, source_id: str = "fed_press",
              dedup_group_id: str = "g-0001", avail_s: int = 61,
              fingerprint: str) -> object:
    return build_event(
        event_id=event_id,
        source_id=source_id,
        dedup_group_id=dedup_group_id,
        revision_of=revision_of,
        content_fingerprint=fingerprint,
        first_observed_at=vts(BASE + dt.timedelta(seconds=avail_s - 1)),
        ingested_at=vts(BASE + dt.timedelta(seconds=avail_s)),
        actual_available_at=vts(BASE + dt.timedelta(seconds=avail_s)),
    )


def _seeded_store_with_original(tmp_path, event_factory):
    store = EventStore(tmp_path / "events.jsonl")
    store.register_activation(build_activation())
    # a second fully-authorized source: cross-source revisions below come
    # from an ACTIVATED source, so only the relation check can refuse them
    store.register_activation(build_activation(
        source_id="bs_press", data_categories=("MACRO", "MONETARY"),
        authorization_ref="AUTH-INFO-SOURCES-bs-press-2026-12"))
    assert store.append(event_factory()).status is IngestStatus.INGESTED
    return store


class TestIllegalRevisionRefusal:
    def test_cross_source_revision_refused(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        result = store.append(_revision(
            "evt-0001-rev1", "evt-0001", source_id="bs_press",
            fingerprint="b" * 64))
        assert result.status is IngestStatus.REFUSED_INVALID_REVISION_RELATION
        remaining = store.load_all()
        assert len(remaining) == 1 and remaining[0].event_id == "evt-0001"

    def test_cross_group_revision_refused(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        result = store.append(_revision(
            "evt-0001-rev1", "evt-0001", dedup_group_id="g-other",
            fingerprint="b" * 64))
        assert result.status is IngestStatus.REFUSED_INVALID_REVISION_RELATION
        assert len(store.load_all()) == 1   # original only

    def test_branching_revision_refused(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        assert store.append(_revision(
            "evt-0001-rev1", "evt-0001", fingerprint="b" * 64)
        ).status is IngestStatus.INGESTED
        result = store.append(_revision(
            "evt-0001-rev-branch", "evt-0001", fingerprint="d" * 64))
        assert result.status is IngestStatus.REFUSED_INVALID_REVISION_RELATION
        assert store.superseded_by("evt-0001") == "evt-0001-rev1"   # first superseder stands

    def test_legal_chain_still_ingests(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        assert store.append(_revision(
            "evt-0001-rev1", "evt-0001", fingerprint="b" * 64)
        ).status is IngestStatus.INGESTED
        result = store.append(_revision(
            "evt-0001-rev2", "evt-0001-rev1", avail_s=121,
            fingerprint="c" * 64))
        assert result.status is IngestStatus.INGESTED
        assert store.superseded_by("evt-0001-rev1") == "evt-0001-rev2"

    def test_refusals_audited_with_reasons_and_file_untouched(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        before = store.path.read_text(encoding="utf-8")
        store.append(_revision("evt-0001-rev1", "evt-0001", source_id="bs_press",
                               dedup_group_id="g-other", fingerprint="b" * 64))
        assert len(store.refusals()) == 1
        record = store.refusals()[0]
        assert record["status"] == "REFUSED_INVALID_REVISION_RELATION"
        assert set(record["reasons"]) == {"SOURCE_MISMATCH", "GROUP_MISMATCH"}
        assert store.path.read_text(encoding="utf-8") == before
        ok, _msg = store.verify()
        assert ok is True


class TestRevisionAvailabilityOrder:
    """Round-3 P0-3: a revision cannot claim availability EARLIER than
    its target's legal availability — the correction cannot predate the
    thing it corrects."""

    def test_revision_available_before_target_refused(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        result = store.append(_revision(
            "evt-0001-rev1", "evt-0001", avail_s=1, fingerprint="b" * 64))
        assert result.status is IngestStatus.REFUSED_INVALID_REVISION_RELATION
        # reasons are audited on the refusal record (the established
        # IngestResult carries no reasons — see _refuse)
        assert len(store.refusals()) == 1
        assert "REVISION_BEFORE_TARGET_AVAILABILITY" in store.refusals()[0]["reasons"]
        assert len(store.load_all()) == 1

    def test_revision_at_target_availability_allowed(self, tmp_path, event_factory):
        store = _seeded_store_with_original(tmp_path, event_factory)
        result = store.append(_revision(
            "evt-0001-rev1", "evt-0001", avail_s=2, fingerprint="b" * 64))
        assert result.status is IngestStatus.INGESTED
        assert store.superseded_by("evt-0001") == "evt-0001-rev1"
