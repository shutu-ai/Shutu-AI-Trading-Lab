"""B-line per-source executor framework: authorization + identity
separation (sim/real), rate gates, persisted per-source day budgets,
converter-failure isolation, registry with blocked sources.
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
from apps.info_gateway.fetch_ledger import SourceFetchLedger
from apps.info_gateway.source_executor import (
    BlockedSource,
    SourceExecutor,
    SourceRateGate,
    build_executors,
)
from trading_lab.data.dev_root import DevStateRoot

BASE = dt.datetime(2026, 12, 8, 15, 0, tzinfo=dt.timezone.utc)

FED_ITEM = {
    "title": "Federal Reserve issues FOMC statement",
    "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261208a.htm",
    "pubDate": "Mon, 08 Dec 2026 14:30:00 -0500",
    "description": "The Federal Reserve keeps the target range unchanged.",
}


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _executor(source_id, convert, *, identity="owner-auth", rate=None,
              clock=lambda: BASE, ledger=None, state_root=None):
    if ledger is None and state_root is not None:
        ledger = SourceFetchLedger(state_root)
    return SourceExecutor(
        source_id, activation_identity=identity,
        fetch=lambda params: [dict(params.get("item", {}))],
        convert=convert, rate=rate or SourceRateGate(0, 100),
        clock=clock, ledger=ledger,
        sleep=lambda s: None)


def test_unauthorized_source_refused(state_root) -> None:
    executor = _executor("fed_press", fed_press_to_market_event,
                         identity=None, state_root=state_root)
    with pytest.raises(Exception, match="SOURCE_NOT_AUTHORIZED"):
        executor.fetch_page({"item": FED_ITEM})


def test_identity_mixing_refused(state_root) -> None:
    """The real GDELT executor must carry the gdelt_doc identity: the
    parameterized converter emits it and the executor's gate enforces it."""
    executor = _executor("gdelt_doc",
                         lambda item: gdelt_doc_to_market_event(
                             item, source_id="gdelt_doc"),
                         state_root=state_root)
    record = {"DATEADDED": "20261208T143000Z", "SOURCEURL": "https://example.com/a",
              "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"}
    events = executor.fetch_page({"item": record}).events
    assert events[0].source_id == "gdelt_doc"   # converter parameterized


def test_converter_output_identity_mismatch_refused(state_root) -> None:
    """A converter still emitting the SIM identity cannot pass the real
    gdelt_doc executor's gate — the whole batch is refused."""
    class _StubEvent:
        source_id = "gdelt_sim"

    executor = _executor("gdelt_doc", lambda item: _StubEvent(),
                         state_root=state_root)
    record = {"DATEADDED": "20261208T143000Z", "SOURCEURL": "https://example.com/a",
              "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"}
    with pytest.raises(Exception, match="SOURCE_IDENTITY_MISMATCH"):
        executor.fetch_page({"item": record})


def test_rate_gate_refuses_early_poll(state_root) -> None:
    executor = _executor("fed_press", fed_press_to_market_event,
                         rate=SourceRateGate(min_interval_s=60, daily_cap=100),
                         state_root=state_root)
    first = executor.fetch_page({"item": FED_ITEM})
    assert first.stats.requests_spent == 1
    with pytest.raises(Exception, match="RATE_LIMIT_EXCEEDED"):
        executor.fetch_page({"item": FED_ITEM})   # same instant: too early


def test_daily_budget_exhausted_before_wire(state_root) -> None:
    ledger = SourceFetchLedger(state_root)
    ledger.bump(BASE.date(), "fed_press", 100)
    executor = _executor("fed_press", fed_press_to_market_event,
                         rate=SourceRateGate(0, 100), ledger=ledger)
    with pytest.raises(Exception, match="DAILY_BUDGET_EXHAUSTED"):
        executor.fetch_page({"item": FED_ITEM})


def test_converter_failure_isolated_per_item(state_root) -> None:
    calls = {"n": 0}

    def flaky_convert(item):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("bad item")
        return fed_press_to_market_event(item)

    class _MultiFetch:
        def __call__(self, params):
            return [FED_ITEM, {"bad": True}, FED_ITEM]

    executor = SourceExecutor(
        "fed_press", activation_identity="owner-auth",
        fetch=_MultiFetch(), convert=flaky_convert,
        rate=SourceRateGate(0, 100), clock=lambda: BASE,
        ledger=SourceFetchLedger(state_root), sleep=lambda s: None)
    result = executor.fetch_page({})
    assert len(result.events) == 2
    assert result.stats.conversion_refused == 1
    assert result.stats.requests_spent == 1


def test_ledger_shared_across_instances_and_corrupt_fails_closed(
        state_root) -> None:
    ledger_a = SourceFetchLedger(state_root)
    ledger_a.bump(BASE.date(), "fed_press", 2)
    ledger_b = SourceFetchLedger(state_root)
    assert ledger_b.count(BASE.date(), "fed_press") == 2
    path = state_root.resolve("sources/ledger.json")
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(Exception, match="LEDGER_CORRUPT"):
        SourceFetchLedger(state_root)


def test_registry_blocks_unauthorized_sources(state_root) -> None:
    executors = build_executors(state_root, authorizations={
        "fed_press": "owner-auth", "gdelt_doc": "owner-auth",
        "edgar": "owner-auth",
    })
    assert set(executors) == {"fed_press", "gdelt_doc", "edgar",
                              "bls_bd", "bea_api", "alpaca_news"}
    for blocked in ("bls_bd", "bea_api", "alpaca_news"):
        assert isinstance(executors[blocked], BlockedSource)
        with pytest.raises(Exception, match="SOURCE_NOT_AUTHORIZED"):
            executors[blocked].fetch_page({})


def test_fed_item_converts_with_fed_only_llm_scope(state_root) -> None:
    executor = _executor("fed_press", fed_press_to_market_event,
                         state_root=state_root)
    result = executor.fetch_page({"item": FED_ITEM})
    event = result.events[0]
    assert event.source_id == "fed_press"
    assert event.llm_transmission_allowed is True   # Fed-only LLM scope
    assert event.license_scope == "PUBLIC_DOMAIN"


def test_edgar_uses_acceptance_datetime(state_root) -> None:
    filing = {"acceptanceDateTime": "2026-12-08T14:30:00Z",
              "form": "8-K", "cik": "1234567",
              "accessionNumber": "0001234567-26-000001",
              "companyNameLong": "ACME Corp"}
    executor = _executor("edgar", edgar_filing_to_market_event,
                         state_root=state_root)
    result = executor.fetch_page({"item": filing})
    event = result.events[0]
    assert event.source_id == "edgar"
    assert event.actual_available_at.value is not None
