"""Regression cases for decision-time cash reservations and fill reconciliation."""
import datetime as dt
from dataclasses import replace
from decimal import Decimal as D

import pytest

from trading_lab.business.research_execution import ResearchEngine
from trading_lab.backtest.engine import BacktestError
from trading_lab.business.research import (
    CurveRecorder, curve_metrics, run_binary_target, run_buy_hold,
)
from trading_lab.contracts import AdjustmentKind, MarketBar


def engine(opens, *, symbols=("SPY",), volumes=None, delay=1, cash="1000"):
    def series(symbol):
        for day, opening in enumerate(opens):
            ts = dt.datetime(2025, 1, 2, 20, tzinfo=dt.timezone.utc) + dt.timedelta(days=day)
            yield MarketBar(
                asset_id=symbol, ts_event_utc=ts, ts_available_utc=ts,
                interval="1Day", open=D(opening), close=D("100"),
                high=max(D(opening), D("100")), low=min(D(opening), D("100")),
                volume=D(volumes[day] if volumes else 1000000),
                source="FAKE_TRANSPORT", adjustment=AdjustmentKind.RAW,
                quality="SYNTHETIC")

    eng = ResearchEngine(bars={s: list(series(s)) for s in symbols},
                         initial_cash=D(cash), seed=0)
    eng.execution = replace(eng.execution, order_delay_bars=delay)
    return eng


def binary(eng, off=()):
    rec = CurveRecorder(eng)
    result = run_binary_target(eng, symbol="SPY", record=rec, warmup=1,
                               signal=lambda closes, ts: len(closes) not in off)
    assert eng.conservation_report()["ok"]
    assert eng.account.cash_available == eng.unreserved_cash >= 0
    assert [s[0] for s in rec.stamps] == list(eng.timeline)
    return result


def test_decision_is_blind_to_open_gap_and_fills_only_whole_affordable_shares():
    normal = engine([100, 100])
    gap = engine([100, 150])
    binary(normal)
    stats = binary(gap)
    assert normal.events[0] == gap.events[0]
    assert gap.events[0].qty == 9
    assert gap.account.positions["SPY"] == 6
    assert stats["cash_resizes"] == 1 and not stats["rejects"]
    assert gap.events[-1].detail == "cash_limit_residual"
    assert gap.events[-1].qty == 3
    assert gap.account.cash_available == D("97.65")


def test_fixed_quantity_keeps_strict_rejection():
    eng = engine([100, 150])
    eng.submit(decision_at=eng.timeline[0], symbol="SPY", side="buy", qty=D(9))
    eng.run_to_end()
    assert eng.events[-1].kind == "REJECT"
    assert eng.account.cash_available == 1000


def test_unaffordable_open_retries_only_if_signal_still_on():
    eng = engine([100, 1500, 100])
    stats = binary(eng)
    assert stats["unfilled"] == 1 and stats["fills"] == 1
    assert stats["decisions"] == 2 and stats["held_at_end"]
    eng = engine([100, 1500, 100])
    assert not binary(eng, off=(2, 3))["held_at_end"]
    assert not any(e.kind == "FILL" for e in eng.events)


def test_partial_entry_and_exit_and_unsettled_reentry():
    eng = engine([100] * 9, volumes=[500, 20, 500, 30, 500, 500, 500, 500, 500])
    stats = binary(eng, off=(3, 4))
    fills = [e for e in eng.events if e.kind == "FILL"]
    assert [e.qty for e in fills] == [2, 7, 3, 6, 9]
    assert stats["settlement_waits"] == 2
    assert fills[-1].ts == eng.timeline[7]
    assert stats["held_at_end"] and stats["rejects"] == 0


def test_delayed_order_is_not_duplicated_and_end_cancel_is_not_a_position():
    eng = engine([100] * 5, delay=3)
    assert binary(eng)["decisions"] == 1
    eng = engine([100] * 2, delay=3)
    result = binary(eng)
    assert result["end_cancels"] == 1
    assert result["target_at_end"] and not result["held_at_end"]
    assert eng.unreserved_cash == 1000


