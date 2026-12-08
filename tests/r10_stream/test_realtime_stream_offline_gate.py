"""REALTIME_STREAM_OFFLINE_GATE: two-session offline integration drive.

Asserts the full A-line chain on one deterministic scenario: calendar
lifecycle, reconnect+resubscribe, duplicate/late-revision admission,
budget-capped close-sweep repair, cross-day checkpoint recovery, and
A3 aggregation/completeness over the merged two-day history. Numbers
here are the numbers the demo/evidence script re-derives.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.market_gateway.stream_gate_scenario import run_two_session_gate
from trading_lab.data.dev_root import DevStateRoot


@pytest.fixture
def state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def test_two_session_gate(state_root: DevStateRoot) -> None:
    summary = run_two_session_gate(state_root)

    assert summary["offline"] is True
    assert summary["sdk_lock"] == "0.45.0"

    day1 = summary["day1"]
    assert day1["stats"]["connects"] == 2
    assert day1["stats"]["reconnects"] == 1
    assert day1["stats"]["auth_timeouts"] == 0
    assert day1["stats"]["messages"] == 410   # 2+200 | drop | 2+200+4(dup/rev)+2(premature+future)
    monitor = day1["monitor"]
    assert monitor["bars_ingested"] == 400
    assert monitor["duplicates"] == 2
    assert monitor["revisions"] == 2
    assert monitor["refusals_premature"] == 2  # 1 premature + 1 future-stamped
    assert monitor["symbols_refused"] == 0
    coverage = day1["coverage"]
    assert coverage["expected_total"] == 390
    assert coverage["backfilled"] == 380        # 190 min x 2 symbols
    assert coverage["requests_spent"] == 2
    assert coverage["covered_minutes"] == {"SPY": 390, "QQQ": 390}
    assert coverage["still_missing"] == {"SPY": 0, "QQQ": 0}
    assert coverage["backfill_error"] is None
    assert day1["gaps_after_sweep"] == {"SPY": 0, "QQQ": 0}
    # collector only knows what flowed through it: minute 199's close
    assert day1["checkpoint_watermarks"] == {
        "SPY": "2026-12-07T17:50:00+00:00",
        "QQQ": "2026-12-07T17:50:00+00:00",
    }

    day2 = summary["day2"]
    assert day2["restored_from_checkpoint"] is True
    coverage2 = day2["coverage"]
    assert coverage2["expected_total"] == 390
    assert coverage2["backfilled"] == 200        # 100 min x 2 symbols
    assert coverage2["covered_minutes"] == {"SPY": 390, "QQQ": 390}

    assert summary["aggregation"] == {"5m": 156, "15m": 52, "30m": 26, "60m": 12}
    for symbol in ("SPY", "QQQ"):
        for day in ("day1", "day2"):
            report = summary["completeness"][symbol][day]
            assert report["expected_slots"] == 390
            assert report["present_slots"] == 390
            assert report["missing_keys"] == 0


def test_scenario_state_isolated(state_root: DevStateRoot) -> None:
    """Two consecutive runs must produce identical summaries (no
    module-level state leaking between drives)."""
    first = run_two_session_gate(state_root)
    second = run_two_session_gate(state_root)
    assert first["day1"]["stats"] == second["day1"]["stats"]
    assert first["aggregation"] == second["aggregation"]
