"""REALTIME_SDK_ADAPTER_GATE: the real adapter class drives the full
round-1 pipeline across two offline sessions, plus the authorization
refusal matrix. Numbers here are the numbers the demo/evidence script
re-derives.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.market_gateway.adapter_gate_scenario import run_adapter_gate
from trading_lab.data.dev_root import DevStateRoot


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def test_adapter_gate(state_root: DevStateRoot) -> None:
    summary = run_adapter_gate(state_root)

    assert summary["offline"] is True
    assert summary["sdk_lock"] == "0.45.0"

    day1 = summary["day1"]
    assert day1["stats"]["connects"] == 1
    assert day1["stats"]["reconnects"] == 0
    assert day1["stats"]["messages"] == 22   # auth + 20 bars + 1 correction
    monitor = day1["monitor"]
    assert monitor["bars_ingested"] == 20
    assert monitor["revisions"] == 1         # the late correction
    assert monitor["duplicates"] == 0
    assert monitor["refusals_premature"] == 0
    assert monitor["malformed_refused"] == 0
    coverage = day1["coverage"]
    assert coverage["expected_total"] == 390
    assert coverage["backfilled"] == 760     # 380 min x 2 symbols
    assert coverage["requests_spent"] == 2
    assert coverage["covered_minutes"] == {"SPY": 390, "QQQ": 390}
    assert coverage["backfill_error"] is None
    assert day1["sdk_closed_at_session_end"] is True
    assert day1["backfill_requests"] == 2
    # collector saw live minutes 0..9 → watermark = minute 9's close
    assert day1["checkpoint_watermarks"] == {
        "SPY": "2026-12-08T14:40:00+00:00",
        "QQQ": "2026-12-08T14:40:00+00:00",
    }

    day2 = summary["day2"]
    assert day2["restored_from_checkpoint"] is True
    assert day2["restored_watermarks"] == day1["checkpoint_watermarks"]
    assert day2["monitor_bars_ingested"] == 12   # 6 min x 2 symbols
    coverage2 = day2["coverage"]
    assert coverage2["backfilled"] == 768        # 384 min x 2 symbols
    assert coverage2["covered_minutes"] == {"SPY": 390, "QQQ": 390}

    matrix = summary["refusal_matrix"]
    assert matrix["expired"] == "AUTH_EXPIRED"
    assert matrix["revoked"] == "AUTH_REVOKED"
    assert matrix["scope_widen"] == "SCOPE_VIOLATION"
    assert matrix["receipt_mismatch"] == "SUBSCRIPTION_MISMATCH"
    assert matrix["four29_daily"] == "FOUR29_DAILY_STOP"


def test_adapter_gate_scenario_state_isolated(state_root: DevStateRoot) -> None:
    first = run_adapter_gate(state_root)
    second = run_adapter_gate(state_root)
    assert first["day1"]["stats"] == second["day1"]["stats"]
    assert first["refusal_matrix"] == second["refusal_matrix"]
