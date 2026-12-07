"""Deterministic offline sim-LLM (C线).

A STAND-IN for a real LLM: pure function of (event, pre-event bars), no
network, no tokens, no cost. Its direction output is a DOCUMENTED
fixture assumption — never a claim about real model behavior, real
markets or forward effectiveness:

- MONETARY from an OFFICIAL_PRIMARY source → assumed tightening
  surprise → BEARISH for equity risk assets, confidence 0.40;
- everything else → UNCERTAIN, confidence <= 0.25.

Facts cite ONLY the event id and pre-event bar keys (the pipeline
guarantees those bars closed at/before the event's actual availability —
no lookahead inside the analysis).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trading_lab.contracts.events import MarketBar
from trading_lab.data.events_r10 import EventCategory, MarketEvent
from trading_lab.data.bars_r10 import bar_key_of
from trading_lab.intel.schema import (
    AnalysisFact,
    AnalysisOutcome,
    EvidenceGrade,
    EvidenceKind,
    ImpactDirection,
    ImpactHorizon,
    RunMode,
    SIMULATION_LABEL,
)

__all__ = ["SimLLM", "SimLLMResponse"]


@dataclass(frozen=True)
class SimLLMResponse:
    payload: AnalysisOutcome
    actual_cost: Decimal
    tokens: tuple[int, int]


def _observed_bar_facts(pre_context_bars: tuple[MarketBar, ...]) -> tuple[AnalysisFact, ...]:
    latest_per_asset: dict[str, MarketBar] = {}
    for bar in pre_context_bars:   # delivery order: later overwrites
        latest_per_asset[bar.asset_id] = bar
    return tuple(
        AnalysisFact(
            statement=f"{bar.asset_id} last admitted 1m bar closed at "
                      f"{bar.close} ({bar.ts_event_utc.isoformat()})",
            kind=EvidenceKind.OBSERVED_BAR,
            evidence_ref=bar_key_of(bar),
        )
        for bar in latest_per_asset.values()
    )


class SimLLM:
    """The deterministic stand-in model. Offline; cost figures are
    simulated bookkeeping, not money."""

    MODEL = "sim-llm-v0"
    EST_COST = Decimal("0.0010")
    ACTUAL_COST = Decimal("0.0008")
    TOKENS = (118, 42)

    def analyze(self, event: MarketEvent, *,
                pre_context_bars: tuple[MarketBar, ...]) -> SimLLMResponse:
        facts = (
            AnalysisFact(
                statement=f"Event {event.event_id} published by "
                          f"{event.source_id} (credibility {event.credibility})",
                kind=EvidenceKind.OBSERVED_EVENT,
                evidence_ref=event.event_id,
            ),
            *_observed_bar_facts(pre_context_bars),
        )
        if (event.category is EventCategory.MONETARY
                and event.credibility == "OFFICIAL_PRIMARY"):
            direction, confidence = ImpactDirection.BEARISH, 0.40
            inference = ("Sim assumption: tightening surprise reprices "
                         "short-term rate expectations lower for equities")
            unknowns = ("Actual statement wording", "Term premium response")
        else:
            direction, confidence = ImpactDirection.UNCERTAIN, 0.20
            inference = ("Sim assumption: machine-coded metadata carries "
                         "no reliable direction signal")
            unknowns = ("Underlying primary reporting", "Direction signal")
        payload = AnalysisOutcome(
            analysis_id=f"an-{event.event_id}",
            event_id=event.event_id,
            category=event.category,
            facts=facts,
            inferences=(inference,),
            rationale="Deterministic sim-LLM template; direction is a "
                      "declared fixture assumption, not a market claim.",
            impact_direction=direction,
            impact_targets=event.entities_assets or (),
            impact_horizon=ImpactHorizon.INTRADAY,
            confidence=confidence,
            contradicting_evidence=(),
            unknowns=unknowns,
            aftermath_horizon_minutes=30,
            analysis_generated_at=event.actual_available_at.value,
            # truthful source class derived from the event (the fixture
            # is SIM_SYNTHETIC — never LIVE_FORWARD; round-3 P0-2)
            dataset_class=event.dataset_class,
            run_mode=RunMode.OFFLINE_SIMULATION,
            evidence_grade=EvidenceGrade.SIM_DOCUMENTED,
            simulation_label=SIMULATION_LABEL,
            verdict_reasons=(),
            budget_row_id=0,   # stamped by the pipeline after reservation
        )
        return SimLLMResponse(payload=payload, actual_cost=self.ACTUAL_COST,
                              tokens=self.TOKENS)
