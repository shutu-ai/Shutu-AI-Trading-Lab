"""B线: offline thin adapters Fed/GDELT/SEC → MarketEvent.

Each mapping is PIT-correct per master plan §4.2 (Fed pubDate;
GDELT DATEADDED with EventDate FORBIDDEN as PIT — occurred stays
UNKNOWN; EDGAR acceptanceDateTime with filingDate never used for
availability), produces contract-valid events that a REAL EventStore
ingests under a matching activation, and carries the honest statuses
(GDELT hard-codes llm_transmission_allowed=False; fixture mappings are
HISTORICAL_REPLAY).
"""

from __future__ import annotations

import json
from pathlib import Path

from apps.info_gateway.adapters_r10 import (
    edgar_filing_to_market_event,
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
)
from r10_events.conftest import build_activation
from trading_lab.data.event_store import EventStore, IngestStatus
from trading_lab.data.events_r10 import (
    DatasetClass,
    TimeEvidence,
    TimePrecision,
    llm_transmission_verdict,
)
from trading_lab.intel.activations import SLICE_SCOPE, build_slice_activation

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert data["_provenance"].startswith("schema-derived fixture, not a capture")
    return data


def _activation_for(source_id: str, categories: tuple[str, ...]):
    return build_activation(source_id=source_id, data_categories=categories)


class TestFedAdapter:
    def test_pub_date_is_vendor_fact_published_at(self):
        item = _load("fed_press_sample.json")
        event = fed_press_to_market_event(item)
        assert event.source_id == "fed_press"
        assert event.category.value == "MONETARY"
        assert event.published_at.evidence is TimeEvidence.VENDOR_FACT
        assert event.published_at.value.isoformat().startswith("2026-12-04T14:32")
        assert event.dataset_class is DatasetClass.HISTORICAL_REPLAY

    def test_ingests_into_real_store(self, tmp_path):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(_activation_for("fed_press", ("MONETARY",)))
        result = store.append(fed_press_to_market_event(_load("fed_press_sample.json")))
        assert result.status is IngestStatus.INGESTED

    def test_naive_pubdate_refused(self):
        """RFC-822 "-0000" (unknown offset) parses NAIVE — attaching the
        machine-local offset would silently shift the PIT anchor hours."""
        import pytest
        with pytest.raises(ValueError, match="NAIVE_PUBDATE"):
            fed_press_to_market_event({
                **_load("fed_press_sample.json"),
                "pubDate": "Fri, 04 Dec 2026 14:32:00 -0000",
            })


class TestGdeltAdapter:
    def test_event_date_never_used_as_pit(self):
        record = _load("gdelt_doc_sample.json")
        event = gdelt_doc_to_market_event(record)
        assert event.occurred_at.evidence is TimeEvidence.UNKNOWN
        assert event.occurred_at.value is None
        assert event.occurred_at.precision is TimePrecision.UNKNOWN
        # DATEADDED is the PIT anchor
        assert event.first_observed_at.value.isoformat().startswith("2026-12-04T14:35")

    def test_llm_transmission_hard_off_and_verdict_refuses(self):
        event = gdelt_doc_to_market_event(_load("gdelt_doc_sample.json"))
        assert event.llm_transmission_allowed is False
        verdict = llm_transmission_verdict(
            event, build_slice_activation("gdelt_sim"), scope=SLICE_SCOPE)
        assert verdict.allowed is False

    def test_ingests_into_real_store(self, tmp_path):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(_activation_for("gdelt_sim", ("INTERNATIONAL",)))
        result = store.append(gdelt_doc_to_market_event(_load("gdelt_doc_sample.json")))
        assert result.status is IngestStatus.INGESTED


class TestEdgarAdapter:
    def test_acceptance_date_time_is_availability(self):
        filing = _load("edgar_filing_sample.json")
        event = edgar_filing_to_market_event(filing)
        assert event.source_id == "edgar"
        assert event.category.value == "CORPORATE"
        assert event.published_at.value.isoformat().startswith("2026-12-04T14:31:30")
        assert event.published_at.evidence is TimeEvidence.VENDOR_FACT
        # filingDate is NOT the availability anchor (never appears in the stamps)
        assert "2026-12-04T00:00" not in event.published_at.value.isoformat()

    def test_amendment_maps_as_legal_revision(self, tmp_path):
        store = EventStore(tmp_path / "events.jsonl")
        store.register_activation(_activation_for("edgar", ("CORPORATE",)))
        original = edgar_filing_to_market_event(_load("edgar_filing_sample.json"))
        assert store.append(original).status is IngestStatus.INGESTED
        amendment = edgar_filing_to_market_event({
            **_load("edgar_filing_sample.json"),
            "accessionNumber": "0001652044-26-000123-A1",
            "acceptanceDateTime": "2026-12-04T15:10:00.000Z",
        }, revision_of=original.event_id)
        assert store.append(amendment).status is IngestStatus.INGESTED
        assert store.superseded_by(original.event_id) == amendment.event_id
