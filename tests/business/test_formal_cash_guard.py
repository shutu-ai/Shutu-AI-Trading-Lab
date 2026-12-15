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
import hashlib
import json
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest

from trading_lab.business.config import load_config
from trading_lab.business.continuous import ContinuousMockRunner
from trading_lab.business.daily import DailyWorkflow
from trading_lab.business.mockexec import FILL_BLOCKED_OVERDRAFT_GUARD
from trading_lab.business.series import QUALITY_PIT_ASSUMED_NEXT_OPEN
from trading_lab.business.snapshot_source import (
    ADMISSION_RESTRICTED, COLLECTED_STATUS, LICENSE_UNVERIFIED,
    MANIFEST_SCHEMA, NAMESPACE_MARKER, PIT_LEVEL_ASSUMED, SOURCE_PROBE,
    TRANSPORT_MODE_PROBE)
from trading_lab.business.types import DecisionOutput
from trading_lab.contracts import (
    AdjustmentKind, AllocationItem, MarketBar, TargetPortfolio)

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


# ---------------------------------------------------------------------------
# Directive 2026-12-15 §5 成交时缩量 + 订单终结: a fill is sized to what
# the ledger cash affords at the REAL fill price; the unaffordable
# remainder terminates (CANCELLED), never a stuck-ACKED order; a fill
# that cannot afford one share blocks before any book write AND
# terminates the order.
# ---------------------------------------------------------------------------

class TestFillTimeShrinkAndTermination:
    def test_gap_up_buy_shrinks_to_affordable_at_fill_price(self, runner):
        """The order sized at the decision price meets a gap-up fill price:
        the affordable portion fills at the REAL price, cash stays >= 0,
        conservation holds, and the outcome is a fill (never a block)."""
        marks = {"QQQ": Decimal("400.00")}
        out = runner.step(asof=_ts(1),
                          decision=_decision({"QQQ": "1.0"}, _ts(1)),
                          marks=marks, next_opens={"QQQ": Decimal("420.00")})
        ledger = runner._stack.ledger
        # A2 decision-time cap: 99 shares / 39600 USD; fill at 420:
        # affordable = floor((40000-1)/420) = 95 -> 95*420 + 1 fee
        assert ledger.cash == Decimal("99.00")
        assert ledger.positions == {"QQQ": Decimal("95")}
        assert ledger.conservation_report()["ok"] is True
        filled = [o for o in out if o.fill_qty is not None]
        assert len(filled) == 1
        assert filled[0].fill_qty == Decimal("95")
        assert filled[0].fill_price == Decimal("420.00")
        assert any("fill_time_shrink:" in n for n in filled[0].notes), \
            "the shrink must be disclosed in the outcome notes"
        assert all(o.outcome_state != FILL_BLOCKED_OVERDRAFT_GUARD
                   for o in out), \
            "an affordable portion must fill, not block"

    def test_unaffordable_fill_blocks_and_terminates_the_order(self, runner):
        """A fill that cannot afford ONE share blocks the fill AND
        terminates the order — no ACKED-stuck remainder, no book write."""
        runner._stack.ledger.cash = Decimal("400.00")
        marks = {"QQQ": Decimal("100.00")}
        out = runner.step(asof=_ts(1),
                          decision=_decision({"QQQ": "1.0"}, _ts(1)),
                          marks=marks, next_opens={"QQQ": Decimal("500.00")})
        # decision-time: budget 399 -> 3 shares ordered (300 USD);
        # fill at 500: affordable = floor(399/500) = 0 -> block + terminate
        blocked = [o for o in out
                   if o.outcome_state == FILL_BLOCKED_OVERDRAFT_GUARD]
        assert len(blocked) == 1
        assert blocked[0].risk_reasons[0].startswith("OVERDRAFT_GUARD:")
        assert any("order_terminal=CANCELLED" in n
                   for n in blocked[0].notes), \
            "the blocked order must terminate"
        lookup = runner._stack.fake_broker.get_order(
            blocked[0].client_order_id)
        assert lookup.found and lookup.state == "CANCELLED", \
            "the broker order must reach the CANCELLED terminal state"
        assert runner._stack.ledger.fill_log == []
        assert runner._stack.ledger.cash == Decimal("400.00")


# ---------------------------------------------------------------------------
# A3 (residual): the sell leg is never blocked; the DailyWorkflow layer
# counts a shrunk fill as a fill and a blocked fill as a refusal.
# ---------------------------------------------------------------------------

_GUARD_SESSION_DATES = [dt.date(2024, 1, d) for d in (2, 3, 4)]


