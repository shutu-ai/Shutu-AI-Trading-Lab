"""R11 D1 tests — group competition report aggregation math and
honest-null behavior on tiny synthetic book states (tmp_path only;
never touches the production state tree)."""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "scripts",):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

import run_group_competition_report as gcr  # noqa: E402

S1, S2, S3, S4 = "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"
REPORT_DATE = "2026-12-10"


# ------------------------------------------------------------- builders

def _outcome(state: str = "FILLED", qty: str | None = "30",
             price: str | None = "100.00", oid: str = "PAPER:T:BIZ1"):
    return {"client_order_id": oid, "state": state, "fill_qty": qty,
            "fill_price": price, "order_shares": qty,
            "risk_verdict": "APPROVE"}


def _cycle(session: str, equity: str | None, *, cash: str = "0.00",
           allocation: dict | None = None, cash_weight: str = "0.0",
           outcomes: list | None = None, refusals: int = 0,
           strategy: str = "s_fixed") -> dict:
    execution: list = []
    if outcomes or refusals:
        execution = [{
            "decision_session": session, "fill_session": session,
            "fills": sum(1 for o in outcomes or []
                         if o.get("state") == "FILLED"),
            "outcomes": outcomes or [], "refusals": refusals,
            "skipped_legs": {},
        }]
    return {
        "account_id": "T-ACCT",
        "action": "EXECUTED" if outcomes else "PENDING",
        "asof_date": session,
        "asof_utc": f"{session}T14:30:00+00:00",
        "cash": cash,
        "chosen_strategy": strategy,
        "decision_status": "PENDING",
        "equity": equity,
        "execution": execution,
        "positions": {},
        "session_date": session,
        "target": {"allocation": allocation or {},
                   "cash_weight": cash_weight},
        "workflow_version": "business-daily-v0.3",
    }


def _book_a_state() -> dict:
    """Group A book: 4 sessions, known cumulative/maxDD math, 2 fills."""
    return {
        "schema": "daily_workflow_state_v1",
        "account_id": "T-ACCT",
        "workflow_version": "business-daily-v0.3",
        "strategy_version": "V2",
        "halted": None,
        "completed_cycles": [
            _cycle(S1, "100000.00", cash="100000.00"),
            _cycle(S2, "101000.00", cash="500.00",
                   outcomes=[_outcome(),
                             _outcome(oid="PAPER:T:BIZ2"),
                             _outcome(state="ACKED", qty=None, price=None)]),
            _cycle(S3, "99000.00", cash="500.00", refusals=1),
            _cycle(S4, "100500.00", cash="500.00",
                   allocation={"QQQ": "0.3", "SPY": "0.7"},
                   cash_weight="0.05"),
        ],
        "blocked_cycles": [],
        "processed_sessions": [S1, S2, S3, S4],
        "exec": {"initial_cash": "100000.00", "cash": "500.00",
                 "positions": {"SPY": "1000"},
                 "fill_log": [{"symbol": "SPY", "side": "buy",
                               "qty": "1000", "price": "100.00",
                               "notional": "100000.00",
                               "commission": "1.00"}]},
        "tracker_prev_closes": {"SPY": "100.00"},
        "pending": [{"session_date": S4, "allocation": {"SPY": "0.6"},
                     "chosen_strategy_id": "s_fixed"}],
    }


def _book_c_state() -> dict:
    """Group C book: second cycle equity missing -> honest null metrics."""
    return {
        "schema": "daily_workflow_state_v1",
        "account_id": "T-ACCT",
        "halted": None,
        "completed_cycles": [
            _cycle(S1, "100000.00", cash="100000.00"),
            _cycle(S2, None, cash="100000.00"),
        ],
        "blocked_cycles": [{"asof_date": "2026-11-30", "equity": None}],
        "processed_sessions": [S1, S2],
        "exec": {"initial_cash": "100000.00", "cash": "100000.00",
                 "positions": {}, "fill_log": []},
        "tracker_prev_closes": {},
        "pending": [],
    }


def _write_book(root: Path, name: str, state: dict | str) -> None:
    book_dir = root / name
    book_dir.mkdir(parents=True, exist_ok=True)
    text = state if isinstance(state, str) else json.dumps(state)
    (book_dir / "daily_state.json").write_text(text, encoding="utf-8")


def _run(root: Path, tmp_path: Path, *,
         ops: Path | None = None) -> tuple[int, dict, str, str]:
    out = tmp_path / "out"
    argv = ["--state-root-dir", str(root), "--out-dir", str(out),
            "--report-date", REPORT_DATE]
    if ops is not None:
        argv += ["--ops-state-path", str(ops)]
    code = gcr.main(argv)
    stem = f"d1_competition_report_{REPORT_DATE}"
    json_text = (out / f"{stem}.json").read_text(encoding="utf-8")
    md_text = (out / f"{stem}.md").read_text(encoding="utf-8")
    return code, json.loads(json_text), json_text, md_text


