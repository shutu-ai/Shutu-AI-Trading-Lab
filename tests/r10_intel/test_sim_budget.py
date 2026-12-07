"""C线: isolated OFFLINE_SIMULATION budget ledger.

NOT the real BudgetLedger (no SQLite, no global paths): a JSONL ledger
where every line carries the OFFLINE_SIMULATION marker. Mirrors the
reserve/commit discipline so the money shape is honest without creating
a second real-call ledger bypass.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from trading_lab.intel.sim_budget import SimBudgetCaps, SimBudgetExceeded, SimBudgetLedger


class TestReserveAndCommit:
    def test_reserve_then_commit_roundtrip(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=Decimal("1.00"), max_calls=10))
        row_id = ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.01"))
        ledger.commit_actual(row_id, actual_cost=Decimal("0.008"), tokens=(120, 45))
        rows = ledger.rows()
        assert rows[-1]["state"] == "COMMITTED"
        assert rows[-1]["actual_cost_usd"] == "0.008"
        assert ledger.occupied_usd() == Decimal("0.008")

    def test_pending_occupies_estimate(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=Decimal("1.00"), max_calls=10))
        ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.05"))
        assert ledger.occupied_usd() == Decimal("0.05")

    def test_empty_ledger_occupied_is_zero(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=None, max_calls=0))
        assert ledger.occupied_usd() == Decimal("0")


class TestCaps:
    def test_total_cap_refusal_mid_sequence(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=Decimal("0.01"), max_calls=10))
        ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.008"))
        with pytest.raises(SimBudgetExceeded) as excinfo:
            ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.008"))
        assert excinfo.value.spent == Decimal("0.008")
        assert excinfo.value.cap == Decimal("0.01")

    def test_call_cap_refusal(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=None, max_calls=1))
        ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.001"))
        with pytest.raises(SimBudgetExceeded, match="CALL_CAP_REACHED"):
            ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.001"))

    def test_refused_reserve_writes_no_line(self, tmp_path):
        ledger = SimBudgetLedger(tmp_path / "sim_budget.jsonl",
                                 SimBudgetCaps(total_usd=Decimal("0.001"), max_calls=5))
        with pytest.raises(SimBudgetExceeded):
            ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.5"))
        assert len(ledger.rows()) == 0
        assert not (tmp_path / "sim_budget.jsonl").exists()


class TestSimulationHonesty:
    def test_every_persisted_line_carries_offline_simulation(self, tmp_path):
        path = tmp_path / "sim_budget.jsonl"
        ledger = SimBudgetLedger(path, SimBudgetCaps(total_usd=Decimal("1"), max_calls=5))
        rid = ledger.reserve(model="sim-llm-v0", est_cost=Decimal("0.01"))
        ledger.commit_actual(rid, actual_cost=Decimal("0.01"), tokens=(10, 5))
        lines = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
        assert lines
        assert all(l["simulation"] == "OFFLINE_SIMULATION" for l in lines)