def _guard_bar(symbol: str, index: int, close: Decimal) -> MarketBar:
    session_date = _GUARD_SESSION_DATES[index - 1]
    return MarketBar(
        asset_id=symbol,
        ts_event_utc=dt.datetime.combine(session_date, dt.time(21, 0),
                                         tzinfo=UTC),
        ts_available_utc=dt.datetime.combine(
            session_date + dt.timedelta(days=1), dt.time(13, 30),
            tzinfo=UTC),
        interval="1Day",
        open=close, high=close + Decimal("1.00"),
        low=close - Decimal("1.00"), close=close,
        volume=Decimal("1000000"), source=SOURCE_PROBE,
        adjustment=AdjustmentKind.RAW,
        quality=QUALITY_PIT_ASSUMED_NEXT_OPEN,
    )


def _write_gap_snapshot(root: Path) -> Path:
    """SPY closes 400 then opens/closes 500 next session: a +25% gap
    between the decision mark and the fill price."""
    specs = {
        "SPY": [_guard_bar("SPY", 1, Decimal("400.00")),
                _guard_bar("SPY", 2, Decimal("500.00")),
                _guard_bar("SPY", 3, Decimal("500.00"))],
        "QQQ": [_guard_bar("QQQ", i, Decimal("300.00")) for i in (1, 2, 3)],
    }
    root.mkdir(parents=True, exist_ok=True)
    all_dates = [b.ts_event_utc.date() for bars in specs.values()
                 for b in bars]
    symbols: dict[str, object] = {}
    for symbol, bars in specs.items():
        directory = root / symbol
        directory.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
        bars_path = directory / "bars.jsonl"
        bars_path.write_text(payload, encoding="utf-8")
        symbols[symbol] = {"row_count": len(bars),
                           "bars_sha256": hashlib.sha256(
                               bars_path.read_bytes()).hexdigest()}
    manifest: dict[str, object] = {
        "schema": MANIFEST_SCHEMA, "status": COLLECTED_STATUS,
        "namespace": NAMESPACE_MARKER,
        "window": {"start": min(all_dates).isoformat(),
                   "end": max(all_dates).isoformat()},
        "transport": {"mode": TRANSPORT_MODE_PROBE, "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "NYSE-2017-2025-TEST-v1",
                            "hash": "a" * 64, "hash_frozen": "b" * 64},
        "symbols": symbols,
        "license": {"status": LICENSE_UNVERIFIED},
        "pit": {"level": PIT_LEVEL_ASSUMED,
                "rule": "daily_close_available_next_open"},
        "admission": {"status": ADMISSION_RESTRICTED},
    }
    (root / "collection_manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return root


class TestOverdraftGuard:
    def test_sell_fill_never_blocked(self, runner):
        """Sells release cash — the guard is buy-side only, even on a gap."""
        runner._stack.ledger.cash = Decimal("10.00")
        runner._stack.ledger.positions = {"QQQ": Decimal("100")}
        marks = {"QQQ": Decimal("400.00")}
        out = runner.step(asof=_ts(1),
                          decision=_decision({}, _ts(1)),
                          marks=marks, next_opens={"QQQ": Decimal("300.00")})
        # a gap-down sell fills 30000 USD of the 40000 sealed order ->
        # PARTIALLY_FILLED is the honest broker state; never blocked
        assert any(o.outcome_state in ("FILLED", "PARTIALLY_FILLED")
                   for o in out), "sell leg was blocked"
        # 10 + 100 x 300 - 1 fee
        assert runner._stack.ledger.cash == Decimal("30009.00")

    def test_daily_record_counts_shrunk_fill_as_fill(self, tmp_path: Path):
        """Directive 2026-12-15 §5: the workflow counts a shrunk fill as a
        FILL (the executed portion) — the SPY gap-up (400 -> 500) fills
        the affordable 79 shares at the real price and the order
        terminates; the day is NOT a refusal day."""
        snapshot = _write_gap_snapshot(tmp_path / "snapshot")

        def _asof(i: int) -> dt.datetime:
            return dt.datetime.combine(_GUARD_SESSION_DATES[i - 1],
                                       dt.time(21, 0), tzinfo=UTC)

        @contextmanager
        def wf_ctx() -> Iterator[DailyWorkflow]:
            wf = DailyWorkflow.open(
                config=load_config(REPO / "configs/business_mvp_demo.yaml"),
                snapshot_dir=snapshot, state_dir=tmp_path / "state")
            try:
                yield wf
            finally:
                wf.close()

        with wf_ctx() as wf:
            pending = wf.apply_decision(
                asof=_asof(2), decision=_decision({"SPY": "1.0"}, _asof(2)))
            assert pending.record["decision_status"] == "PENDING"
            executed = wf.run_daily_cycle(asof=_asof(3))
        rec = executed.record
        block = rec["execution"][0]
        assert block["fills"] == 1 and block["refusals"] == 0, \
            "the affordable portion counts as a fill, not a refusal"
        assert rec["cash"] == "499.00"          # 40000 - 79*500 - 1 fee
        assert Decimal(str(rec["positions"]["SPY"])) == 79
        assert not any(r.startswith("FILL_BLOCKED_OVERDRAFT_GUARD")
                       for r in rec["reasons"])
