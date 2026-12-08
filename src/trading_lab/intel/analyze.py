"""Gated analysis pipeline (C线 C2).

The transmission verdict runs INSIDE the call path — immediately before
any simulated LLM invocation and any budget reservation (the task-book
requirement: the check is not a standalone test tool). Refused events
move no money and invoke no model; budget exhaustion is recorded as a
refusal outcome, never silently skipped. The LLM's context is re-filtered
here (defense in depth): only bars whose minute closed at/before the
event's actual availability reach the model.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import bar_close_utc
from trading_lab.data.events_r10 import (
    InfoSourceActivation,
    MarketEvent,
    llm_transmission_verdict,
)
from trading_lab.intel.schema import AnalysisOutcome
from trading_lab.intel.sim_budget import SimBudgetExceeded, SimBudgetLedger
from trading_lab.intel.sim_llm import SimLLM

__all__ = ["PipelineOutcome", "run_event_analysis"]


@dataclass(frozen=True)
class PipelineOutcome:
    event_id: str
    verdict: object                  # TransmissionVerdict (kept untyped to avoid a cycle)
    record: AnalysisOutcome | None   # None ⇔ refusal; reasons always populated
    refusal_kind: str                # "" | TRANSMISSION_REFUSED | BUDGET_EXCEEDED


def run_event_analysis(
    event: MarketEvent,
    activation: InfoSourceActivation,
    *,
    scope: frozenset[tuple[str, str]],
    budget: SimBudgetLedger,
    llm: SimLLM,
    pre_context_bars: tuple[MarketBar, ...],
    now_fn,
) -> PipelineOutcome:
    verdict = llm_transmission_verdict(event, activation, scope=scope)
    if not verdict.allowed:
        return PipelineOutcome(event_id=event.event_id, verdict=verdict,
                               record=None, refusal_kind="TRANSMISSION_REFUSED")
    try:
        row_id = budget.reserve(model=llm.MODEL, est_cost=llm.EST_COST)
    except SimBudgetExceeded:
        return PipelineOutcome(event_id=event.event_id, verdict=verdict,
                               record=None, refusal_kind="BUDGET_EXCEEDED")
    available_at = event.actual_available_at.value
    context = tuple(
        bar for bar in pre_context_bars
        # both the minute close AND the actual delivery must precede the
        # event's availability — availability gates knowability
        if bar_close_utc(bar) <= available_at
        and bar.ts_available_utc <= available_at)
    response = llm.analyze(event, pre_context_bars=context)
    budget.commit_actual(row_id, actual_cost=response.actual_cost,
                         tokens=response.tokens)
    # reconstruct through the VALIDATING constructor — model_copy would
    # bypass the frozen contract's validators (naive datetimes, labels)
    record = AnalysisOutcome(**{
        **response.payload.model_dump(),
        "budget_row_id": row_id,
        "analysis_generated_at": now_fn(),
        "verdict_reasons": verdict.reasons,
    })
    return PipelineOutcome(event_id=event.event_id, verdict=verdict,
                           record=record, refusal_kind="")
