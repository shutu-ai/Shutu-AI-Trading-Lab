"""R6 B线 tests: executable portfolio rebalancing for the learning-blend
account.

The preregistered rule: an order is warranted only when |target weight
- current weight| >= REBALANCE_BAND (0.05); inside the band the current
weight is kept. The verification test proves the rebalance order flows
through the REAL engine chain (RiskEngine -> OMS -> FakeBroker via
DailyWorkflow.apply_decision), is normally processed by risk and OMS,
and that capital stays conserved with the engine's own fee rate — never
an assumed-free trade. Temp dirs + synthetic snapshot; zero network.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT,
           REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.business.config import load_config  # noqa: E402
from trading_lab.business.daily import DailyWorkflow  # noqa: E402
from trading_lab.business.mockexec import MOCK_COMMISSION_PER_FILL  # noqa: E402
from trading_lab.business.series import QUALITY_PIT_ASSUMED_NEXT_OPEN  # noqa: E402
from trading_lab.business.snapshot_source import (  # noqa: E402
    ADMISSION_RESTRICTED,
    COLLECTED_STATUS,
    LICENSE_UNVERIFIED,
    MANIFEST_SCHEMA,
    NAMESPACE_MARKER,
    PIT_LEVEL_ASSUMED,
    SOURCE_PROBE,
    TRANSPORT_MODE_PROBE,
)
from trading_lab.business.types import DecisionOutput  # noqa: E402
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
from trading_lab.strategy_learning.blend import build_blend_decision  # noqa: E402
from trading_lab.strategy_learning.rebalance import (  # noqa: E402
    REBALANCE_BAND,
    band_rebalance_target,
    current_weights,
    rebalance_gaps,
)

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# synthetic snapshot (consecutive sessions so pending drains next session)
# ---------------------------------------------------------------------------

N_SESSIONS = 260
SESSION_DATES = [dt.date(2024, 1, 2) + dt.timedelta(days=i)
                 for i in range(N_SESSIONS)]


def _spy_close(i: int) -> Decimal:
    import math
    v = 100 + 0.4 * i + 6.0 * math.sin(i / 3.1) + 2.0 * math.cos(i / 1.7)
    return Decimal(str(round(v, 4)))


def _qqq_close(i: int) -> Decimal:
    import math
    v = 50 + 0.3 * i + 3.0 * math.sin(i / 2.3)
    return Decimal(str(round(v, 4)))


def _bar(symbol: str, session: dt.date, close: Decimal) -> MarketBar:
    ts = dt.datetime.combine(session, dt.time(21, 0), tzinfo=UTC)
    return MarketBar(
        asset_id=symbol, ts_event_utc=ts,
        ts_available_utc=dt.datetime.combine(
            session + dt.timedelta(days=1), dt.time(13, 30), tzinfo=UTC),
        interval="1Day", open=close, high=close + Decimal("1.00"),
        low=close - Decimal("1.00"), close=close, volume=Decimal("1000000"),
        source=SOURCE_PROBE, adjustment=AdjustmentKind.RAW,
        quality=QUALITY_PIT_ASSUMED_NEXT_OPEN)


def _write_snapshot(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    symbols: dict[str, object] = {}
    for symbol, closer in (("SPY", _spy_close), ("QQQ", _qqq_close)):
        bars = [_bar(symbol, d, closer(i))
                for i, d in enumerate(SESSION_DATES)]
        directory = root / symbol
        directory.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
        bars_path = directory / "bars.jsonl"
        bars_path.write_text(payload, encoding="utf-8")
        symbols[symbol] = {
            "row_count": len(bars),
            "bars_sha256": hashlib.sha256(
                bars_path.read_bytes()).hexdigest()}
    manifest: dict[str, object] = {
        "schema": MANIFEST_SCHEMA,
        "status": COLLECTED_STATUS,
        "namespace": NAMESPACE_MARKER,
        "window": {"start": SESSION_DATES[0].isoformat(),
                   "end": SESSION_DATES[-1].isoformat()},
        "transport": {"mode": TRANSPORT_MODE_PROBE,
                      "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "NYSE-TEST-v1",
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


@pytest.fixture()
def snapshot(tmp_path: Path) -> Path:
    return _write_snapshot(tmp_path / "snapshot")


def session_asof(index: int) -> dt.datetime:
    """Decision instant for the i-th (0-based) session: its close UTC.
    The bar of session i is available session i+1 13:30 UTC, so the PIT
    marks at this instant are session i-1's closes."""
    return dt.datetime.combine(SESSION_DATES[index], dt.time(21, 0),
                               tzinfo=UTC)


def pit_marks(index: int) -> dict[str, Decimal]:
    """PIT marks at ``session_asof(index)``: session index-1's closes."""
    return {"SPY": _spy_close(index - 1), "QQQ": _qqq_close(index - 1)}


CONFIG = load_config(REPO_ROOT / "configs" / "business_mvp_demo.yaml")

