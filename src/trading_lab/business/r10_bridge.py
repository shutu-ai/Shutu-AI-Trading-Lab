"""R10 → R5 assessment bridge (C3, 2026-12-10): converts the R10 fused
market view (``r10_state/runtime/assessment_latest.json`` asset
impacts) into :class:`InformationAssessment` contracts the
DailyWorkflow decision pipeline already consumes — without bypassing
any gate.

Discipline (R11 directive C3):
- R10 ``UNCERTAIN`` maps to ``InformationDirection.UNKNOWN`` and can
  never be forced into BULLISH/BEARISH (direction red line);
- the consumer router's INFO_VETO fires only on
  BEARISH ∧ confidence ≥ threshold, so a bridged assessment cannot
  cause a false veto by construction;
- a missing / malformed / stale / future-locked view yields an EMPTY
  list — the daily chain then runs on its existing inputs exactly as
  before; the bridge never fabricates signal;
- zero-vote impacts (NEUTRAL ∧ confidence 0) are not assessments at
  all and are not bridged as noise;
- provenance: ``evidence_ref`` points at the persisted artifact the
  read came from, so every weight influence is auditable.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Mapping

from trading_lab.business.models import (
    InformationAssessment,
    InformationDirection,
    InformationHorizon,
    InformationStatus,
    InformationUncertainty,
)

UTC = dt.timezone.utc

ANALYZER_ID = "R10:fused:v1"
ANALYZER_VERSION = "r10-phase3"
_MAX_VALIDITY_HOURS = 24.0
_EVIDENCE_ARTIFACT = "r10_state/runtime/assessment_latest.json"


def _parse_utc(raw: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _uncertainty_band(confidence: float) -> InformationUncertainty:
    if confidence <= 0.3:
        return InformationUncertainty.HIGH
    if confidence <= 0.6:
        return InformationUncertainty.MEDIUM
    return InformationUncertainty.LOW


def _direction_map(raw: Any) -> InformationDirection | None:
    value = str(raw)
    if value == "UNCERTAIN":
        return InformationDirection.UNKNOWN
    if value == "BEARISH":
        return InformationDirection.BEARISH
    if value == "BULLISH":
        return InformationDirection.BULLISH
    if value == "NEUTRAL":
        return InformationDirection.NEUTRAL
    return None


def _next_session_open(locked_at: dt.datetime, calendar: Any,
                       ) -> dt.datetime | None:
    """The next session open strictly after ``locked_at`` per the
    supplied calendar, scanned at most 10 days ahead."""
    day = locked_at.astimezone(UTC).date()
    for _ in range(10):
        try:
            session = calendar.session(day)
        except Exception:
            return None
        open_utc = session.open_utc() if session.is_trading_day else None
        if open_utc is not None and open_utc > locked_at:
            return open_utc.astimezone(UTC)
        day += dt.timedelta(days=1)
    return None


def r10_assessments(view_path: Path, asof: dt.datetime,
                    calendar: Any = None) -> list[InformationAssessment]:
    """Read the R10 fused view and return bridged assessments usable at
    ``asof``. An empty list means "no usable R10 input" — never an
    all-clear."""
    return bridge_with_receipt(view_path, asof, calendar)[0]


def bridge_with_receipt(
    view_path: Path, asof: dt.datetime, calendar: Any = None,
) -> tuple[list[InformationAssessment], dict[str, object]]:
    """Describe the exact read. Admission does not imply a veto or trade."""
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    try:
        doc = json.loads(Path(view_path).read_text(encoding="utf-8"))
        assessment_id = str(doc["assessment_id"])
        impacts = doc["asset_impacts"]
        locked_at = _parse_utc(doc["locked_at"])
    except FileNotFoundError:
        return [], {"status": "MISSING"}
    except (OSError, ValueError, KeyError, TypeError):
        return [], {"status": "INVALID_OR_UNREADABLE"}
    if locked_at is None or not isinstance(impacts, list):
        return [], {"status": "INVALID"}
    if locked_at > asof:
        return [], {"status": "FUTURE"}
    max_validity = locked_at + dt.timedelta(hours=_MAX_VALIDITY_HOURS)
    if calendar is not None:
        next_open = _next_session_open(locked_at, calendar)
        valid_until = min(next_open, max_validity) \
            if next_open is not None else max_validity
    else:
        valid_until = max_validity
    if asof >= valid_until:
        return [], {"status": "EXPIRED"}
    evidence = []
    zero_votes = False
    bridged: list[InformationAssessment] = []
    for impact in impacts:
        if not isinstance(impact, Mapping):
            continue
        direction = _direction_map(impact.get("direction"))
        if direction is None:
            continue
        try:
            confidence = float(impact.get("confidence"))
            asset = str(impact.get("asset"))
        except (TypeError, ValueError):
            continue
        if direction is InformationDirection.NEUTRAL and confidence <= 0.0:
            zero_votes = True
            continue   # zero votes — no assessment happened; bridge nothing
        bridged.append(InformationAssessment(
            assessment_id=f"{assessment_id}-{asset}",
            event_id=assessment_id,
            asset=asset,
            category="MACRO",
            direction=direction,
            uncertainty=_uncertainty_band(confidence),
            horizon=InformationHorizon.SHORT,
            confidence=max(0.0, min(1.0, confidence)),
            evidence_ref=f"{_EVIDENCE_ARTIFACT}#{assessment_id}"
                         f"/asset_impacts/{asset}",
            analyzer=ANALYZER_ID,
            analyzer_version=ANALYZER_VERSION,
            valid_until=valid_until,
            assessed_at=locked_at,
            status=InformationStatus.ASSESSED,
        ))
        # Preserve legacy clamping and inputs. Only attest canonical
        # fused IDs and positive, in-range impacts for the daily universe.
        if (re.fullmatch(r"[0-9a-f]{64}", assessment_id)
                and asset in ("SPY", "QQQ") and 0 < confidence <= 1):
            evidence.append({"assessment_id": bridged[-1].assessment_id,
                             "asset": asset, "direction": direction.value,
                             "confidence": confidence})
    if evidence:
        return bridged, {"status": "ACCEPTED", "assessment_id": assessment_id,
                         "locked_at": locked_at.isoformat(),
                         "impacts": evidence}
    if bridged:
        return bridged, {"status": "BRIDGED_UNVERIFIED"}
    return [], {"status": "ZERO_VOTES" if zero_votes else "NO_USABLE_IMPACTS"}


__all__ = ["r10_assessments", "ANALYZER_ID"]
