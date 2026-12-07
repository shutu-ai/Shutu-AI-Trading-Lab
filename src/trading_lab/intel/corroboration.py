"""Market cross-validation + aftermath tracking (C线).

Correlation language ONLY — agreement between a simulated prediction and
realized (simulated) price action is evidence of consistency, never a
causal claim (non-goals §11). Zero-denominator windows are INCONCLUSIVE,
not 0%; a horizon the sim bars don't yet cover stays PENDING
(status=PENDING, final_move_bps=None) instead of being extrapolated —
only a COMPLETE window yields a final aftermath result (round-3 P1-3).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum

from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import bar_close_utc
from trading_lab.data.events_r10 import MarketEvent
from trading_lab.intel.schema import AnalysisOutcome, ImpactDirection

__all__ = [
    "AftermathRecord",
    "AftermathStatus",
    "Agreement",
    "CorroborationRecord",
    "cross_validate",
    "realized_direction_of",
    "track_aftermath",
]

_BPS_QUANT = Decimal("0.1")


def _bps(from_: Decimal, to: Decimal) -> Decimal:
    return ((to - from_) / from_ * Decimal("10000")).quantize(
        _BPS_QUANT, rounding=ROUND_HALF_UP)


def realized_direction_of(bars: tuple[MarketBar, ...], *,
                          baseline_close: Decimal) -> ImpactDirection:
    """Direction implied by the LAST bar close vs the baseline. Empty
    input callers must handle before calling (cross_validate treats it as
    INCONCLUSIVE)."""
    move = _bps(baseline_close, bars[-1].close)
    if move > 0:
        return ImpactDirection.BULLISH
    if move < 0:
        return ImpactDirection.BEARISH
    return ImpactDirection.NEUTRAL


class Agreement(StrEnum):
    AGREE = "AGREE"
    CONTRADICT = "CONTRADICT"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True)
class CorroborationRecord:
    event_id: str
    analysis_id: str
    predicted: ImpactDirection
    realized_direction: ImpactDirection
    agreement: Agreement
    window_minutes: int
    note: str
    asset: str = ""   # the asset whose post-event window was compared


def cross_validate(analysis: AnalysisOutcome, post_bars: tuple[MarketBar, ...], *,
                   baseline_close: Decimal,
                   window_end: dt.datetime | None = None) -> CorroborationRecord:
    """Compare the analysis's predicted direction with the realized
    direction over the ADMITTED post-event bars. ``window_end`` bounds
    the window: bars closing after it are EXCLUDED, and ``window_minutes``
    reports the minutes actually COVERED by admitted bars (review
    finding 5) — a verdict on partial data names its own span and never
    dresses up as the full horizon."""
    if window_end is not None:
        post_bars = tuple(
            b for b in post_bars if bar_close_utc(b) <= window_end)
    horizon_minutes = analysis.aftermath_horizon_minutes
    covered_minutes = len({b.ts_event_utc for b in post_bars})
    if not post_bars:
        return CorroborationRecord(
            event_id=analysis.event_id, analysis_id=analysis.analysis_id,
            predicted=analysis.impact_direction,
            realized_direction=ImpactDirection.UNCERTAIN,
            agreement=Agreement.INCONCLUSIVE, window_minutes=0,
            note="No admitted post-event bars: zero-denominator, INCONCLUSIVE.")
    realized = realized_direction_of(post_bars, baseline_close=baseline_close)
    if analysis.impact_direction in (ImpactDirection.UNCERTAIN,):
        agreement = Agreement.INCONCLUSIVE
        note = "Prediction was UNCERTAIN: no agreement judgment is possible."
    elif analysis.impact_direction == realized:
        agreement = Agreement.AGREE
        note = (f"Direction correlation AGREE over {covered_minutes}min of "
                f"covered data (horizon {horizon_minutes}min; correlation "
                f"is not causation).")
    else:
        agreement = Agreement.CONTRADICT
        note = (f"Direction correlation CONTRADICT over {covered_minutes}min "
                f"of covered data (horizon {horizon_minutes}min; "
                "correlation is not causation).")
    return CorroborationRecord(
        event_id=analysis.event_id, analysis_id=analysis.analysis_id,
        predicted=analysis.impact_direction, realized_direction=realized,
        agreement=agreement, window_minutes=covered_minutes, note=note)


class AftermathStatus(StrEnum):
    """Round-3 P1-3: the aftermath outcome is either a COMPLETE-window
    result or PENDING — never a partial window passing as a result."""

    PENDING = "PENDING"
    COMPLETE = "COMPLETE"


@dataclass(frozen=True)
class AftermathRecord:
    event_id: str
    horizon_minutes: int
    status: AftermathStatus
    #: honest partial observation while the window is open — observable,
    #: but NEVER the final aftermath metric (None with no bars at all)
    move_so_far_bps: Decimal | None
    #: the aftermath outcome for research evaluation; non-None if and
    #: only if status is COMPLETE (round-3 P1-3)
    final_move_bps: Decimal | None
    asset: str = ""


def _slot_coverage(post_bars: tuple[MarketBar, ...], *,
                   window_start: dt.datetime,
                   horizon_end: dt.datetime) -> tuple[bool, int]:
    """Strict slot-level coverage of the aftermath window (review
    findings 1+2): every 1m slot in
    ``[floor(window_start), floor(horizon_end))`` must be covered by an
    admitted bar whose interval spans it (``ts_event_utc <= slot <
    close``) — leading gaps, middle gaps and trailing shortfalls all
    keep the window incomplete. Second-precision availability quantizes
    down to minute slots (a bar closing at/after ``floor(horizon_end)``
    suffices), so COMPLETE is reachable for any event, not only :00
    stamps. Returns ``(complete, n_slots)``."""
    slot0 = window_start.replace(second=0, microsecond=0)
    end_floor = horizon_end.replace(second=0, microsecond=0)
    if end_floor <= slot0:
        return False, 0
    n_slots = int((end_floor - slot0).total_seconds() // 60)
    for k in range(n_slots):
        slot = slot0 + dt.timedelta(minutes=k)
        if not any(b.ts_event_utc <= slot < bar_close_utc(b)
                   for b in post_bars):
            return False, n_slots
    return True, n_slots


def track_aftermath(event: MarketEvent, post_bars: tuple[MarketBar, ...], *,
                    horizon_minutes: int,
                    window_end: dt.datetime | None = None) -> AftermathRecord:
    """Honest aftermath state for the event's window: move-so-far from the
    first post-event bar's open to the last bar's close, and whether the
    admitted bars actually COVER the window (slot-level, ``_slot_coverage``
    — with or without an explicit ``window_end`` the same rule applies).

    Round-3 P1-3: PENDING and complete-window results are strictly
    separated — ``final_move_bps`` is populated ONLY when the admitted
    bars cover every slot of the window; a partial window keeps
    ``move_so_far_bps`` for observability but its final result stays
    None (review findings 1+2: second-precision events still complete;
    leading gaps never do)."""
    if window_end is not None:
        post_bars = tuple(
            b for b in post_bars if bar_close_utc(b) <= window_end)
    if not post_bars:
        return AftermathRecord(event_id=event.event_id,
                               horizon_minutes=horizon_minutes,
                               status=AftermathStatus.PENDING,
                               move_so_far_bps=None, final_move_bps=None)
    window_start = event.actual_available_at.value
    horizon_end = (window_end if window_end is not None
                   else window_start + dt.timedelta(minutes=horizon_minutes))
    complete, _n_slots = _slot_coverage(post_bars, window_start=window_start,
                                        horizon_end=horizon_end)
    baseline = post_bars[0].open
    move = _bps(baseline, post_bars[-1].close)
    return AftermathRecord(
        event_id=event.event_id, horizon_minutes=horizon_minutes,
        status=(AftermathStatus.COMPLETE if complete
                else AftermathStatus.PENDING),
        move_so_far_bps=move,
        final_move_bps=move if complete else None)