#: 90% into the fixed B1 legs (SPY 45 / QQQ 45 / cash 10) — the 10% cash
#: buffer keeps BOTH entry buys clear of the settled-funds rule even
#: after the first leg's commission, so the entry is deterministic.
BLEND_WEIGHTS = {"B1_buy_hold_50_50": 0.9}


def _blend_decision(index: int, *, applied=None) -> DecisionOutput:
    return build_blend_decision(
        BLEND_WEIGHTS, version="test-version-0001",
        marks=pit_marks(index),
        spy_closes=[_spy_close(i) for i in range(index)],
        asof=session_asof(index), applied_weights=applied,
        source="historical_replay")


def _no_trade_decision(index: int) -> DecisionOutput:
    """Drain-only cycle: executes any reachable pending, records
    NO_TRADE, never creates a new pending."""
    return DecisionOutput(
        asof_utc=session_asof(index), chosen_strategy_id=None, target=None,
        no_trade_reasons=("DRAIN_CYCLE",), candidate_scores={},
        rationale="drain-only cycle (no new target)",
        decision_hash="0" * 64)


# ---------------------------------------------------------------------------
# 1. the band rule (pure)
# ---------------------------------------------------------------------------


class TestBandRule:
    def test_gap_at_band_trades(self):
        target = band_rebalance_target(
            {"SPY": Decimal("0.55")}, {"SPY": Decimal("0.50")})
        assert target["SPY"] == Decimal("0.55")   # 0.05 >= band: move

    def test_gap_inside_band_pins_current(self):
        target = band_rebalance_target(
            {"SPY": Decimal("0.54")}, {"SPY": Decimal("0.50")})
        assert target["SPY"] == Decimal("0.50")   # 0.04 < band: keep

    def test_new_position_below_band_never_opens(self):
        assert band_rebalance_target({"QQQ": Decimal("0.04")}, {}) \
            == {"QQQ": Decimal("0")}

    def test_new_position_at_band_opens(self):
        assert band_rebalance_target({"QQQ": Decimal("0.05")}, {}) \
            == {"QQQ": Decimal("0.05")}

    def test_full_exit_at_band(self):
        assert band_rebalance_target({}, {"QQQ": Decimal("0.30")}) \
            == {"QQQ": Decimal("0")}

    def test_band_constant_is_preregistered_value(self):
        assert REBALANCE_BAND == Decimal("0.05")

    def test_gaps_disclose_every_symbol(self):
        gaps = rebalance_gaps({"SPY": Decimal("0.5"), "QQQ": Decimal("0.4")},
                              {"SPY": Decimal("0.4")})
        assert gaps == {"SPY": Decimal("0.1"), "QQQ": Decimal("0.4")}

    def test_current_weights_from_positions(self):
        marks = {"SPY": Decimal("100"), "QQQ": Decimal("50")}
        w = current_weights({"SPY": Decimal("1"), "QQQ": Decimal("2")},
                            marks, Decimal("400"))
        assert w == {"SPY": Decimal("0.25"), "QQQ": Decimal("0.25")}

    def test_current_weights_refuse_unmarked_held_symbol(self):
        with pytest.raises(ValueError, match="mark"):
            current_weights({"SPY": Decimal("1")}, {}, Decimal("100"))

    def test_current_weights_refuse_nonpositive_equity(self):
        with pytest.raises(ValueError, match="equity"):
            current_weights({}, {"SPY": Decimal("1")}, Decimal("0"))


# ---------------------------------------------------------------------------
# 2. THE verification test: the rebalance order through the REAL engine
#    (RiskEngine -> OMS -> FakeBroker), capital conserved, engine fees
# ---------------------------------------------------------------------------


