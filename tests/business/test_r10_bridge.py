"""C3 bridge (2026-12-10, R11 directive): the R10 fused market view
must reach the R5 DailyWorkflow decision pipeline as
InformationAssessment contracts — with gate-preserving semantics:

- R10 UNCERTAIN maps to InformationDirection.UNKNOWN and can NEVER
  become BULLISH/BEARISH (directive C3 red line);
- the router's INFO_VETO only fires on BEARISH ∧ confidence ≥ threshold,
  so bridged assessments cannot cause a false veto by construction;
- a missing / malformed / stale / future view yields an EMPTY list —
  the daily chain runs on its existing inputs, never fabricated signal;
- zero-vote impacts (NEUTRAL ∧ confidence 0) carry no assessment and
  are not bridged as noise."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from trading_lab.business.models import (
    InformationAssessment,
    InformationDirection,
    InformationUncertainty,
)
from trading_lab.business.r10_bridge import bridge_with_receipt, r10_assessments

UTC = dt.timezone.utc


def _view(path: Path, impacts: list[dict], locked: str,
          assessment_id: str = "r10-assessment-1") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "assessment_id": assessment_id,
        "locked_at": locked,
        "asset_impacts": impacts,
    }), encoding="utf-8")


_IMPACTS = [
    {"asset": "SPY", "direction": "UNCERTAIN", "confidence": 0.2,
     "rationale": "2 licensed outcome(s) vote; majority UNCERTAIN",
     "source_ids": ["fed_press", "gdelt_doc"]},
    {"asset": "XLK", "direction": "BEARISH", "confidence": 0.8,
     "rationale": "monetary outcome votes bearish", "source_ids": ["fed_press"]},
    {"asset": "GLD", "direction": "NEUTRAL", "confidence": 0.0,
     "rationale": "0 licensed outcome(s) vote", "source_ids": []},
]


def test_bridge_maps_directions_and_skips_zero_votes(tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    _view(view, _IMPACTS, "2026-12-09T21:00:00+00:00")
    got = r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))
    by_asset = {a.asset: a for a in got}
    assert set(by_asset) == {"SPY", "XLK"}      # zero-vote GLD not bridged
    assert by_asset["SPY"].direction is InformationDirection.UNKNOWN
    assert by_asset["XLK"].direction is InformationDirection.BEARISH
    assert by_asset["SPY"].uncertainty is InformationUncertainty.HIGH
    for a in got:
        assert a.analyzer == "R10:fused:v1"
        assert a.status.value == "ASSESSED"
        assert "assessment_latest.json" in a.evidence_ref
        assert a.assessed_at == dt.datetime(2026, 12, 9, 21, 0, tzinfo=UTC)
        assert a.valid_until > a.assessed_at
        assert a.valid_until <= a.assessed_at + dt.timedelta(hours=24)


def test_bridge_stale_view_yields_empty(tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    _view(view, _IMPACTS, "2026-12-07T21:00:00+00:00")
    got = r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))
    assert got == []


def test_bridge_future_lock_yields_empty(tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    _view(view, _IMPACTS, "2026-12-11T00:00:00+00:00")
    got = r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))
    assert got == []


def test_bridge_missing_file_yields_empty(tmp_path: Path) -> None:
    got = r10_assessments(
        tmp_path / "runtime" / "assessment_latest.json",
        dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))
    assert got == []


def test_bridge_malformed_file_yields_empty(tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    view.parent.mkdir(parents=True)
    view.write_text("{not json", encoding="utf-8")
    got = r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))
    assert got == []


def test_bridge_uncertainty_bands(tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    _view(view, [
        {"asset": "A", "direction": "BEARISH", "confidence": 0.2,
         "rationale": "r", "source_ids": ["s"]},
        {"asset": "B", "direction": "BEARISH", "confidence": 0.5,
         "rationale": "r", "source_ids": ["s"]},
        {"asset": "C", "direction": "BEARISH", "confidence": 0.9,
         "rationale": "r", "source_ids": ["s"]},
    ], "2026-12-09T21:00:00+00:00")
    got = {a.asset: a for a in r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC))}
    assert got["A"].uncertainty is InformationUncertainty.HIGH
    assert got["B"].uncertainty is InformationUncertainty.MEDIUM
    assert got["C"].uncertainty is InformationUncertainty.LOW


class _StubCalendar:
    """Returns a half-day-less calendar whose next session opens at
    14:30 UTC each weekday."""

    def session(self, day: dt.date):
        if day.weekday() >= 5:
            return SimpleSession(False, None)
        return SimpleSession(True, dt.datetime.combine(
            day, dt.time(14, 30), tzinfo=UTC))


class SimpleSession:
    def __init__(self, is_trading_day: bool, open_utc) -> None:
        self.is_trading_day = is_trading_day
        self._open = open_utc

    def open_utc(self):
        return self._open


def test_bridge_calendar_bounds_validity_to_next_open(
        tmp_path: Path) -> None:
    view = tmp_path / "runtime" / "assessment_latest.json"
    _view(view, _IMPACTS, "2026-12-09T21:00:00+00:00")   # Wed post-close
    got = r10_assessments(
        view, dt.datetime(2026, 12, 10, 6, 30, tzinfo=UTC),
        calendar=_StubCalendar())
    assert got
    for a in got:
        assert a.valid_until == dt.datetime(2026, 12, 10, 14, 30, tzinfo=UTC)

@pytest.mark.parametrize("identifier,confidence", [
    ("private text", 0.9), ("c" * 64, 1.5), ("c" * 64, 0.0),
])
def test_receipt_never_certifies_unverified_inputs(tmp_path, identifier, confidence):
    view = tmp_path / "latest.json"
    locked = dt.datetime(2026, 12, 3, 14, 30, tzinfo=UTC)
    _view(view, [{"asset": "SPY", "direction": "BEARISH",
                  "confidence": confidence}], locked.isoformat(), identifier)
    inputs, receipt = bridge_with_receipt(view, locked)
    assert len(inputs) == 1  # preserve even legacy zero/clamped inputs
    assert receipt == {"status": "BRIDGED_UNVERIFIED"}


def test_receipt_24h_boundary_filters_zero_votes(tmp_path):
    view = tmp_path / "latest.json"
    locked = dt.datetime(2026, 12, 3, 14, 30, tzinfo=UTC)
    _view(view, [_IMPACTS[0], dict(_IMPACTS[2], asset="QQQ")],
          locked.isoformat(), "d" * 64)
    end = locked + dt.timedelta(hours=24)
    inputs, receipt = bridge_with_receipt(view, end - dt.timedelta(seconds=1))
    assert len(inputs) == 1
    assert receipt["impacts"] == [{"assessment_id": "d" * 64 + "-SPY",
                                   "asset": "SPY", "direction": "UNKNOWN",
                                   "confidence": 0.2}]
    assert bridge_with_receipt(view, end) == ([], {"status": "EXPIRED"})
