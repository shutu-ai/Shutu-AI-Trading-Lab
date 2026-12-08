"""EventStore skeleton: append-only digest chain, dedup, out-of-order
tolerance, as-of (PIT) queries, revision chains, authorization refusal."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from trading_lab.data.event_store import EventStore, EventStoreError, IngestStatus
from trading_lab.data.events_r10 import ConflictState
from trading_lab.security.canonical import canonical_json_bytes, sha256_hex

from .conftest import BASE, build_activation, build_event, vts


@pytest.fixture()
def store(tmp_path):
    s = EventStore(tmp_path / "events.jsonl")
    s.register_activation(build_activation())
    return s


class TestIngestAndRoundtrip:
    def test_ingest_and_load_roundtrip(self, store, event_factory):
        result = store.append(event_factory())
        assert result.status is IngestStatus.INGESTED
        assert store.load_all()[0].event_id == "evt-0001"

    def test_duplicate_event_id_idempotent_no_second_line(self, store, event_factory):
        store.append(event_factory())
        result = store.append(event_factory())
        assert result.status is IngestStatus.DUPLICATE
        assert len(store.load_all()) == 1

    def test_duplicate_content_fingerprint_rejected(self, store, event_factory):
        store.append(event_factory())
        result = store.append(event_factory(event_id="evt-0002", dedup_group_id="g-0002"))
        assert result.status is IngestStatus.DUPLICATE_CONTENT
        assert len(store.load_all()) == 1


class TestAuthorizationRefusal:
    def test_unactivated_source_refused_and_audited(self, store, event_factory):
        result = store.append(event_factory(source_id="gdelt", dedup_group_id="g-gdelt"))
        assert result.status is IngestStatus.REFUSED_SOURCE_NOT_AUTHORIZED
        assert len(store.refusals()) == 1
        assert store.refusals()[0]["status"] == "REFUSED_SOURCE_NOT_AUTHORIZED"
        assert store.load_all() == ()

    def test_storage_not_allowed_refused(self, tmp_path, event_factory):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(build_activation(storage_allowed=False))
        result = store.append(event_factory())
        assert result.status is IngestStatus.REFUSED_STORAGE_NOT_ALLOWED
        assert store.load_all() == ()

    def test_refusal_leaves_event_file_untouched(self, store, event_factory):
        store.append(event_factory(event_id="evt-ok", dedup_group_id="g-ok"))
        before = (store.path).read_text(encoding="utf-8")
        store.append(event_factory(source_id="unknown-src", event_id="evt-rej",
                                   dedup_group_id="g-x",
                                   content_fingerprint="6" * 64))
        assert len(store.refusals()) == 1
        assert (store.path).read_text(encoding="utf-8") == before
        ok, _msg = store.verify()
        assert ok is True


class TestOrderingAndPIT:
    def test_out_of_order_ingestion_preserved(self, store, event_factory):
        later = event_factory(
            event_id="evt-late", dedup_group_id="g-late",
            occurred_at=vts(build_event_shifted(+300)),
            published_at=vts(build_event_shifted(+300)),
            first_observed_at=vts(build_event_shifted(+301)),
            ingested_at=vts(build_event_shifted(+302)),
            actual_available_at=vts(build_event_shifted(+302)),
        )
        earlier = event_factory(event_id="evt-early", dedup_group_id="g-early",
                                content_fingerprint="9" * 64)
        store.append(later)    # ingested FIRST despite later times
        store.append(earlier)
        loaded = store.load_all()
        assert [e.event_id for e in loaded] == ["evt-late", "evt-early"]

    def test_asof_query_respects_actual_available_boundary(self, store, event_factory):
        at_1431 = event_factory(
            event_id="evt-1431", dedup_group_id="g-1431",
            actual_available_at=vts(BASE + dt.timedelta(minutes=1)),
        )
        at_1432 = event_factory(
            event_id="evt-1432", dedup_group_id="g-1432",
            content_fingerprint="8" * 64,
            actual_available_at=vts(BASE + dt.timedelta(minutes=2)),
        )
        store.append(at_1431)
        store.append(at_1432)
        view = store.effective_view(BASE + dt.timedelta(minutes=1, seconds=30))
        assert [e.event_id for e in view] == ["evt-1431"]
        view_all = store.effective_view(BASE + dt.timedelta(minutes=2))
        assert [e.event_id for e in view_all] == ["evt-1431", "evt-1432"]


class TestRevisionChain:
    def test_revision_marks_original_superseded(self, store, event_factory):
        store.append(event_factory())
        revision = event_factory(
            event_id="evt-0001-rev1", dedup_group_id="g-0001",
            content_fingerprint="b" * 64,
            revision_of="evt-0001",
            first_observed_at=vts(build_event_shifted(+60)),
            ingested_at=vts(build_event_shifted(+61)),
            actual_available_at=vts(build_event_shifted(+61)),
        )
        result = store.append(revision)
        assert result.status is IngestStatus.INGESTED
        assert store.superseded_by("evt-0001") == "evt-0001-rev1"
        view = store.effective_view(BASE + dt.timedelta(minutes=5))
        assert [e.event_id for e in view] == ["evt-0001-rev1"]
        assert store.get("evt-0001") is not None  # original retained, never rewritten

    def test_revision_to_unknown_target_refused(self, store, event_factory):
        result = store.append(event_factory(revision_of="evt-ghost", dedup_group_id="g-ghost"))
        assert result.status is IngestStatus.REFUSED_REVISION_TARGET_MISSING
        assert store.load_all() == ()


class TestIntegrityAndQueries:
    def test_tampered_line_fails_verification_on_open(self, store, event_factory):
        store.append(event_factory())
        raw = store.path.read_text(encoding="utf-8").replace("fed_press", "fam_press")
        store.path.write_text(raw, encoding="utf-8")
        with pytest.raises(EventStoreError):
            EventStore(store.path)

    def test_conflicts_queryable_by_dedup_group(self, store, event_factory):
        store.append(event_factory(conflict_state=ConflictState.CONFLICTING))
        store.append(event_factory(
            event_id="evt-alt", dedup_group_id="g-0001",
            content_fingerprint="c" * 64,
            conflict_state=ConflictState.CONFLICTING,
            first_observed_at=vts(build_event_shifted(+5)),
            ingested_at=vts(build_event_shifted(+6)),
            actual_available_at=vts(build_event_shifted(+6)),
        ))
        group = store.conflicts_for_group("g-0001")
        assert {e.event_id for e in group} == {"evt-0001", "evt-alt"}

    def test_export_rows_carries_license_and_times(self, store, event_factory):
        store.append(event_factory())
        rows = store.export_rows()
        assert rows[0]["license_scope"] == "PUBLIC_DOMAIN"
        assert rows[0]["actual_available_at"].startswith("2026-12-04T14:30:02")
        assert rows[0]["dataset_class"] == "LIVE_FORWARD"


def build_event_shifted(seconds: int) -> dt.datetime:
    return BASE + dt.timedelta(seconds=seconds)


class TestLoadTimeRevisionValidation:
    """Review finding 4: the P0-3 availability invariant holds on OPEN —
    a chain-valid store line written by pre-fix code must fail closed
    instead of rebuilding the PIT corruption."""

    def test_store_with_revision_before_target_refuses_to_load(
            self, tmp_path, event_factory):
        path = tmp_path / "events.jsonl"
        store = EventStore(path)
        store.register_activation(build_activation())
        store.append(event_factory())   # evt-0001 available BASE+2s
        rev = build_event(
            event_id="evt-0001-rev1", revision_of="evt-0001",
            content_fingerprint="b" * 64,
            first_observed_at=vts(BASE),
            ingested_at=vts(BASE + dt.timedelta(seconds=1)),
            actual_available_at=vts(BASE + dt.timedelta(seconds=1)))
        lines = store.path.read_text(encoding="utf-8").splitlines()
        prev = json.loads(lines[-1])["digest"]
        event_dict = json.loads(rev.model_dump_json())
        body = {"prev": prev, "event": event_dict}
        line = {"prev": prev,
                "digest": sha256_hex(canonical_json_bytes(body)),
                "event": event_dict}
        with store.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True,
                                separators=(",", ":")) + "\n")
        with pytest.raises(EventStoreError, match="available before its target"):
            EventStore(path)
