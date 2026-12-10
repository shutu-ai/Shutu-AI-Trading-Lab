"""C4 real-data consumption (2026-12-10, R11 directive): the fused
synthesis must actually CONSUME the macro structured facts (BLS/BEA)
and fundamentals the runtime already collects and persists — found
live: both were saved to disk yet never reached the LLM context. The
injection is bounded (per-series latest row only), provenance-tagged,
honest about absence, and strictly optional (no context → no kwarg →
existing stubs unaffected)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.r10_runtime.fused_synthesis import (
    _TextEnriched,
    load_market_context,
)
from src.trading_lab.intel.real_llm_adapter import RealLLMAnalyzer
from src.trading_lab.intel.synthesis import run_unified_synthesis
from trading_lab.data.bars_r10 import MinuteBarStore

UTC = dt.timezone.utc


class _CompleteClient:
    """Records the prompt the analyzer builds; returns a parseable no-op."""

    model = "test-model"
    spent_usd = 0.0

    def __init__(self) -> None:
        self.prompts: list[dict[str, Any]] = []

    def complete(self, prompt: dict[str, Any]) -> str:
        self.prompts.append(prompt)
        return json.dumps({
            "analysis_id": "test-analysis-1", "rationale": "no signal",
            "facts": [], "inferences": [], "contradicting_evidence": [],
            "unknowns": [], "impact_targets": ["SPY"],
            "impact_direction": "NEUTRAL", "impact_horizon": "DAYS",
            "confidence": 0.3, "notes": "",
        })


def test_real_llm_prompt_carries_market_context() -> None:
    client = _CompleteClient()
    analyzer = RealLLMAnalyzer(client, licensed_sources=frozenset(
        {"fed_press"}))
    context = {"macro_facts": [{"source": "bea_api",
                                "series": "nominal_gdp"}]}
    analyzer.analyze(_licensed_event(), pre_context_bars=(),
                     market_context=context)
    assert client.prompts, "analyzer never called the client"
    assert client.prompts[0].get("market_context") == context


def test_real_llm_prompt_omits_empty_context() -> None:
    client = _CompleteClient()
    analyzer = RealLLMAnalyzer(client, licensed_sources=frozenset(
        {"fed_press"}))
    analyzer.analyze(_licensed_event(), pre_context_bars=())
    assert "market_context" not in client.prompts[0]





class _RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def analyze(self, event, *, pre_context_bars, **kwargs):
        self.calls.append({"event": event, "kwargs": kwargs})
        return SimpleNamespace(payload=SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="NEUTRAL"),
            confidence=0.4, event_id=event.event_id))


def _licensed_event(event_id: str = "fed_press-1") -> SimpleNamespace:
    published = dt.datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    return SimpleNamespace(
        event_id=event_id, source_id="fed_press",
        source_url="https://www.federalreserve.gov/newsevents/x.htm",
        llm_transmission_allowed=True,
        published_at=SimpleNamespace(value=published),
        actual_available_at=SimpleNamespace(value=published),
        content_fingerprint="fp-" + event_id,
        category=SimpleNamespace(value="MONETARY"),
        credibility="OFFICIAL_PRIMARY",
        license_scope="public_release",
        dataset_class="macro_release",
        entities_assets=[SimpleNamespace(value="SPY")],
        entities_countries=["US"])


def test_unified_synthesis_passes_market_context() -> None:
    llm = _RecordingLLM()
    context = {"macro_facts": [{"source": "bea_api",
                                "series": "nominal_gdp"}]}
    run_unified_synthesis(
        events=[_licensed_event()], bar_store=MinuteBarStore(), llm=llm,
        asof_utc=dt.datetime(2026, 12, 9, 16, 0, tzinfo=UTC),
        market_context=context)
    assert llm.calls, "synthesis never called the llm"
    assert llm.calls[0]["kwargs"].get("market_context") == context


def test_unified_synthesis_omits_kwarg_without_context() -> None:
    llm = _RecordingLLM()
    run_unified_synthesis(
        events=[_licensed_event()], bar_store=MinuteBarStore(), llm=llm,
        asof_utc=dt.datetime(2026, 12, 9, 16, 0, tzinfo=UTC))
    assert "market_context" not in llm.calls[0]["kwargs"]


def test_text_enriched_forwards_market_context() -> None:
    inner = _RecordingLLM()
    enriched = _TextEnriched(inner, {"k": "v"})
    enriched.analyze(_licensed_event(), pre_context_bars=(),
                     market_context={"macro_facts": []})
    assert inner.calls[0]["kwargs"].get("market_context") == {
        "macro_facts": []}


def test_load_market_context_bounded_latest_row_only(
        tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True)
    series_doc = {
        "rows": [{"TimePeriod": f"2025Q{i}", "DataValue": str(i * 100),
                  "METRIC_NAME": "Current Dollars"} for i in range(1, 6)],
        "retrieved_utc": "2026-12-09T16:27:36+00:00",
        "pit_restriction": "CURRENT_VINTAGE_ONLY",
        "source_id": "bea_api", "series_label": "nominal_gdp",
    }
    (runtime_dir / "macro_latest.json").write_text(json.dumps({
        "bea_api": {"nominal_gdp": series_doc,
                    "real_gdp": dict(series_doc, series_label="real_gdp")},
    }), encoding="utf-8")
    context = load_market_context(tmp_path)
    assert context is not None
    macro = context["macro_facts"]
    assert len(macro) == 2
    for entry in macro:
        assert entry["latest_period"] == "2025Q5"   # latest row ONLY
        assert entry["pit_restriction"] == "CURRENT_VINTAGE_ONLY"
        assert entry["retrieved_utc"] == "2026-12-09T16:27:36+00:00"
    assert "fundamentals" in context["absent"]   # honest absence


def test_load_market_context_caps_series_entries(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True)
    series_doc = {"rows": [{"TimePeriod": "2026Q3", "DataValue": "1"}],
                  "retrieved_utc": "2026-12-09T16:27:36+00:00",
                  "pit_restriction": "CURRENT_VINTAGE_ONLY",
                  "source_id": "bea_api", "series_label": "s"}
    (runtime_dir / "macro_latest.json").write_text(json.dumps({
        "bea_api": {f"series_{i:02d}": dict(series_doc,
                                            series_label=f"series_{i:02d}")
                    for i in range(30)},
    }), encoding="utf-8")
    context = load_market_context(tmp_path)
    assert context is not None
    assert len(context["macro_facts"]) <= 12   # bounded batches discipline


def test_load_market_context_none_without_files(tmp_path: Path) -> None:
    assert load_market_context(tmp_path) is None


def test_load_market_context_none_on_unreadable_doc(
        tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "macro_latest.json").write_text("{broken", encoding="utf-8")
    assert load_market_context(tmp_path) is None