class TestRebalanceThroughEngine:
    def test_rebalance_order_processed_by_risk_and_oms_conserved(
            self, snapshot: Path, tmp_path: Path):
        wf = DailyWorkflow.open(config=CONFIG, snapshot_dir=snapshot,
                                state_dir=tmp_path / "state"
                                / "learning_blend")
        # -- session A: first blend application (entry target PENDING) --
        rec_a = wf.apply_decision(asof=session_asof(50),
                                  decision=_blend_decision(50)).record
        assert rec_a["decision_status"] == "PENDING"
        # -- session A+1: drain-only -> entry fills at the next open --
        rec_b = wf.apply_decision(asof=session_asof(51),
                                  decision=_no_trade_decision(51)).record
        assert sum(b["fills"] for b in rec_b["execution"]) >= 2
        positions_after_entry = dict(wf.runner.ledger.positions)
        assert set(positions_after_entry) == {"SPY", "QQQ"}

        # -- session A+2: a NEW target moving the heavier leg by 0.06
        #    (>= band), the other pinned -> exactly ONE rebalance order --
        marks_52 = pit_marks(52)
        equity_52 = wf.runner.ledger.equity(marks_52)
        cur = current_weights(wf.runner.ledger.positions, marks_52,
                              equity_52)
        mover = "SPY" if cur["SPY"] >= cur["QQQ"] else "QQQ"
        keeper = "QQQ" if mover == "SPY" else "SPY"
        target2 = dict(cur)
        target2[mover] = (cur[mover] - Decimal("0.06")).quantize(
            Decimal("0.0001"))
        banded = band_rebalance_target(target2, cur)
        assert abs(banded[mover] - cur[mover]) >= REBALANCE_BAND
        assert banded[keeper] == cur[keeper]   # inside band: pinned
        rec_c = wf.apply_decision(asof=session_asof(52),
                                  decision=_blend_decision(
                                      52, applied=banded)).record
        assert rec_c["decision_status"] == "PENDING"
        # -- session A+3: drain-only -> the rebalance sell fills --
        rec_d = wf.apply_decision(asof=session_asof(53),
                                  decision=_no_trade_decision(53)).record
        filled_blocks = [b for b in rec_d["execution"] if b["outcomes"]]
        assert len(filled_blocks) == 1, "rebalance drained unexpectedly"
        block = filled_blocks[0]
        assert block["fills"] == 1 and block["refusals"] == 0
        # ONE order -> two outcome records: the submission (ACKED) and
        # the broker's real terminal state (FILLED)
        assert len(block["outcomes"]) == 2
        submit, outcome = block["outcomes"]
        assert submit["state"] == "ACKED"
        assert outcome["state"] == "FILLED"
        assert submit["intent_id"] == outcome["intent_id"]
        # risk and OMS processed the order NORMALLY — never bypassed:
        assert submit["risk_verdict"] == "APPROVE"
        assert not any(
            "REJECT" in r or "HALT" in r or "EXCEEDED" in r
            or "INSUFFICIENT" in r or "REFUSED" in r
            for r in submit["risk_reasons"]), submit["risk_reasons"]
        assert Decimal(outcome["fill_qty"]) > 0
        assert Decimal(outcome["fill_price"]) > 0

        # shares moved exactly where the band rule said:
        positions_after_rebalance = dict(wf.runner.ledger.positions)
        assert positions_after_rebalance[keeper] \
            == positions_after_entry[keeper]   # no order for the keeper
        assert positions_after_rebalance[mover] \
            < positions_after_entry[mover]     # the mover was sold

        # -- capital conservation: cash = initial - net notional - fees,
        #    fees == fills x the engine's own commission rate --
        summary = wf.close()
        ledger = summary["ledger"]
        assert ledger["ok"] is True, ledger
        fills_total = int(ledger["fills"])
        assert fills_total >= 3   # two entry legs + the rebalance leg
        assert Decimal(ledger["fees"]) == (
            MOCK_COMMISSION_PER_FILL * fills_total)
        assert Decimal(ledger["cash"]) == (
            Decimal(ledger["initial_cash"]) - Decimal(ledger["fees"])
            - sum((Decimal(f["notional"])
                   if f["side"] == "buy" else -Decimal(f["notional"]))
                  for f in wf.runner.ledger.fill_log))

    def test_inside_band_target_never_trades(
            self, snapshot: Path, tmp_path: Path):
        """Control: a target whose every gap is inside the band produces
        NO orders at all — the account is untouched and fees unchanged."""
        wf = DailyWorkflow.open(config=CONFIG, snapshot_dir=snapshot,
                                state_dir=tmp_path / "state"
                                / "learning_blend")
        wf.apply_decision(asof=session_asof(50),
                          decision=_blend_decision(50))
        wf.apply_decision(asof=session_asof(51),
                          decision=_no_trade_decision(51))
        fills_before = len(wf.runner.ledger.fill_log)
        assert fills_before >= 2

        # session 52: target 0.03 away from current on BOTH symbols
        marks = pit_marks(52)
        equity = wf.runner.ledger.equity(marks)
        cur = current_weights(wf.runner.ledger.positions, marks, equity)
        near = {s: (w - Decimal("0.03")).quantize(Decimal("0.0001"))
                for s, w in cur.items()}
        assert all(abs(near[s] - cur[s]) < REBALANCE_BAND for s in cur)
        banded = band_rebalance_target(near, cur)
        assert banded == cur   # band rule pins everything: no trade
        rec = wf.apply_decision(asof=session_asof(52),
                                decision=_blend_decision(
                                    52, applied=banded)).record
        assert rec["decision_status"] == "PENDING"
        drained = wf.apply_decision(asof=session_asof(53),
                                    decision=_no_trade_decision(53)).record
        assert all(b["fills"] == 0 and not b["outcomes"]
                   for b in drained["execution"])
        assert len(wf.runner.ledger.fill_log) == fills_before
        summary = wf.close()
        assert summary["ledger"]["ok"] is True
        assert Decimal(summary["ledger"]["fees"]) == (
            MOCK_COMMISSION_PER_FILL * fills_before)
