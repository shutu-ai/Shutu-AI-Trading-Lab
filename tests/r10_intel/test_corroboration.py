"""C线: market cross-validation + honest aftermath tracking.

Correlation language only (never causation, per non-goals §11); zero-
denominator windows are INCONCLUSIVE with real_move=None, and a window
that the sim bars don't yet cover reports window_complete=False — the
aftermath stays PENDING instead of being fabricated.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from apps.market_gateway.sim_stream import ScriptedEventStream
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.intel.corroboration import (
    Agreement,
    cross_validate,
    realized_direction_of,
    track_aftermath,
)
from trading_lab.intel.schema import (
    AnalysisFact,
    AnalysisOutcome,
    DatasetClass,
    EvidenceGrade,
    EvidenceKind,
    EventCategory,
    ImpactDirection,
    ImpactHorizon,
    RunMode,
    SIMULATION_LABEL,
)

BASE = dt.datetime(2026, 12, 4, 14, 33, 0, tzinfo=dt.timezone.utc)


def _fact() -> AnalysisFact:
    return AnalysisFact(statement="fed event", kind=EvidenceKind.OBSERVED_EVENT,
                        evidence_ref="fed-0001")


def _analysis(direction: ImpactDirection) -> AnalysisOutcome:
    return AnalysisOutcome(
        analysis_id="an-fed-0001", event_id="fed-0001",
        category=EventCategory.MONETARY,
        facts=(_fact(),), inferences=(), rationale="sim",
        impact_direction=direction, impact_targets=("SPY",),
        impact_horizon=ImpactHorizon.INTRADAY, confidence=0.4,
        contradicting_evidence=(), unknowns=(), aftermath_horizon_minutes=30,
        analysis_generated_at=BASE, dataset_class=DatasetClass.SIM_SYNTHETIC,
        run_mode=RunMode.OFFLINE_SIMULATION,
        evidence_grade=EvidenceGrade.SIM_DOCUMENTED,
        simulation_label=SIMULATION_LABEL, verdict_reasons=(), budget_row_id=1,
    )


def _bar(minute: int, close: Decimal, *, asset: str = "SPY") -> MarketBar:
    ts = BASE + dt.timedelta(minutes=minute)
    return MarketBar(
        asset_id=asset, ts_event_utc=ts,
        ts_available_utc=ts + dt.timedelta(minutes=1), interval="1m",
        open=Decimal("600.00"), high=Decimal("601.00"), low=Decimal("599.00"),
        close=close, volume=Decimal("100"), source="alpaca_iex_sim",
        adjustment=AdjustmentKind.RAW, quality="OK")


class TestRealizedDirection:
    def test_up_moves_are_bullish(self):
        bars = (_bar(0, Decimal("600.25")), _bar(1, Decimal("600.75")))
        assert realized_direction_of(bars, baseline_close=Decimal("600.00")) is ImpactDirection.BULLISH

    def test_down_moves_are_bearish(self):
        bars = (_bar(0, Decimal("599.50")),)
        assert realized_direction_of(bars, baseline_close=Decimal("600.00")) is ImpactDirection.BEARISH

    def test_flat_moves_are_neutral(self):
        bars = (_bar(0, Decimal("600.00")),)
        assert realized_direction_of(bars, baseline_close=Decimal("600.00")) is ImpactDirection.NEUTRAL


class TestCrossValidation:
    def test_bullish_prediction_with_up_moves_agrees(self):
        record = cross_validate(_analysis(ImpactDirection.BULLISH),
                                (_bar(0, Decimal("600.50")),),
                                baseline_close=Decimal("600.00"))
        assert record.agreement is Agreement.AGREE
        assert record.predicted is ImpactDirection.BULLISH

    def test_bullish_prediction_with_down_moves_contradicts(self):
        record = cross_validate(_analysis(ImpactDirection.BULLISH),
                                (_bar(0, Decimal("599.00")),),
                                baseline_close=Decimal("600.00"))
        assert record.agreement is Agreement.CONTRADICT

    def test_uncertain_prediction_is_inconclusive(self):
        record = cross_validate(_analysis(ImpactDirection.UNCERTAIN),
                                (_bar(0, Decimal("600.50")),),
                                baseline_close=Decimal("600.00"))
        assert record.agreement is Agreement.INCONCLUSIVE

    def test_zero_denominator_is_inconclusive(self):
        record = cross_validate(_analysis(ImpactDirection.BULLISH), (),
                                baseline_close=Decimal("600.00"))
        assert record.agreement is Agreement.INCONCLUSIVE

    def test_note_uses_correlation_language(self):
        record = cross_validate(_analysis(ImpactDirection.BULLISH),
                                (_bar(0, Decimal("600.50")),),
                                baseline_close=Decimal("600.00"))
        lowered = record.note.lower()
        assert "correlation" in lowered
        # the note must not CLAIM causation — only reference it in the
        # disclaimer
        for claim in ("causes", "caused by", "due to", "because of"):
            assert claim not in lowered

    def test_cross_validate_bounds_window_to_horizon(self):
        """window_minutes must describe the data actually used: a bar
        closing beyond the horizon never moves the realized direction."""
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        window_end = fed.actual_available_at.value + dt.timedelta(minutes=30)
        near = _bar(0, Decimal("600.50"))    # closes 14:34 — inside
        far = _bar(60, Decimal("599.00"))    # closes 15:34 — outside
        record = cross_validate(_analysis(ImpactDirection.BULLISH),
                                (near, far),
                                baseline_close=Decimal("600.00"),
                                window_end=window_end)
        assert record.realized_direction is ImpactDirection.BULLISH

    def test_aftermath_bounds_window_to_horizon(self):
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        window_end = fed.actual_available_at.value + dt.timedelta(minutes=30)
        near = _bar(0, Decimal("600.50"))    # +8.3 bps, inside
        far = _bar(60, Decimal("599.00"))    # would drag it negative
        record = track_aftermath(fed, (near, far), horizon_minutes=30,
                                 window_end=window_end)
        assert record.realized_move_bps == Decimal("8.3")


class TestAftermath:
    def test_bps_math_pinned(self):
        # 600 -> 601.5 is +25 bps; the fed event's window starts at its
        # actual_available (14:32:02), horizon 1min: the bar closing 14:34
        # covers it
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        record = track_aftermath(fed, (_bar(0, Decimal("601.50")),),
                                 horizon_minutes=1)
        assert record.realized_move_bps == Decimal("25.0")
        assert record.window_complete is True

    def test_incomplete_window_reports_pending(self):
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        record = track_aftermath(fed, (), horizon_minutes=30)
        assert record.realized_move_bps is None
        assert record.window_complete is False

    def test_short_window_reports_pending_with_move(self):
        """Bars exist but don't cover the horizon: move so far is honest,
        completeness is False (PENDING, not fabricated)."""
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        record = track_aftermath(fed, (_bar(0, Decimal("600.50")),),
                                 horizon_minutes=30)
        assert record.window_complete is False
        assert record.realized_move_bps is not None
