"""Prereg v2 mechanism families (2026-12-13 directive §4):

- regime-gated momentum (compound factor: momentum only while 20d
  annualized vol <= tau, tau in {0.20, 0.25, 0.30});
- cross-asset confirmation (hold only while BOTH the symbol's and the
  fixed pair partner's 20d momentum are positive);
- prereg v2 labels -> NEW hypothesis ids; the three v1 library factors
  keep their exact v1 ids (no re-enumeration of archived research).

The deferred families (dynamic sizing, AI-event gate) stay registered as
REQUIRES_DRIVER_EXTENSION notes in configs/r7_prereg_v2.yaml — no code.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from trading_lab.research_agent.factor_library import (
    FACTOR_LIBRARY, compute_factor, list_factors,
)
from trading_lab.research_agent.hypothesis import (
    STATEMENT_TEMPLATES, STUDY_PREREG, enumerate_unverified,
    hypothesis_id_for,
)
from trading_lab.research_agent.experiment_registry import (
    HypothesisLedger, HypothesisRecord as _HypothesisRecord,
)
from trading_lab.research_agent.validate import FACTOR_RULES, run_factor_rule
from trading_lab.business.research import CurveRecorder, ResearchEngine

V2_FACTORS = ("regime_gate_mom20_tau020", "regime_gate_mom20_tau025",
              "regime_gate_mom20_tau030", "xasset_mom20")


class TestNewFactorsRegistered:
    def test_four_new_factors_pure(self):
        names = list_factors()
        for f in V2_FACTORS:
            assert f in names
        rets = [0.01, -0.005, 0.02, 0.0] * 8
        for f in V2_FACTORS:
            v1 = compute_factor(f, rets)
            v2 = compute_factor(f, rets)
            assert v1 == v2
            assert v1 is None or isinstance(v1, float)

    def test_regime_gate_blocks_when_vol_above_tau(self):
        # strong momentum but violent swings: vol >> every tau -> None
        wild = [0.12, -0.11] * 12
        for tau_f in V2_FACTORS[:3]:
            assert compute_factor(tau_f, wild) is None
        # calm steady uptrend: vol << tau -> momentum passes through
        calm = [0.001] * 21
        assert compute_factor("regime_gate_mom20_tau025", calm) \
            == pytest.approx(compute_factor("momentum_20d", calm))
        # tau020 refuses the same calm stream only if vol >= 0.20
        assert compute_factor("regime_gate_mom20_tau020", calm) \
            == pytest.approx(compute_factor("momentum_20d", calm))

    def test_gate_factor_none_on_short_sample(self):
        assert compute_factor("regime_gate_mom20_tau025", [0.01] * 10) is None

    def test_xasset_factor_is_own_momentum(self):
        rets = [0.01, -0.005, 0.02, 0.0] * 8
        assert compute_factor("xasset_mom20", rets) \
            == pytest.approx(compute_factor("momentum_20d", rets))


class TestPreregV2Identity:
    def test_library_factors_keep_v1_prereg(self):
        assert STUDY_PREREG == "r7-c-line-prereg-v1"
        for name in ("momentum_20d", "mean_reversion_zscore_5d",
                     "realized_vol_20d"):
            statement = STATEMENT_TEMPLATES[name].format(symbol="SPY")
            assert hypothesis_id_for(name, "SPY", statement) == \
                hypothesis_id_for(name, "SPY", statement,
                                  study_prereg=STUDY_PREREG)

    def test_v2_ids_differ_from_any_v1_id(self):
        symbols = ("SPY", "QQQ")
        v1_ids = set()
        for name in ("momentum_20d", "mean_reversion_zscore_5d",
                     "realized_vol_20d"):
            for symbol in symbols:
                statement = STATEMENT_TEMPLATES[name].format(symbol=symbol)
                v1_ids.add(hypothesis_id_for(name, symbol, statement))
        ledger = _tmp_ledger()
        specs, _deferred = enumerate_unverified(symbols=symbols,
                                                ledger=ledger)
        for spec in specs:
            if spec.factor_name in V2_FACTORS:
                assert spec.hypothesis_id not in v1_ids
                assert spec.study_prereg == "r7-c-line-prereg-v2"

    def test_enumeration_deterministic_and_capped(self):
        ledger = _tmp_ledger()
        first, deferred1 = enumerate_unverified(symbols=("SPY", "QQQ"),
                                                ledger=ledger)
        second, deferred2 = enumerate_unverified(symbols=("SPY", "QQQ"),
                                                 ledger=ledger)
        ids1 = [(s.factor_name, s.symbol, s.hypothesis_id) for s in first]
        ids2 = [(s.factor_name, s.symbol, s.hypothesis_id) for s in second]
        assert ids1 == ids2
        assert len(first) <= 12
        assert deferred1 == deferred2

    def test_production_mirror_all_eight_in_one_round(self):
        """Production state: the six v1 combos are already registered, so
        the default enumeration yields exactly the eight v2 hypotheses
        inside the preregistered cap of 12."""
        ledger = _tmp_ledger()
        for name in ("momentum_20d", "mean_reversion_zscore_5d",
                     "realized_vol_20d"):
            for symbol in ("SPY", "QQQ"):
                statement = STATEMENT_TEMPLATES[name].format(symbol=symbol)
                ledger.append(_HypothesisRecord(
                    hypothesis_id=hypothesis_id_for(name, symbol, statement),
                    factor_name=name, symbol=symbol, statement=statement,
                    status="HYPOTHESIZED"))
        specs, deferred = enumerate_unverified(symbols=("SPY", "QQQ"),
                                               ledger=ledger)
        assert deferred == 0
        assert len(specs) == 8
        assert {s.factor_name for s in specs} == set(V2_FACTORS)
        assert all(s.study_prereg == "r7-c-line-prereg-v2" for s in specs)

    def test_xasset_statements_bind_the_pair(self):
        ledger = _tmp_ledger()
        for name in ("momentum_20d", "mean_reversion_zscore_5d",
                     "realized_vol_20d"):
            for symbol in ("SPY", "QQQ"):
                statement = STATEMENT_TEMPLATES[name].format(symbol=symbol)
                ledger.append(_HypothesisRecord(
                    hypothesis_id=hypothesis_id_for(name, symbol, statement),
                    factor_name=name, symbol=symbol, statement=statement,
                    status="HYPOTHESIZED"))
        specs, _ = enumerate_unverified(symbols=("SPY", "QQQ"),
                                        ledger=ledger)
        by_symbol = {s.symbol: s for s in specs
                     if s.factor_name == "xasset_mom20"}
        assert "QQQ" in by_symbol["SPY"].statement
        assert "SPY" in by_symbol["QQQ"].statement


class TestRuleApplication:
    def _engine(self, tmp_path, closes_by_symbol):
        bars = {}
        for symbol, closes in closes_by_symbol.items():
            bars[symbol] = [
                MarketBar(
                    asset_id=symbol, ts_event_utc=_ts(i),
                    ts_available_utc=_ts(i),
                    interval="1Day", open=close, high=close,
                    low=close, close=close, volume=Decimal("1000000"),
                    source="test_probe", adjustment=AdjustmentKind.RAW,
                    quality="OK")
                for i, close in enumerate(closes)]
        return ResearchEngine(bars=bars, initial_cash=Decimal("100000"),
                              seed=0, dataset_hash="a" * 32,
                              code_hash="b" * 32)

    def test_regime_gate_never_buys_in_high_vol_uptrend(self, tmp_path):
        # strong but violent uptrend: momentum always > 0, vol always > tau
        level = Decimal("1.000")
        closes = []
        for i in range(60):
            level = level * (Decimal("1.12") if i % 2 == 0
                             else Decimal("0.95"))
            closes.append(level)
        eng = self._engine(tmp_path, {"SPY": closes, "QQQ": closes})
        rec = CurveRecorder(eng)
        stats = run_factor_rule(eng, symbol="SPY",
                                factor_name="regime_gate_mom20_tau025",
                                record=rec)
        assert stats["fills"] == 0
        assert stats["held_at_end"] is False

    def test_xasset_requires_both_momenta_positive(self, tmp_path):
        up = []
        level = Decimal("1.000")
        for i in range(60):
            level = level * Decimal("1.004")
            up.append(level)
        down = []
        level = Decimal("1.000")
        for i in range(60):
            level = level * Decimal("0.996")
            down.append(level)
        # SPY trends up, QQQ trends down: SPY's own momentum is positive
        # but the pair confirmation must refuse every buy
        eng = self._engine(tmp_path, {"SPY": up, "QQQ": down})
        rec = CurveRecorder(eng)
        stats = run_factor_rule(eng, symbol="SPY", factor_name="xasset_mom20",
                                record=rec)
        assert stats["fills"] == 0
        # both trending up: the pair confirms and SPY gets bought
        eng2 = self._engine(tmp_path, {"SPY": up, "QQQ": up})
        rec2 = CurveRecorder(eng2)
        stats2 = run_factor_rule(eng2, symbol="SPY",
                                 factor_name="xasset_mom20", record=rec2)
        assert stats2["fills"] > 0
        assert stats2["held_at_end"] is True

    def test_existing_rules_unchanged_shape(self):
        for name in ("momentum_20d", "mean_reversion_zscore_5d",
                     "realized_vol_20d"):
            rule = FACTOR_RULES[name]
            assert rule.other_symbol is None
            assert rule.should_hold(0.1) is True
            assert rule.should_hold(None) is False


def _tmp_ledger() -> HypothesisLedger:
    import tempfile
    return HypothesisLedger(Path(tempfile.mkdtemp()) / "h.jsonl")


def _ts(i: int) -> dt.datetime:
    return dt.datetime(2024, 1, 1, 21, 0, tzinfo=dt.timezone.utc) \
        + dt.timedelta(days=i)


from pathlib import Path  # noqa: E402
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
