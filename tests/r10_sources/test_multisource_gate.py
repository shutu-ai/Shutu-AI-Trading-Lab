"""B-line gate drive: Fed RSS fetcher (offline fixture), coverage
report, weekend/polling schedule, event-store dedup across re-fetches,
and the AUTH-INFO-SOURCES draft corrections (gdelt identity + SEC scope).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from apps.info_gateway.adapters_r10 import (
    edgar_filing_to_market_event,
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
)
from apps.info_gateway.coverage import coverage_report
from apps.info_gateway.fed_executor import FedPressFetcher, should_poll
from trading_lab.data.calendar import MarketCalendar
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore

UTC = dt.timezone.utc
REPO = Path(__file__).resolve().parents[2]

GDELT_ITEM = {"DATEADDED": "20261208T143000Z",
              "SOURCEURL": "https://example.com/trade",
              "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"}
EDGAR_FILING = {"acceptanceDateTime": "2026-12-08T14:30:00Z",
                "form": "8-K", "cik": "1234567",
                "accessionNumber": "0001234567-26-000001",
                "companyNameLong": "ACME Corp"}


def _grants() -> dict[str, Any]:
    """AUTH-INFO-SOURCES-shaped grants for the three wired sources:
    storage+research allowed; LLM transmission ONLY for fed (Fed-only
    LLM scope) — gdelt metadata stays transmission-refused."""
    from trading_lab.data.events_r10 import InfoSourceActivation

    def grant(source_id: str, llm: bool, categories: tuple[str, ...]):
        return InfoSourceActivation(
            source_id=source_id, allowed=True,
            data_categories=categories, min_interval_seconds=5,
            storage_allowed=True, research_use_allowed=True,
            llm_transmission_allowed=llm, retention_days=3650,
            authorization_ref="AUTH-INFO-SOURCES-B1", attested_by="owner",
            attested_at="2026-12-08")

    return {
        "fed_press": grant("fed_press", True, ("MONETARY",)),
        "gdelt_doc": grant("gdelt_doc", False, ("INTERNATIONAL",)),
        "edgar": grant("edgar", True, ("CORPORATE", "EARNINGS")),
    }


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def test_fed_fetcher_parses_recorded_fixture() -> None:
    xml = (REPO / "apps" / "info_gateway" / "fixtures"
           / "fed_press_sample.xml").read_text(encoding="utf-8")
    items = FedPressFetcher().parse(xml)
    assert len(items) >= 1
    event = fed_press_to_market_event(items[0])
    assert event.source_id == "fed_press"
    assert event.llm_transmission_allowed is True
    assert event.license_scope == "PUBLIC_DOMAIN"


def test_multisource_drive_through_event_store_with_coverage(
        state_root) -> None:
    from apps.info_gateway.source_authorization import (
        parse_source_authorization)
    from apps.info_gateway.source_executor import (
        SourceExecutor, SourceRateGate, build_executors)

    def _src_auth(source_id, host, prefix):
        return parse_source_authorization({
            "source_id": source_id, "interface_host": host,
            "interface_path_prefix": prefix,
            "category": "public_release",
            "purpose": "personal local read-only research",
            "valid_from": "2026-12-07T00:00:00Z",
            "valid_until": "2027-03-07T00:00:00Z",
            "daily_cap": 400})

    wired = build_executors(state_root, authorizations={
        "fed_press": _src_auth("fed_press", "www.federalreserve.gov",
                               "/feeds/"),
        "gdelt_doc": _src_auth("gdelt_doc", "api.gdeltproject.org",
                               "/api/v2/"),
        "edgar": _src_auth("edgar", "data.sec.gov", "/submissions/")})
    xml = (REPO / "apps" / "info_gateway" / "fixtures"
           / "fed_press_sample.xml").read_text(encoding="utf-8")
    fed_items = FedPressFetcher().parse(xml)
    gdelt_items = [GDELT_ITEM]
    edgar_items = [EDGAR_FILING]

    # point each executor's fetch at its offline fixture items
    wired["fed_press"]._fetch = lambda params: fed_items
    wired["gdelt_doc"]._fetch = lambda params: gdelt_items
    wired["edgar"]._fetch = lambda params: edgar_items
    wired["gdelt_doc"]._convert = lambda item: gdelt_doc_to_market_event(
        item, source_id="gdelt_doc")

    store = EventStore(state_root.resolve("sources/events.json"),
                       activations=_grants())
    results = {}
    for source_id in ("fed_press", "gdelt_doc", "edgar"):
        results[source_id] = wired[source_id].fetch_page({})
        for event in results[source_id].events:
            store.append(event)

    report = coverage_report(results, registry=wired,
                             window=("2026-12-01", "2026-12-31"))
    assert report["fed_press"]["converted"] >= 1
    assert report["gdelt_doc"]["converted"] == 1
    assert report["edgar"]["converted"] == 1
    assert report["bls_bd"]["status"] == "NOT_AUTHORIZED"
    assert report["window"] == ("2026-12-01", "2026-12-31")
    # gdelt events in the store carry the REAL identity, never gdelt_sim
    stored_sources = {e.source_id for e in store.load_all()}
    assert "gdelt_doc" in stored_sources
    assert "gdelt_sim" not in stored_sources
    # gdelt metadata is NOT LLM-transmission-authorized
    for e in store.load_all():
        if e.source_id == "gdelt_doc":
            assert e.llm_transmission_allowed is False

    # re-fetch: the event store dedups (same fingerprints → no growth)
    before = len(store.load_all())
    for source_id in ("fed_press", "gdelt_doc", "edgar"):
        for event in results[source_id].events:
            store.append(event)
    assert len(store.load_all()) == before


def test_weekend_and_polling_schedule() -> None:
    cal = MarketCalendar(holidays=set())
    saturday = dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
    monday = dt.datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
    # information collection is trade-session independent: weekends allowed
    assert should_poll("fed_press", saturday, cal) is True
    assert should_poll("gdelt_doc", saturday, cal) is True
    assert should_poll("edgar", monday, cal) is True
    # a source NOT in the cadence table never polls
    assert should_poll("unknown_source", monday, cal) is False


def test_auth_info_sources_draft_revisions() -> None:
    text = (REPO / "docs" / "auth" / "AUTH-INFO-SOURCES_batch1_draft_2026-12-07.md"
            ).read_text(encoding="utf-8")
    # gdelt identity separation: the real source identity is distinct
    assert "gdelt_doc" in text and "gdelt_sim" in text
    assert "不得" in text  # the sim identity must not be used for real fetches
    # SEC scope wording: metadata + structured facts only, frames excluded
    assert "frames" in text
    # ingestion authorization ≠ LLM transmission authorization
    assert "不等于" in text or "不得" in text