# --------------------------------------------------------- series math

def test_metrics_cumulative_maxdd_and_dates():
    points, _, _ = gcr._equity_points(_book_a_state()["completed_cycles"])
    metrics, reason = gcr._metrics(points)
    assert reason is None
    assert metrics["cumulative_return"] == pytest.approx(0.005, abs=1e-9)
    # peak 101000 (S2) -> trough 99000 (S3): 99000/101000 - 1
    assert metrics["max_drawdown"]["value"] == pytest.approx(
        99000 / 101000 - 1, abs=1e-6)
    assert metrics["max_drawdown"]["peak_date"] == S2
    assert metrics["max_drawdown"]["trough_date"] == S3
    assert metrics["first_session"] == S1
    assert metrics["last_session"] == S4


def test_metrics_annualization_convention_is_geometric_252():
    points, _, _ = gcr._equity_points(_book_a_state()["completed_cycles"])
    metrics, _ = gcr._metrics(points)
    periods = len(points) - 1
    expected = (1.005) ** (gcr.TRADING_SESSIONS_PER_YEAR / periods) - 1
    assert metrics["annualization_observed_periods"] == periods
    assert metrics["annualization_quality"] == "LOW_SESSION_COUNT"
    assert metrics["annualized_return"] == pytest.approx(expected, abs=1e-6)


def test_metrics_single_point_is_honest_null():
    metrics, reason = gcr._metrics([(S1, Decimal("100"))])
    assert metrics is None
    assert reason is not None and "fewer than 2" in reason


def test_metrics_nonpositive_equity_is_honest_null():
    points = [(S1, Decimal("100")), (S2, Decimal("0"))]
    metrics, reason = gcr._metrics(points)
    assert metrics is None
    assert reason is not None and "non-positive" in reason


def test_equity_points_excludes_missing_equity_with_reason():
    points, reasons, duplicates = gcr._equity_points(
        _book_c_state()["completed_cycles"])
    assert [date for date, _ in points] == [S1]
    assert len(reasons) == 1 and "equity missing/unparsable" in reasons[0]
    assert duplicates == []


# ------------------------------------------------------ record readers

def test_trade_counts_and_paper_detection():
    counts = gcr._trade_counts(_book_a_state()["completed_cycles"])
    assert counts["filled_legs"] == 2
    assert counts["acked_unfilled_legs"] == 1
    assert counts["refusals"] == 1
    assert counts["paper_execution_observed"] is True


def test_crosscheck_match_mismatch_and_missing_mark():
    state = _book_a_state()
    cross, reason = gcr._crosscheck(state, gcr._last_cycle(
        state["completed_cycles"]))
    assert reason is None
    assert cross["within_tolerance"] is True
    assert cross["delta"] == pytest.approx(0.0, abs=1e-9)
    # now break the mark -> honest null with reason
    del state["tracker_prev_closes"]["SPY"]
    cross2, reason2 = gcr._crosscheck(state, gcr._last_cycle(
        state["completed_cycles"]))
    assert cross2 is None
    assert reason2 is not None and "SPY" in reason2


def test_current_and_pending_weights():
    weights, reason = gcr._current_weights(
        _book_a_state()["completed_cycles"])
    assert reason is None
    assert weights["allocation"] == {"QQQ": 0.3, "SPY": 0.7}
    assert weights["cash_weight"] == pytest.approx(0.05)
    pending, _ = gcr._pending_weights(_book_a_state())
    assert pending["allocation"] == {"SPY": 0.6}


# ------------------------------------------------------------ end-to-end

