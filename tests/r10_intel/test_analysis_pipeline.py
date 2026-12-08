"""C线 C2: analysis pipeline with the transmission gate IN the call path.

The verdict runs before any simulated LLM invocation (the task-book
requirement: not merely a standalone test tool); refused events book NO
budget row; budget exhaustion is recorded, never silent; the LLM only
ever sees bars whose minute closed at/before the event's actual
availability (no lookahead inside the analysis itself).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from apps.market_gateway.sim_stream import ScriptedEventStream
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.events_r10 import InfoSourceActivation
from trading_lab.intel.activations import SLICE_SCOPE, build_slice_activation
from trading_lab.intel.analyze import run_event_analysis
from trading_lab.intel.schema import SIMULATION_LABEL
from trading_lab.intel.sim_budget import SimBudgetCaps, SimBudgetLedger
from trading_lab.intel.sim_llm import SimLLM

NOW = dt.datetime(2026, 12, 4, 14, 40, 0, tzinfo=dt.timezone.utc)


def _now_fn() -> dt.datetime:
    return NOW


def _budget(tmp_path, *, max_calls: int = 10) -> SimBudgetLedger:
    return SimBudgetLedger(tmp_path / "sim.jsonl",
                           SimBudgetCaps(total_usd=Decimal("1.00"), max_calls=max_calls))


def _recording_llm():
    class RecordingSimLLM(SimLLM):
        def __init__(self) -> None:
            super().__init__()
            self.seen_bars: tuple[MarketBar, ...] | None = None

        def analyze(self, event, *, pre_context_bars):   # type: ignore[override]
            self.seen_bars = tuple(pre_context_bars)
            return super().analyze(event, pre_context_bars=pre_context_bars)

    return RecordingSimLLM()


def _mixed_context() -> tuple[MarketBar, ...]:
    """Two pre-event bars (close at/before the Fed event's availability
    BASE+2:02... their closes are 14:31/14:32) and one post-event bar
    (closes 14:33) that must never reach the LLM."""
    stream = ScriptedEventStream.default_spy_qqq()
    spy = [b for b in stream.bars if b.asset_id == "SPY"]
    fed = next(e for e in stream.events if e.event_id == "fed-0001")
    pre = [b for b in spy if b.ts_event_utc + dt.timedelta(minutes=1)
           <= fed.actual_available_at.value]
    post = [b for b in spy if b.ts_event_utc + dt.timedelta(minutes=1)
            > fed.actual_available_at.value]
    assert len(pre) >= 1 and len(post) >= 1
    return tuple(pre + post)


class TestGatedPipeline:
    def test_allowed_event_produces_record_with_sim_label_and_budget_row(self, tmp_path):
        stream = ScriptedEventStream.default_spy_qqq()
        fed = next(e for e in stream.events if e.event_id == "fed-0001")
        budget = _budget(tmp_path)
        llm = _recording_llm()
        outcome = run_event_analysis(
            fed, build_slice_activation("fed_press"), scope=SLICE_SCOPE,
            budget=budget, llm=llm, pre_context_bars=(), now_fn=_now_fn)
        assert outcome.refusal_kind == ""
        assert outcome.record is not None
        assert outcome.record.simulation_label == SIMULATION_LABEL
        assert outcome.record.budget_row_id == 1
        assert outcome.record.analysis_generated_at == NOW
        assert outcome.record.facts[0].evidence_ref == "fed-0001"
        assert len(budget.rows()) == 1
        assert budget.rows()[0]["state"] == "COMMITTED"

    def test_unauthorized_event_refused_before_any_llm_or_budget_write(self, tmp_path):
        stream = ScriptedEventStream.default_spy_qqq()
        geo = next(e for e in stream.events if e.event_id == "geo-0001")
        budget = _budget(tmp_path)
        llm = _recording_llm()
        outcome = run_event_analysis(
            geo, build_slice_activation("gdelt_sim"), scope=SLICE_SCOPE,
            budget=budget, llm=llm, pre_context_bars=(), now_fn=_now_fn)
        assert outcome.record is None
        assert outcome.refusal_kind == "TRANSMISSION_REFUSED"
        assert outcome.verdict.allowed is False
        assert outcome.verdict.reasons   # audited reasons present
        assert budget.rows() == ()       # no money moved
        assert llm.seen_bars is None     # no LLM invocation

    def test_budget_exhaustion_recorded_not_silent(self, tmp_path):
        stream = ScriptedEventStream.default_spy_qqq()
        fed = next(e for e in stream.events if e.event_id == "fed-0001")
        second = next(e for e in stream.events if e.event_id == "geo-0001")
        # make the second event pass the transmission gate via a fed-shaped
        # override is impossible (source mismatch), so exhaust on the budget
        # with a second fed-scope event built from the fed event itself
        revised_second = second.model_copy(update={
            "event_id": "fed-0002", "source_id": "fed_press",
            "llm_transmission_allowed": True,
            "category": next(c for c in type(second.category) if str(c.value) == "MACRO"),
            "dedup_group_id": "g-fed-0002",
        })
        budget = _budget(tmp_path, max_calls=1)
        llm = SimLLM()
        activation = build_slice_activation("fed_press")
        first = run_event_analysis(fed, activation, scope=SLICE_SCOPE,
                                   budget=budget, llm=llm, pre_context_bars=(),
                                   now_fn=_now_fn)
        assert first.record is not None
        second_outcome = run_event_analysis(
            revised_second, activation, scope=SLICE_SCOPE,
            budget=budget, llm=llm, pre_context_bars=(), now_fn=_now_fn)
        assert second_outcome.record is None
        assert second_outcome.refusal_kind == "BUDGET_EXCEEDED"

    def test_pre_context_excludes_post_event_bars(self, tmp_path):
        stream = ScriptedEventStream.default_spy_qqq()
        fed = next(e for e in stream.events if e.event_id == "fed-0001")
        llm = _recording_llm()
        outcome = run_event_analysis(
            fed, build_slice_activation("fed_press"), scope=SLICE_SCOPE,
            budget=_budget(tmp_path), llm=llm,
            pre_context_bars=_mixed_context(), now_fn=_now_fn)
        assert outcome.record is not None
        assert llm.seen_bars is not None
        fed_available = fed.actual_available_at.value
        assert all(b.ts_event_utc + dt.timedelta(minutes=1) <= fed_available
                   for b in llm.seen_bars)
        assert llm.seen_bars   # context was not emptied either

    def test_pre_context_gates_on_actual_availability(self, tmp_path):
        """A bar that closed before the event but was DELIVERED after it
        must not reach the LLM (availability gates knowability)."""
        stream = ScriptedEventStream.default_spy_qqq()
        fed = next(e for e in stream.events if e.event_id == "fed-0001")
        delayed = MarketBar(
            asset_id="SPY", ts_event_utc=dt.datetime(2026, 12, 4, 14, 30,
                                                     tzinfo=dt.timezone.utc),
            ts_available_utc=dt.datetime(2026, 12, 4, 14, 40,
                                         tzinfo=dt.timezone.utc),
            interval="1m", open=Decimal("600.00"), high=Decimal("600.50"),
            low=Decimal("599.75"), close=Decimal("600.25"),
            volume=Decimal("100"), source="alpaca_iex_sim",
            adjustment=AdjustmentKind.RAW, quality="OK")
        llm = _recording_llm()
        outcome = run_event_analysis(
            fed, build_slice_activation("fed_press"), scope=SLICE_SCOPE,
            budget=_budget(tmp_path), llm=llm,
            pre_context_bars=(delayed,), now_fn=_now_fn)
        assert outcome.record is not None
        assert llm.seen_bars == ()   # delivered after the event: excluded

    def test_naive_now_fn_fails_loudly(self, tmp_path):
        """Replacement must go through the validating constructor, not
        model_copy: a naive-datetime now_fn raises instead of writing a
        naive analysis_generated_at into a frozen contract."""
        stream = ScriptedEventStream.default_spy_qqq()
        fed = next(e for e in stream.events if e.event_id == "fed-0001")
        import pytest
        budget = _budget(tmp_path)
        with pytest.raises(Exception):
            run_event_analysis(
                fed, build_slice_activation("fed_press"), scope=SLICE_SCOPE,
                budget=budget, llm=SimLLM(), pre_context_bars=(),
                now_fn=lambda: dt.datetime.now())   # naive
        assert len(budget.rows()) == 1   # reserved row stays PENDING, never silently committed
