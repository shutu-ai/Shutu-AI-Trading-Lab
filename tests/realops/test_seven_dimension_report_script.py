"""The cycle-level seven-dimension report post-pass (2026-12-13 §4).

Reconstructs segment dates from the snapshot calendar (deterministic —
the WF windows are preregistered), pairs them with the persisted daily
returns, and computes what the evidence supports. Dimensions whose
inputs are not persisted at this evidence level (per-fill trade stats,
a no-AI control stream) come back honestly INCONCLUSIVE/insufficient.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

from trading_lab.research_agent.validate import (
    BASELINE_LABEL, FULL_WINDOW_LABEL,
)
from trading_lab.research_agent.research_metrics import (
    HIST_EXP_LABEL, vol_regime_by_day,
)

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from r7_seven_dimension_report import compute_report_for_evidence  # noqa: E402

UTC = dt.timezone.utc


def _day(i: int) -> dt.date:
    return dt.date(2024, 1, 1) + dt.timedelta(days=i)


def _sessions(n: int) -> list[dt.date]:
    return [_day(i) for i in range(n)]


def _segment(label: str, start: int, end: int, rets: list[float]) -> dict:
    return {"label": label, "start": _day(start).isoformat(),
            "end": _day(end).isoformat(), "arm": "candidate",
            "stamps": len(rets) + 1, "daily_log_returns": rets,
            "dataset_hash": "a" * 64, "metrics": {"sharpe": 1.0}}


def _evidence_doc() -> dict:
    # one return per session pair; distinct non-overlapping fold windows
    # (7+4+2+2 = 15 scored days); real shape = 4 segments x 3 levels
    f1 = _segment("F1", 5, 12, [0.001] * 7)
    f2 = _segment("F2", 12, 16, [0.001] * 4)
    f3 = _segment("F3", 16, 18, [0.001] * 2)
    oos = _segment("FINAL_OOS", 18, 20, [-0.001] * 2)
    segs = []
    for _level in (1, 2, 3):
        segs.extend([dict(f1), dict(f2), dict(f3), dict(oos)])
    fw = {}
    for level in (1, 2, 3):
        fw[f"x{level}"] = {"total_return_pct": str(100.0 - 10 * (level - 1))}
    return {
        "hypothesis_id": "h" * 64, "factor_name": "xasset_mom20",
        "symbol": "SPY", "verdict": "PASS",
        "oos_segments": segs,
        FULL_WINDOW_LABEL: {
            "candidate": fw,
            BASELINE_LABEL: {f"x{level}": {"total_return_pct": "120.00"}
                             for level in (1, 2, 3)},
            "same_symbol_buy_hold": {
                f"x{level}": {"total_return_pct": "142.94"}
                for level in (1, 2, 3)},
        },
    }


class TestComputeReport:
    def test_all_seven_dimensions_present_and_aligned(self):
        sessions = _sessions(25)
        spy_closes = [(_day(i), Decimal("100") + Decimal(i))
                      for i in range(25)]
        report = compute_report_for_evidence(
            _evidence_doc(), sessions=sessions, spy_closes=spy_closes)
        assert report["scope"] == HIST_EXP_LABEL
        dims = report["dimensions"]
        assert set(dims) == {
            "buy_hold_comparison", "risk_matched_comparison",
            "drawdown_and_risk_adjusted", "regime_stability",
            "cost_sensitivity", "trade_sample_significance",
            "ai_incremental_value"}
        assert dims["buy_hold_comparison"]["beats_same_symbol_buy_hold"] \
            is False
        assert dims["cost_sensitivity"]["monotonic"] is True
        # dim4: dates reconstructed -> real regime buckets, not None
        stability = dims["regime_stability"]
        assert sum(v["n_days"] for v in stability.values()) == 15
        # level maps rebuilt with dates (string level keys — JSON-safe)
        assert len(report["daily_by_level"]["1"]) == 15

    def test_misaligned_dates_marked_inconclusive(self):
        doc = _evidence_doc()
        # corrupt one segment's return count -> honest skip, not a guess
        doc["oos_segments"][0]["daily_log_returns"] = [0.001] * 99
        report = compute_report_for_evidence(
            doc, sessions=_sessions(25),
            spy_closes=[(_day(i), Decimal("100")) for i in range(25)])
        stability = report["dimensions"]["regime_stability"]
        assert sum(v["n_days"] for v in stability.values()) == 15 - 7

    def test_trade_and_ai_dimensions_honest(self):
        report = compute_report_for_evidence(
            _evidence_doc(), sessions=_sessions(25),
            spy_closes=[(_day(i), Decimal("100")) for i in range(25)])
        assert report["dimensions"]["trade_sample_significance"][
            "insufficient"] is True
        assert report["dimensions"]["ai_incremental_value"]["status"] \
            == "INCONCLUSIVE"


def test_tmp():   # placeholder guard so pytest collects the module-level
    assert vol_regime_by_day([(_day(0), Decimal("100"))]) is not None
