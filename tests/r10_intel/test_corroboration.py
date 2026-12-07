"""C线: market cross-validation + honest aftermath tracking.

Correlation language only (never causation, per non-goals §11); zero-
denominator windows are INCONCLUSIVE with real_move=None, and a window
that the sim bars don't yet cover reports status=PENDING with
final_move_bps=None — the aftermath stays PENDING instead of being
fabricated.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from apps.market_gateway.sim_stream import ScriptedEventStream
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.intel.corroboration import (
    AftermathStatus,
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

    def test_window_minutes_reports_covered_data_not_horizon(self):
        """Review finding 5: window_minutes describes the data actually
        used — one covered minute is 1, never the 30min horizon; the
        note states the covered span against the horizon."""
        record = cross_validate(_analysis(ImpactDirection.BULLISH),
                                (_bar(0, Decimal("600.50")),),
                                baseline_close=Decimal("600.00"))
        assert record.window_minutes == 1
        assert "covered" in record.note
        assert "over 30min" not in record.note   # the misstatement form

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
        assert record.move_so_far_bps == Decimal("8.3")


class TestAftermath:
    """Round-3 P1-3: PENDING and complete windows are strictly separated.
    move-so-far is kept for observability, but ONLY ``final_move_bps``
    may enter research evaluation as the aftermath outcome — it is
    non-None if and only if the status is COMPLETE."""

    def test_complete_window_yields_final(self):
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        # the bar must cover the slot CONTAINING the event instant
        # (14:32:00 for an event available 14:32:02), not the next minute
        window_end = fed.actual_available_at.value + dt.timedelta(minutes=1)
        record = track_aftermath(fed, (_bar(-1, Decimal("601.50")),),
                                 horizon_minutes=1, window_end=window_end)
        assert record.status is AftermathStatus.COMPLETE
        assert record.final_move_bps == Decimal("25.0")
        assert record.move_so_far_bps == Decimal("25.0")

    def test_pending_window_final_is_none(self):
        """Bars exist but don't cover the horizon: move-so-far is honest,
        yet the FINAL result is None — PENDING is never a result."""
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        record = track_aftermath(fed, (_bar(0, Decimal("600.50")),),
                                 horizon_minutes=30)
        assert record.status is AftermathStatus.PENDING
        assert record.move_so_far_bps is not None
        assert record.final_move_bps is None

    def test_empty_window_pending(self):
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        record = track_aftermath(fed, (), horizon_minutes=30)
        assert record.status is AftermathStatus.PENDING
        assert record.move_so_far_bps is None
        assert record.final_move_bps is None

    def test_second_precision_availability_still_completes(self):
        """Review finding 1: an event available at :02 (second precision,
        the real-world norm) completes once every minute slot of its
        window is covered — COMPLETE is not reserved for :00 events."""
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")   # available 14:32:02
        window_end = fed.actual_available_at.value + dt.timedelta(minutes=30)
        bars = tuple(_bar(k, Decimal("600.50")) for k in range(-1, 29))
        record = track_aftermath(fed, bars, horizon_minutes=30,
                                 window_end=window_end)
        assert record.status is AftermathStatus.COMPLETE
        assert record.final_move_bps is not None

    def test_leading_gap_stays_pending(self):
        """Review finding 2: bars covering only the window's tail are NOT
        a final result — the move excludes the immediate reaction, so the
        aftermath stays PENDING (final None) even though the last bar
        reaches the horizon end."""
        fed = next(e for e in ScriptedEventStream.default_spy_qqq().events
                   if e.event_id == "fed-0001")
        window_end = fed.actual_available_at.value + dt.timedelta(minutes=30)
        bars = (_bar(27, Decimal("600.50")), _bar(28, Decimal("600.25")))
        record = track_aftermath(fed, bars, horizon_minutes=30,
                                 window_end=window_end)
        assert record.status is AftermathStatus.PENDING
        assert record.final_move_bps is None
        assert record.move_so_far_bps is not None
