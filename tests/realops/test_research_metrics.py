"""Seven-dimension research quality metrics (2026-12-13 directive §4).

Pure, preregistered, honest zero-denominators. Reporting only — these
metrics never enter the three-valued verdict inputs.
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal

from trading_lab.research_agent import research_metrics as rm

UTC = dt.timezone.utc


def _day(i: int) -> dt.date:
    return dt.date(2024, 1, 1) + dt.timedelta(days=i)


class TestMaxDrawdown:
    def test_known_series(self):
        # equity 1 -> 1.2 -> 0.9 -> 1.0 : peak 1.2 trough 0.9 -> 25%
        rets = [math.log(1.2), math.log(0.9 / 1.2), math.log(1.0 / 0.9)]
        assert abs(rm.max_drawdown_pct(rets) - 25.0) < 1e-9

    def test_empty_is_none(self):
        assert rm.max_drawdown_pct([]) is None


class TestRiskAdjustedSummary:
    def test_known_series(self):
        rets = [math.log(1.01)] * 30
        out = rm.risk_adjusted_summary([(_day(i), r)
                                        for i, r in enumerate(rets)])
        assert out["sharpe"] is None  # zero dispersion -> honest None
        assert out["n_days"] == 30
        assert abs(out["cumulative_return_pct"]
                   - (1.01 ** 30 - 1) * 100) < 1e-6

    def test_empty(self):
        out = rm.risk_adjusted_summary([])
        assert out["sharpe"] is None and out["annualized_vol"] is None


class TestVolRegimeByDay:
    def test_flat_then_trend_buckets(self):
        closes = []
        level = Decimal("1.000")
        for i in range(25):   # tiny alternating moves -> low vol
            level = level * (Decimal("1.001") if i % 2 == 0
                             else Decimal("0.999"))
            closes.append((_day(i), level))
        for i in range(25, 45):   # constant +-10% swings -> high vol
            level = level * (Decimal("1.10") if (i - 25) % 2 == 0
                             else Decimal("0.9091"))
            closes.append((_day(i), level))
        regimes = rm.vol_regime_by_day(closes, vol_window=20)
        assert set(regimes.values()) <= {"LOW_VOL", "MID_VOL", "HIGH_VOL",
                                         "UNKNOWN"}
        # warmup days unknown; flat period low, late swing period high
        assert regimes[_day(0)] == "UNKNOWN"
        assert regimes[_day(24)] == "LOW_VOL"
        assert regimes[_day(44)] == "HIGH_VOL"

    def test_short_series_all_unknown(self):
        regimes = rm.vol_regime_by_day([(_day(0), Decimal("100")),
                                        (_day(1), Decimal("101"))])
        assert set(regimes.values()) == {"UNKNOWN"}


class TestCostSensitivity:
    def test_monotonic_decay(self):
        out = rm.cost_sensitivity({1: 20.0, 2: 10.0, 3: 5.0})
        assert out["x1_total_return_pct"] == 20.0
        assert out["x3_total_return_pct"] == 5.0
        assert out["decay_ratio_x3_over_x1"] == 0.25
        assert out["monotonic"] is True

    def test_non_monotonic_flagged(self):
        out = rm.cost_sensitivity({1: 5.0, 2: 10.0, 3: 20.0})
        assert out["monotonic"] is False

    def test_missing_level_is_none(self):
        assert rm.cost_sensitivity({1: 20.0})["decay_ratio_x3_over_x1"] \
            is None


class TestTradeSampleStats:
    def test_known_trades(self):
        trades = [0.01, -0.02, 0.03, 0.005] * 10   # 40 trades, 30 wins
        out = rm.trade_sample_stats(trades)
        assert out["n_trades"] == 40
        assert abs(out["win_rate"] - 0.75) < 1e-9
        assert out["insufficient"] is False

    def test_below_threshold_marked_insufficient(self):
        out = rm.trade_sample_stats([0.01, -0.01])
        assert out["n_trades"] == 2
        assert out["insufficient"] is True


class TestAiIncremental:
    def test_keys_mismatch_is_inconclusive(self):
        out = rm.ai_incremental({_day(0): 0.01}, {})
        assert out["status"] == "INCONCLUSIVE"

    def test_known_pairing(self):
        candidate = {_day(i): 0.001 for i in range(400)}
        control = {_day(i): -0.001 for i in range(400)}
        out = rm.ai_incremental(candidate, control)
        assert out["status"] == "FLAG"
        assert out["months"] >= 12
        assert out["wins"] == out["months"]


class TestSevenDimensionReport:
    def test_assembles_all_seven(self):
        daily_x1 = {_day(i): 0.001 for i in range(400)}
        report = rm.seven_dimension_report(
            daily_by_level={1: daily_x1, 2: daily_x1, 3: daily_x1},
            total_return_by_level={1: 100.0, 2: 80.0, 3: 50.0},
            same_symbol_buy_hold_total_return_pct=142.94,
            b1_5050_total_return_pct=131.58,
            spy_closes=[(_day(i), Decimal("100") + Decimal(i))
                        for i in range(400)],
            trade_returns=[0.01, -0.01] * 20,
            control_daily=None,
            factor_name="qqq_vol25_lowvol_gate_026")
        assert set(report["dimensions"]) == {
            "buy_hold_comparison", "risk_matched_comparison",
            "drawdown_and_risk_adjusted", "regime_stability",
            "cost_sensitivity", "trade_sample_significance",
            "ai_incremental_value"}
        assert report["scope"] == "HIST-EXP-UNVERIFIED"
        bh = report["dimensions"]["buy_hold_comparison"]
        assert bh["candidate_x1_total_return_pct"] == 100.0
        assert bh["same_symbol_buy_hold_pct"] == 142.94
        assert bh["beats_same_symbol_buy_hold"] is False
        assert report["dimensions"]["ai_incremental_value"]["status"] \
            == "INCONCLUSIVE"   # no control stream supplied -> honest None
