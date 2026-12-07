"""Market cross-validation + aftermath tracking (C线).

Correlation language ONLY — agreement between a simulated prediction and
realized (simulated) price action is evidence of consistency, never a
causal claim (non-goals §11). Zero-denominator windows are INCONCLUSIVE,
not 0%; a horizon the sim bars don't yet cover stays PENDING
(window_complete=False) instead of being extrapolated.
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
    "Agreement",
    "AftermathRecord",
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
    direction over the admitted post-event bars. ``window_end`` bounds
    the window: bars closing after it are EXCLUDED, so ``window_minutes``
    always describes the data actually used."""
    if window_end is not None:
        post_bars = tuple(
            b for b in post_bars if bar_close_utc(b) <= window_end)
    window_minutes = analysis.aftermath_horizon_minutes
    if not post_bars:
        return CorroborationRecord(
            event_id=analysis.event_id, analysis_id=analysis.analysis_id,
            predicted=analysis.impact_direction,
            realized_direction=ImpactDirection.UNCERTAIN,
            agreement=Agreement.INCONCLUSIVE, window_minutes=window_minutes,
            note="No admitted post-event bars: zero-denominator, INCONCLUSIVE.")
    realized = realized_direction_of(post_bars, baseline_close=baseline_close)
    if analysis.impact_direction in (ImpactDirection.UNCERTAIN,):
        agreement = Agreement.INCONCLUSIVE
        note = "Prediction was UNCERTAIN: no agreement judgment is possible."
    elif analysis.impact_direction == realized:
        agreement = Agreement.AGREE
        note = (f"Direction correlation AGREE over {window_minutes}min window "
                f"(correlation is not causation).")
    else:
        agreement = Agreement.CONTRADICT
        note = (f"Direction correlation CONTRADICT over {window_minutes}min "
                f"window (correlation is not causation).")
    return CorroborationRecord(
        event_id=analysis.event_id, analysis_id=analysis.analysis_id,
        predicted=analysis.impact_direction, realized_direction=realized,
        agreement=agreement, window_minutes=window_minutes, note=note)


@dataclass(frozen=True)
class AftermathRecord:
    event_id: str
    horizon_minutes: int
    realized_move_bps: Decimal | None   # None while the window is empty
    window_complete: bool
    asset: str = ""


def track_aftermath(event: MarketEvent, post_bars: tuple[MarketBar, ...], *,
                    horizon_minutes: int,
                    window_end: dt.datetime | None = None) -> AftermathRecord:
    """Honest aftermath state for the event's window: move-so-far from the
    first post-event bar's open to the last bar's close, and whether the
    admitted bars actually COVER the requested horizon. ``window_end``
    bounds both the move computation and the completeness check (bars
    closing after it are excluded — they are not evidence for this
    window)."""
    if window_end is not None:
        post_bars = tuple(
            b for b in post_bars if bar_close_utc(b) <= window_end)
    if not post_bars:
        return AftermathRecord(event_id=event.event_id,
                               horizon_minutes=horizon_minutes,
                               realized_move_bps=None, window_complete=False)
    baseline = post_bars[0].open
    move = _bps(baseline, post_bars[-1].close)
    window_start = event.actual_available_at.value
    horizon_end = (window_end if window_end is not None
                   else window_start + dt.timedelta(minutes=horizon_minutes))
    last_covered = post_bars[-1].ts_event_utc + dt.timedelta(minutes=1)
    return AftermathRecord(
        event_id=event.event_id, horizon_minutes=horizon_minutes,
        realized_move_bps=move, window_complete=last_covered >= horizon_end)
