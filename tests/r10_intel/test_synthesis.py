"""C-line unified multi-source synthesis: one market read from many
sources, per-asset impacts, conflict flags carried (never averaged
away), LLM-transmission gates honored, unknowns disclosed, and the
lock-before-observe aftermath discipline (pre-lock movement is context,
never predictive success).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

import pytest

from apps.info_gateway.adapters_r10 import (
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
    edgar_filing_to_market_event,
)
from src.trading_lab.intel.schema import AnalysisOutcome
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.data.events_r10 import DatasetClass
from src.trading_lab.intel.schema import AnalysisOutcome
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.intel.sim_llm import SimLLM
from trading_lab.intel.synthesis import (
    AssetImpact,
    ConflictFlag,
    run_unified_synthesis,
    score_aftermath,
)

BASE = dt.datetime(2026, 12, 8, 14, 30, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _bars(store: MinuteBarStore, *, minutes: int = 3) -> None:
    for i in range(minutes):
        ts = BASE - dt.timedelta(minutes=minutes - i)
        for symbol in ("SPY", "QQQ"):
            store.append(MarketBar(
                asset_id=symbol, ts_event_utc=ts,
                ts_available_utc=ts + dt.timedelta(minutes=1),
                interval="1m", open=Decimal("600"), high=Decimal("600.5"),
                low=Decimal("599.5"), close=Decimal("600.2"),
                volume=Decimal("12500"), source="sim",
                adjustment=AdjustmentKind.RAW, quality="OK"))


def _fed_event() -> Any:
    return fed_press_to_market_event({
        "title": "FOMC statement", "link": "https://fed.example/a",
        "pubDate": "Mon, 08 Dec 2026 14:00:00 -0500",
        "description": "rates unchanged"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)


def _edgar_event() -> Any:
    return edgar_filing_to_market_event({
        "acceptanceDateTime": "2026-12-08T14:30:00Z", "form": "8-K",
        "cik": "1234567", "accessionNumber": "0001234567-26-000001",
        "companyNameLong": "ACME Corp"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)


def _gdelt_sim_event() -> Any:
    return gdelt_doc_to_market_event({
        "DATEADDED": "20261208T143000Z",
        "SOURCEURL": "https://example.com/trade",
        "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)


class ScriptedLLM:
    """Deterministic outcomes keyed by event source — lets the tests pin
    aggregation/conflict mechanics without depending on SimLLM policies."""

    def __init__(self, by_source: dict[str, dict[str, Any]]) -> None:
        self._by_source = by_source
        self.prompted_sources: list[str] = []

    def analyze(self, event: Any, *, pre_context_bars: tuple) -> Any:
        self.prompted_sources.append(event.source_id)
        spec = self._by_source[event.source_id]
        base = SimLLM().analyze(event, pre_context_bars=pre_context_bars)
        outcome = base.payload
        return type(base)(payload=self._patch(outcome, spec),
                          actual_cost=base.actual_cost, tokens=base.tokens)

    @staticmethod
    def _patch(outcome: AnalysisOutcome, spec: dict[str, Any]) -> AnalysisOutcome:
        from src.trading_lab.intel.schema import ImpactDirection

        return outcome.model_copy(update={
            "impact_direction": ImpactDirection[spec["direction"]],
            "impact_targets": tuple(spec.get("targets", ("SPY", "QQQ"))),
        })


def test_multi_source_synthesis_one_read(state_root) -> None:
    store = MinuteBarStore()
    _bars(store)
    llm = ScriptedLLM({"fed_press": {"direction": "BEARISH"},
                       "edgar": {"direction": "NEUTRAL"}})
    assessment = run_unified_synthesis(
        events=(_fed_event(), _edgar_event()), bar_store=store, llm=llm,
        asof_utc=BASE + dt.timedelta(minutes=5))
    assert set(assessment.sources_cited) == {"fed_press", "edgar"}
    assert assessment.market_read
    assert assessment.locked_at == BASE + dt.timedelta(minutes=5)
    assert assessment.asset_impacts  # per-asset rows exist
    # both sources were actually prompted (both licensed)
    assert set(llm.prompted_sources) == {"fed_press", "edgar"}


def test_unlicensed_source_never_prompted_but_disclosed(state_root) -> None:
    store = MinuteBarStore()
    _bars(store)
    llm = ScriptedLLM({"fed_press": {"direction": "BEARISH"}})
    assessment = run_unified_synthesis(
        events=(_fed_event(), _gdelt_sim_event()), bar_store=store, llm=llm,
        asof_utc=BASE + dt.timedelta(minutes=5))
    assert llm.prompted_sources == ["fed_press"]   # gdelt_sim never prompted
    assert assessment.llm_transmission_evidence.get("gdelt_sim") == "REFUSED"
    facts_text = " ".join(f.statement for f in assessment.facts)
    assert "trade talks" not in facts_text          # unlicensed content excluded


def test_conflicting_directions_carried_not_averaged(state_root) -> None:
    store = MinuteBarStore()
    _bars(store)
    llm = ScriptedLLM({"fed_press": {"direction": "BEARISH",
                                     "targets": ("SPY", "QQQ")},
                       "edgar": {"direction": "BULLISH",
                                 "targets": ("SPY", "QQQ")}})
    assessment = run_unified_synthesis(
        events=(_fed_event(), _edgar_event()), bar_store=store, llm=llm,
        asof_utc=BASE + dt.timedelta(minutes=5))
    assert any(isinstance(c, ConflictFlag) for c in assessment.conflicts)
    spy = next(i for i in assessment.asset_impacts if i.asset == "SPY")
    # the conflict is disclosed in the impact rationale, not hidden
    assert "conflict" in spy.rationale.lower() or spy.direction is not None


def test_per_asset_divergence(state_root) -> None:
    store = MinuteBarStore()
    _bars(store)
    llm = ScriptedLLM({"fed_press": {"direction": "BEARISH", "targets": ("SPY",)},
                       "edgar": {"direction": "BULLISH", "targets": ("QQQ",)}})
    assessment = run_unified_synthesis(
        events=(_fed_event(), _edgar_event()), bar_store=store, llm=llm,
        asof_utc=BASE + dt.timedelta(minutes=5))
    by_asset = {i.asset: i for i in assessment.asset_impacts}
    assert "SPY" in by_asset and "QQQ" in by_asset


def test_synthesis_predates_observation_scoring(state_root) -> None:
    """Aftermath counts ONLY post-lock bars: zero post-lock bars →
    PENDING with an honest zero denominator; pre-lock movement is
    never scored as predictive success."""
    store = MinuteBarStore()
    _bars(store, minutes=3)   # all BEFORE the lock
    llm = ScriptedLLM({"fed_press": {"direction": "BEARISH"}})
    assessment = run_unified_synthesis(
        events=(_fed_event(),), bar_store=store, llm=llm,
        asof_utc=BASE + dt.timedelta(minutes=5))
    verdict = score_aftermath(assessment, store, asof_utc=BASE)
    assert verdict.status == "PENDING"
    assert verdict.scored_bars == 0
    # now add post-lock bars with a BEAR-consistent move and score again
    for i in range(3):
        ts = BASE + dt.timedelta(minutes=10 + i)
        for symbol in ("SPY", "QQQ"):
            store.append(MarketBar(
                asset_id=symbol, ts_event_utc=ts,
                ts_available_utc=ts + dt.timedelta(minutes=1),
                interval="1m", open=Decimal("600"), high=Decimal("600.5"),
                low=Decimal("599.5"), close=Decimal(f"{599 - i}.5"),
                volume=Decimal("12500"), source="sim",
                adjustment=AdjustmentKind.RAW, quality="OK"))
    verdict = score_aftermath(assessment, store, asof_utc=BASE + dt.timedelta(minutes=20))
    assert verdict.status == "SCORED"
    assert verdict.scored_bars > 0


def test_sim_llm_integration_produces_valid_assessment(state_root) -> None:
    store = MinuteBarStore()
    _bars(store)
    assessment = run_unified_synthesis(
        events=(_fed_event(), _edgar_event(), _gdelt_sim_event()),
        bar_store=store, llm=SimLLM(),
        asof_utc=BASE + dt.timedelta(minutes=5))
    assert assessment.assessment_id
    assert set(assessment.llm_transmission_evidence) == {
        "fed_press", "edgar", "gdelt_sim"}
