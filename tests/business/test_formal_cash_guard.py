"""Formal-chain cash guard tests (2026-12-13 audit gaps A2/A3):

- buy sizing caps at ``cash - MOCK_COMMISSION_PER_FILL`` (fee reserve);
- a buy that cannot afford one share is skipped WITH a recorded reason,
  never silently, and never leaves negative ledger cash;
- dust/no-price legs are recorded in the cycle record's ``skipped`` list.

The strict fixed-quantity rejection (RiskEngine INSUFFICIENT_SETTLED_FUNDS)
stays the authority for orders that DO get submitted; these guards shrink
or skip BEFORE submission, at decision-time information only.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from trading_lab.business.config import load_config
from trading_lab.business.continuous import ContinuousMockRunner
from trading_lab.business.types import DecisionOutput
from trading_lab.contracts import AllocationItem, TargetPortfolio

REPO = Path(__file__).resolve().parents[2]
UTC = dt.timezone.utc


def _ts(day: int, hour: int = 21) -> dt.datetime:
    return dt.datetime(2024, 3, day, hour, 0, tzinfo=UTC)


@pytest.fixture()
def runner(tmp_path):
    cfg = load_config(REPO / "configs/business_mvp_demo.yaml")
    clock = {"now": _ts(1)}
    r = ContinuousMockRunner(config=cfg, state_dir=tmp_path / "guard",
                             clock=lambda: clock["now"])
    r.bind_dataset("a" * 32)
    r._clock = clock   # test handle
    yield r
    r.close()


def _decision(weights: dict[str, str], asof: dt.datetime) -> DecisionOutput:
    alloc = tuple(AllocationItem(symbol=s, weight=Decimal(w))
                  for s, w in sorted(weights.items()))
    cash = Decimal("1") - sum(Decimal(w) for w in weights.values())
    target = TargetPortfolio(
        account_id="MOCK-ACCT-001", allocation=alloc, cash_weight=cash,
        risk_budget_id="BUSINESS_DEMO_RISK_BUDGET", timestamp=asof)
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id="guard_test",
        target=target, no_trade_reasons=(), candidate_scores={},
        rationale="cash guard test", decision_hash="c" * 32)


class TestFeeReserveAndBudgetCap:
    def test_exact_deployment_never_lands_negative_cash(self, runner):
        """Two half-legs at exact deployment: the second buy MUST be capped
        by ``cash - fee`` so the ledger never records negative cash.

        Current (pre-fix) behavior: leg2 sizes 50 shares / 20000 notional
        against cash 19999, fills at the decision price and leaves cash
        at -2.00 (20000 cost + 1 fee against 19999)."""
        marks = {"SPY": Decimal("400.00"), "QQQ": Decimal("400.00")}
        out = runner.step(asof=_ts(1), decision=_decision(
            {"SPY": "0.5", "QQQ": "0.5"}, _ts(1)),
            marks=marks, next_opens=dict(marks))
        cash = runner._stack.ledger.cash
        assert cash >= 0, f"ledger cash went negative: {cash}"
        report = runner._stack.ledger.conservation_report()
        assert report["ok"] is True
        # leg1 fills whole; leg2 is the capped one
        notionals = [o.order_notional_usd for o in out
                     if o.outcome_state == "FILLED"]
        assert notionals == [Decimal("20000.00"), Decimal("19600.00")]
        assert runner.cycle_records[-1]["skipped"] == []

    def test_buy_that_cannot_afford_one_share_is_skipped_with_reason(
            self, runner):
        """cash == price == delta exactly: base sizing wants 1 share but the
        fee reserve leaves the budget below one share — the leg is skipped
        with INSUFFICIENT_CASH_FOR_BUY, no order, cash untouched."""
        runner._stack.ledger.cash = Decimal("400")   # == one QQQ share
        marks = {"QQQ": Decimal("400.00")}
        out = runner.step(asof=_ts(1),
                          decision=_decision({"QQQ": "1.0"}, _ts(1)),
                          marks=marks, next_opens=dict(marks))
        assert out == []
        assert runner._stack.ledger.cash == Decimal("400")
        rec = runner.cycle_records[-1]
        assert rec["skipped"] == [
            {"symbol": "QQQ", "reason": "INSUFFICIENT_CASH_FOR_BUY"}]
        assert rec["action"] == "NO_CHANGE"

    def test_dust_and_missing_price_legs_are_recorded(self, runner):
        """Sub-dust deltas and legs without a decision price are recorded
        in the cycle record instead of vanishing silently."""
        marks = {"SPY": Decimal("400.00")}   # no QQQ mark on purpose
        out = runner.step(asof=_ts(1), decision=_decision(
            {"SPY": "0.0001", "QQQ": "0.5"}, _ts(1)),
            marks=marks, next_opens=dict(marks))
        assert out == []
        rec = runner.cycle_records[-1]
        assert rec["skipped"] == [
            {"symbol": "QQQ", "reason": "NO_DECISION_PRICE"},
            {"symbol": "SPY", "reason": "DUST_DELTA"},
        ]