def test_end_to_end_report_groups_nulls_and_markdown(tmp_path: Path):
    root = tmp_path / "shadow"
    _write_book(root, "core_satellite_70_30", _book_a_state())
    _write_book(root, "learning_blend", _book_c_state())
    _write_book(root, "mystery_book", "{not json")
    code, payload, json_text, md_text = _run(root, tmp_path)

    assert code == gcr.EXIT_OK
    books = {b["book"]: b for b in payload["books"]}
    assert books["core_satellite_70_30"]["group"] == "A_fixed_quant"
    assert books["learning_blend"]["group"] == "C_adaptive"
    assert books["mystery_book"]["group"] == "unmapped"
    assert books["mystery_book"]["read_ok"] is False
    assert books["mystery_book"]["read_error"] is not None

    # honest nulls: learning_blend cannot produce a return series
    lb = books["learning_blend"]
    assert lb["cumulative_return"] is None
    assert "fewer than 2" in lb["metrics_null_reason"]
    assert lb["equity_points_excluded"] == 1
    assert any("equity missing" in r for r in lb["exclusion_reasons"])

    # group mapping: B explicitly missing, never fabricated
    groups = {g["group"]: g for g in payload["group_mapping"]}
    assert groups["B_c3_bridged"]["present"] is False
    assert groups["B_c3_bridged"]["books"] == []
    assert "MISSING" in groups["B_c3_bridged"]["caveat"]
    assert "NOT fabricated" in groups["B_c3_bridged"]["caveat"]

    # fairness: common sessions + equal initial cash -> A-vs-C valid
    fairness = payload["comparison_fairness"]
    assert fairness["common_sessions"]["count"] == 2
    assert fairness["initial_cash_equal"] is True
    assert fairness["a_vs_c_comparison"] is not None
    assert "VALID" in fairness["a_vs_c_comparison"]

    # crosscheck matched for book A
    assert books["core_satellite_70_30"]["last_equity_crosscheck"][
        "within_tolerance"] is True

    # markdown carries the table, the missing-group caveat and the nulls
    assert "| book | group | sessions |" in md_text
    assert "core_satellite_70_30" in md_text
    assert "B_c3_bridged" in md_text and "MISSING" in md_text
    assert "Honest nulls" in md_text
    assert "fewer than 2" in md_text
    assert json_text == json.dumps(payload, indent=2) + "\n"


def test_report_is_deterministic(tmp_path: Path):
    root = tmp_path / "shadow"
    _write_book(root, "core_satellite_70_30", _book_a_state())
    _write_book(root, "learning_blend", _book_c_state())
    out1, out2 = tmp_path / "out1", tmp_path / "out2"
    argv = ["--state-root-dir", str(root), "--report-date", REPORT_DATE]
    assert gcr.main(argv + ["--out-dir", str(out1)]) == gcr.EXIT_OK
    assert gcr.main(argv + ["--out-dir", str(out2)]) == gcr.EXIT_OK
    stem = f"d1_competition_report_{REPORT_DATE}"
    assert (out1 / f"{stem}.json").read_bytes() == \
        (out2 / f"{stem}.json").read_bytes()
    assert (out1 / f"{stem}.md").read_bytes() == \
        (out2 / f"{stem}.md").read_bytes()


def test_unreadable_or_missing_books_exit_no_books(tmp_path: Path):
    # (a) only broken books -> report written, exit 2
    root = tmp_path / "shadow"
    _write_book(root, "mystery_book", "{broken")
    code, payload, _, _ = _run(root, tmp_path)
    assert code == gcr.EXIT_NO_BOOKS
    assert payload["books"][0]["read_ok"] is False
    # (b) missing root -> discovery problem recorded, exit 2
    code2, payload2, _, _ = _run(tmp_path / "nope", tmp_path)
    assert code2 == gcr.EXIT_NO_BOOKS
    assert payload2["discovery_problem"] is not None


def test_ops_state_missing_recorded_honestly(tmp_path: Path):
    root = tmp_path / "shadow"
    _write_book(root, "core_satellite_70_30", _book_a_state())
    code, payload, _, _ = _run(root, tmp_path,
                               ops=tmp_path / "absent_state.json")
    assert code == gcr.EXIT_OK
    ops = payload["ops_chain_state_observation"]
    assert ops["read_ok"] is False
    assert ops["read_error"] is not None
    assert "NOT treated as Group B" in ops["note"]


def test_ops_state_success_sets_read_ok_and_stays_unmapped(tmp_path: Path):
    root = tmp_path / "shadow"
    _write_book(root, "core_satellite_70_30", _book_a_state())
    ops = tmp_path / "ops_state.json"
    ops.write_text(json.dumps(_book_c_state()), encoding="utf-8")
    code, payload, _, md_text = _run(root, tmp_path, ops=ops)
    assert code == gcr.EXIT_OK
    obs = payload["ops_chain_state_observation"]
    assert obs["read_ok"] is True
    assert obs["last_cycle_chosen_strategy"] == "s_fixed"
    # the ops state must never leak into the books list / groups
    assert all(b["state_path"] != str(ops) for b in payload["books"])
    groups = {g["group"] for g in payload["group_mapping"]}
    assert "B_c3_bridged" in groups
    assert "NOT counted as Group B" in md_text


def test_bad_report_date_rejected(tmp_path: Path):
    with pytest.raises(SystemExit):
        gcr.main(["--state-root-dir", str(tmp_path),
                  "--out-dir", str(tmp_path / "out"),
                  "--report-date", "2026-13-99"])