def test_two_sleeves_never_spend_the_other_reservation():
    eng = engine([100, 200], symbols=("SPY", "QQQ"))
    ts = eng.timeline[0]
    eng.submit(decision_at=ts, symbol="QQQ", side="buy", qty=D(5), cash_limit=D(400))
    assert eng.unreserved_cash == 600
    with pytest.raises(BacktestError, match="unreserved"):
        eng.submit(decision_at=ts, symbol="SPY", side="buy", qty=D(5), cash_limit=D(601))
    eng.submit(decision_at=ts, symbol="SPY", side="buy", qty=D(5), cash_limit=D(600))
    assert eng.unreserved_cash == 0
    eng.run_to_end()
    assert eng.account.positions == {"QQQ": D(1), "SPY": D(2)}
    assert eng.unreserved_cash == eng.account.cash_available
    assert eng.conservation_report()["ok"]


def test_buy_hold_counts_entry_fees_and_uses_same_capital_and_unique_stamps():
    eng = engine([100, 125, 125], symbols=("SPY", "QQQ"))
    rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=("SPY", "QQQ"), record=rec)
    assert [s[0] for s in rec.stamps] == list(eng.timeline)
    result = curve_metrics(rec.stamps, initial_cash=D(1000))
    assert result["period_start_equity"] == "1000.00"
    assert result["fees_usd"] == "2.00"
    assert result["turnover_pct"] != "0.00"
    assert curve_metrics(rec.stamps[1:], initial_cash=D(1000))["fees_usd"] == "0.00"
    with pytest.raises(ValueError, match="strictly increase"):
        rec.stamp(eng.timeline[-1])


def test_unaffordable_decision_is_accounted_without_fabricating_orders():
    stats = binary(engine([100] * 4, cash="99"))
    assert stats["decisions"] == 0 and stats["below_minimum"] == 4
    assert not stats["held_at_end"]


def test_fixed_order_cannot_spend_another_orders_reserved_cash():
    eng = engine([100, 100], symbols=("SPY", "QQQ"))
    eng.submit(decision_at=eng.timeline[0], symbol="SPY", side="buy", qty=D(8))
    eng.submit(decision_at=eng.timeline[0], symbol="QQQ", side="buy",
               qty=D(5), cash_limit=D(600))
    eng.run_to_end()
    assert eng.events[-2].detail == "insufficient unreserved cash"
    assert eng.account.positions == {"QQQ": D(5)}
    assert eng.conservation_report()["ok"]


def test_registered_and_compiled_signals_both_recover_from_failed_entry():
    from trading_lab.research_agent.validate import run_factor_rule
    from trading_lab.research_agent.dsl import CompiledRule, run_dsl_rule

    def run(compiled):
        eng = engine([100] * 21 + [1500, 100])
        rec = CurveRecorder(eng)
        if compiled:
            rule = CompiledRule(hypothesis=None, factor_name="constant",
                                statement="test", warmup_closes=21,
                                should_hold=lambda values: True, description="test")
            stats = run_dsl_rule(eng, symbol="SPY", rule=rule, record=rec)
        else:
            stats = run_factor_rule(eng, symbol="SPY", factor_name="realized_vol_20d",
                                    record=rec)
        assert stats["unfilled"] == 1 and stats["held_at_end"]
        assert len(rec.stamps) == len(eng.timeline)
        return eng.output_digest()
    assert run(True) == run(False)


def test_adjusted_sign_test_uses_whole_family_and_rejects_bad_pairs():
    from scripts.replay_research_cash import paired_months

    a = {dt.date(2024, m, 1): 0.02 for m in range(1, 13)}
    b = dict.fromkeys(a, 0.01)
    stats = paired_months(a, b)
    assert stats["adjusted_p"] == pytest.approx(20 / 4096)
    assert stats["status"] == "FLAG"
    assert paired_months(b, a)["status"] == "NO_FLAG"
    assert paired_months(a, a)["status"] == "INCONCLUSIVE"
    b.pop(next(iter(b)))
    assert paired_months(a, b)["status"] == "INCONCLUSIVE"
