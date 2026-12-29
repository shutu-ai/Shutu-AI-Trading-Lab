"""E4 daily business report tests (2026-12-10).

Synthetic temp-dir fixtures shaped like the REAL records (R5 daily chain,
shadow books, R10 runtime/stream/sources, LLM ledger, learning state,
cockpit). Assertions cover the directive checklist:

- the report carries all 9 sections (Chinese titles, stable numbering);
- a missing source is rendered as ``MISSING（<reason>）`` — never a guess;
- every rendered number is traceable to fixture values (P&L is the exact
  Decimal difference of recorded equities; nothing else is invented);
- deterministic bytes for fixed ``--now-utc``; JSON twin mirrors sections;
- the schedule query can be disabled and says so honestly.

NO network, NO writes outside tmp_path, NO real state touched.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.run_daily_business_report import (
    REPORT_SCHEMA,
    SECTION_TITLES,
    ReportSources,
    build_report,
    main,
    is_missing,
    render_markdown,
)

REPORT_DATE = "2026-12-10"
NOW = "2026-12-10T12:00:00+00:00"
HONESTY = {
    "AI_PROVIDER": "REAL:DEEPSEEK:deepseek-chat (budget=$20.00, cap=1000 calls)",
    "BROKER_BEHAVIOR": "MOCK_ONLY",
    "EXECUTION_BACKEND": "FAKE_BROKER",
    "data": "OFFLINE_LOCAL_SNAPSHOT_ONLY",
    "performance": "MOCK_ACCOUNT_ONLY — never backtest equity, never strategy effectiveness",
}


def _write(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, (dict, list)):
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    else:
        path.write_text(payload, encoding="utf-8")
    return path


def build_fixture(tmp_path: Path) -> ReportSources:
    production = tmp_path / "prod"
    cycle = production / "daily_cycle_20261210_043002"
    record = {
        "account_id": "MOCK-ACCT-001",
        "action": "PENDING",
        "asof_date": "2026-12-08",
        "asof_utc": "2026-12-08T14:30:00+00:00",
        "session_date": "2026-12-08",
        "chosen_strategy": "ma_cross_trend",
        "cycle_id": "dcy-test",
        "cycle_number": 6,
        "decision_status": "PENDING",
        "equity": "40000.00",
        "cash": "40000.00",
        "positions": {},
        "reasons": ["PENDING_NEXT_SESSION_OPEN"],
        "regime_labels": ["TREND_DOWN"],
        "info_status": "NO_USABLE_EVENTS_AT_ASOF",
        "info_events": [],
        "workflow_version": "business-daily-v0.3",
        "target": {"allocation": {}, "cash_weight": "1", "decision_hash": "aa" * 32},
        "execution": [{"decision_session": "2026-12-07", "fill_session": "2026-12-08",
                       "fills": 0, "refusals": 0, "outcomes": [], "skipped_legs": {}}],
    }
    _write(cycle / "summary.json", {
        "honesty_labels": HONESTY,
        "workflow_version": "business-daily-v0.3",
        "data_admission": {"data_quality": "HISTORICAL_EXPLORATORY", "source_mode": "historical",
                           "research_admitted": False,
                           "admission_blockers": ["ADMISSION_NOT_RELEASED", "LICENSE_NOT_VERIFIED"],
                           "dataset_hash": "e4" * 16},
        "pending_open": 1,
        "timing": {"availability_rule": "ASSUMED next-open", "execution_policy": "PENDING then later open",
                   "decision_instant_utc": "2026-12-08T14:30:00+00:00", "decision_session": "2026-12-08"},
    })
    _write(cycle / "sessions" / "2026-12-08" / "summary.json", {"record": record})
    _write(cycle / "sessions" / "2026-12-08" / "cycles.jsonl",
           "\n".join(json.dumps({"asof_date": d, "action": "PENDING", "chosen_strategy": "ma_cross_trend"})
                     for d in ("2026-12-04", "2026-12-07", "2026-12-08")) + "\n")
    _write(cycle / "replay" / "summary.json", {"idempotent_replay": True})
    _write(cycle / "shadow" / "2026-12-08" / "shadow_accounts.json", {
        "asof_utc": "2026-12-08T14:30:00+00:00", "failures": 0,
        "accounts": {
            "vol_target_10": {"equity": "39400.00", "cash": "10000.00", "positions": {"SPY": "30"},
                              "ledger_ok": True, "action": "PENDING", "reasons": ["PENDING_NEXT_SESSION_OPEN"]},
            "core_satellite_70_30": {"equity": "39500.00", "cash": "500.00", "positions": {"SPY": "35"},
                                     "ledger_ok": True, "action": "PENDING", "reasons": ["PENDING_NEXT_SESSION_OPEN"]},
        },
    })
    _write(cycle / "logs" / "learning_trigger.log",
           "noise\n[learning-daily] verdict=NOT_DUE wrote=False versions_recorded=75\n")

    def book_state(book: str, latest_equity: str, latest_cash: str) -> dict:
        return {"completed_cycles": [
            {"asof_date": "2026-12-01", "cash": "40000.00", "equity": "40000.00",
             "chosen_strategy": book, "action": "PENDING", "decision_status": "PENDING",
             "reasons": ["PENDING_NEXT_SESSION_OPEN"], "info_status": "NO_INFORMATION",
             "regime_labels": ["TREND_DOWN"], "target": {"allocation": {"SPY": "0.5"}, "cash_weight": "0.5"},
             "positions": {}},
            {"asof_date": "2026-12-08", "cash": latest_cash, "equity": latest_equity,
             "chosen_strategy": book, "action": "PENDING", "decision_status": "PENDING",
             "reasons": ["PENDING_NEXT_SESSION_OPEN"], "info_status": "NO_INFORMATION",
             "regime_labels": ["TREND_DOWN"],
             "target": {"allocation": {"SPY": "0.6"}, "cash_weight": "0.4"},
             "positions": {"SPY": "30"}},
        ], "blocked_cycles": []}

    shadow = tmp_path / "shadow"
    _write(shadow / "vol_target_10" / "daily_state.json",
           book_state("vol_target_10", "39400.00", "10000.00"))
    _write(shadow / "core_satellite_70_30" / "daily_state.json",
           book_state("core_satellite_70_30", "39500.00", "500.00"))

    r10 = tmp_path / "r10"
    _write(r10 / "runtime" / "view_latest.json", {
        "generated_at": "2026-12-10 09:22:07+00:00", "assessment_status": "PRESENT",
        "connection": "STALE", "coverage_days": ["2026-12-10"],
        "market_read": "Synthesis over 3 licensed outcome(s) from fed_press, gdelt_doc: "
                       "majority per-asset read SPY=UNCERTAIN, XLK=NEUTRAL.",
        "source_status": {"alpaca_news": "SKIPPED", "bls_bd": "CADENCE_WAIT", "fed_press": "CADENCE_WAIT"},
        "provenance_by_source": {"alpaca_news": "REAL", "bls_bd": "REAL", "fed_press": "REAL"},
        "staleness_timeout_s": 90.0,
    })
    _write(r10 / "runtime" / "assessment_latest.json", {
        "assessment_id": "abc123", "locked_at": "2026-12-10 00:39:24+00:00",
        "outcomes": [{"o": 1}, {"o": 2}, {"o": 3}],
        "sources_cited": ["fed_press", "gdelt_doc"],
        "llm_transmission_evidence": {"fed_press": "PROMPTED", "gdelt_doc": "PROMPTED"},
        "conflicts": [], "contradictions": ["contra-1", "contra-2"],
        "facts": [], "inferences": [], "unknowns": [],
        "asset_impacts": [
            {"asset": "SPY", "direction": "UNCERTAIN", "confidence": 0.2,
             "rationale": "2 licensed outcome(s) vote; majority direction UNCERTAIN",
             "source_ids": ["fed_press", "gdelt_doc"]},
            {"asset": "XLK", "direction": "NEUTRAL", "confidence": 0.0,
             "rationale": "0 licensed outcome(s) vote; majority direction NEUTRAL",
             "source_ids": ["fed_press", "gdelt_doc"]},
            {"asset": "GLD", "direction": "NEUTRAL", "confidence": 0.35,
             "rationale": "1 licensed outcome(s) vote; majority direction NEUTRAL",
             "source_ids": ["fed_press", "gdelt_doc"]},
        ],
    })
    _write(r10 / "runtime" / "heartbeat.json", {
        "last_tick_utc": "2026-12-10T09:22:07+00:00", "phase": "PRE_OPEN", "pid": 28776,
        "tick_index": 11, "last_error": "edgar: NO_FETCHER_WIRED",
        "modules": {"stream": "DISCONNECTED",
                    "stream_diagnostics": {"health": {"label": "EXPECTED_QUIET", "detail": "session_phase=PRE_OPEN"},
                                           "reconnects": 0, "transport_errors": 0, "bars_ingested": 0,
                                           "bars_persisted_cumulative": 0, "stop_reason": None}},
    })
    _write(r10 / "stream" / "coverage" / "2026-12-09.json", {
        "closed_at": "2026-12-10T09:12:05+00:00", "expected_total": 390,
        "covered_minutes": {"SPY": 385}, "still_missing": {"SPY": 5},
        "hydrated_from_disk": 6393, "recovered_after_restart": True, "backfill_error": None,
    })
    _write(r10 / "stream" / "coverage_full_session_2026-12-09.json", {
        "expected_minutes_per_symbol": 390,
        "symbols": {
            "SPY": {"merged_coverage": 0.9872, "realtime_coverage": 0.6513, "realtime_minutes": 254,
                    "backfill_minutes": 109, "missing_minutes": 5, "note": "n"},
            "QQQ": {"merged_coverage": 0.5, "realtime_coverage": 0.4, "realtime_minutes": 156,
                    "backfill_minutes": 39, "missing_minutes": 195, "note": "n"},
        },
    })
    _write(r10 / "sources" / "ledger.json", {
        "schema": "r10_source_ledger_v1",
        "days": {"fed_press": {"2026-12-09": 400, "2026-12-10": 36}, "gdelt_doc": {"2026-12-10": 28}},
    })

    state = tmp_path / "state"
    _write(state / "learning" / "versions.json", {
        "last_version": "496489236af3a3eb", "updated_at": "2026-12-01T21:46:11+00:00",
        "learning_method": "inverse_vol_weights", "last_train_end": "2026-11-30",
        "versions": [{"version": "v1"}, {"version": "v2"}],
        "degradation_last": {"status": "DEGRADED"},
    })
    _write(state / "learning" / "degradation_daily.json", {"entries": [
        {"as_of": "2026-12-08", "status": "NOT_EVALUABLE", "version": "496489236af3a3eb",
         "rules_not_evaluable": ["NEGATIVE_SHARPE_STREAK:insufficient applied data"]},
        {"as_of": "2026-12-07", "status": "NOT_EVALUABLE", "version": "496489236af3a3eb",
         "rules_not_evaluable": []},
    ]})
    _write(state / "learning" / "challenger.json", {
        "as_of": "2026-12-08", "status": "CHALLENGER_LEADING",
        "challenger": {"id": "learning_blend", "sharpe": -0.365216, "version": "496489236af3a3eb"},
        "incumbent": {"id": "core_satellite_70_30", "sharpe": -0.742842},
        "comparison_window": ["2026-11-10", "2026-12-08"], "evaluation_days": 20,
    })
    _write(state / "llm" / "llm_calls.jsonl",
           json.dumps({"ts_utc": "2026-12-09T15:04:00+00:00", "estimated_cost_usd": "0.001000",
                       "ledger_spent_usd_after": "0.100000", "authorization_ref": "R4"}) + "\n"
           + json.dumps({"ts_utc": "2026-12-10T00:39:58+00:00", "estimated_cost_usd": "0.001548",
                         "ledger_spent_usd_after": "0.144806", "authorization_ref": "R10-directive"}) + "\n")

    cockpit = tmp_path / "cockpit"
    _write(cockpit / "index.html", "<html></html>")
    _write(cockpit / "schedule_snapshot.json", {
        "next_run_iso": "2026-12-08T06:30:00", "query_utc": "2026-12-07T10:16:15Z", "status": "Ready",
    })
    return ReportSources(
        production_root=production, shadow_root=shadow, r10_state_root=r10,
        state_root=state, cockpit_dir=cockpit, evidence_dir=tmp_path / "out",
    )


@pytest.fixture()
def sources(tmp_path: Path) -> ReportSources:
    return build_fixture(tmp_path)


@pytest.fixture()
def report(sources: ReportSources) -> dict:
    return build_report(sources, __import__("datetime").date.fromisoformat(REPORT_DATE), NOW,
                        query_schedule=False)


def test_report_contains_all_nine_sections(report: dict) -> None:
    md = render_markdown(report)
    for title in SECTION_TITLES.values():
        assert f"## {title}" in md
    assert set(report["sections"]) == set(SECTION_TITLES)
    assert report["schema"] == REPORT_SCHEMA
    assert "MOCK_ACCOUNT_ONLY" in md
    assert "PENDING_NEXT_SESSION_OPEN" in md
    assert "主链 R10 输入准入：UNKNOWN" in md


def test_missing_sources_reported_as_missing(tmp_path: Path) -> None:
    sources = build_fixture(tmp_path)
    import shutil
    shutil.rmtree(sources.r10_state_root)
    shutil.rmtree(sources.shadow_root)
    report = build_report(sources, __import__("datetime").date.fromisoformat(REPORT_DATE), NOW,
                          query_schedule=False)
    md = render_markdown(report)
    assert set(report["sections"]) == set(SECTION_TITLES)
    assert "MISSING（" in md
    s1 = report["sections"]["s1_market_events"]
    assert is_missing(s1["market_read"]) and "view_latest.json" in s1["market_read"]["reason"]
    s2 = report["sections"]["s2_market_understanding"]
    assert is_missing(s2["impacts"])
    s5 = report["sections"]["s5_strategy_pnl_risk"]
    assert is_missing(s5["books"])
    assert "39400.00" not in md  # no invented numbers after the source vanished
    assert "## 5." in md and "## 8." in md


def test_no_invented_numbers_pnl_is_exact_record_difference(report: dict) -> None:
    md = render_markdown(report)
    books = report["sections"]["s5_strategy_pnl_risk"]["books"]
    vol = books["vol_target_10"]
    expected_pnl = Decimal(vol["latest_equity"]) - Decimal(vol["initial_cash"])
    assert Decimal(vol["derived_pnl"]) == expected_pnl
    assert f"{expected_pnl}" in md
    expected_pct = (expected_pnl / Decimal(vol["initial_cash"]) * Decimal(100))
    assert f"{expected_pct.quantize(Decimal('0.0001'))}%" in md
    core = books["core_satellite_70_30"]
    assert Decimal(core["derived_pnl"]) == Decimal("39500.00") - Decimal("40000.00")
    assert vol["latest_equity"] == "39400.00" and "39400.00" in md
    assert report["sections"]["s6_ai_influence"]["llm"]["total_calls"] == 2
    assert report["sections"]["s6_ai_influence"]["llm"]["report_date_calls"] == 1
    assert report["sections"]["s2_market_understanding"]["direction_tally"] == {
        "NEUTRAL": 2, "UNCERTAIN": 1}


def test_deterministic_bytes(sources: ReportSources) -> None:
    day = __import__("datetime").date.fromisoformat(REPORT_DATE)
    first = build_report(sources, day, NOW, query_schedule=False)
    second = build_report(sources, day, NOW, query_schedule=False)
    assert render_markdown(first) == render_markdown(second)
    dumps_first = json.dumps(first, ensure_ascii=False, sort_keys=True)
    dumps_second = json.dumps(second, ensure_ascii=False, sort_keys=True)
    assert dumps_first == dumps_second


def test_schedule_query_disabled_is_declared(report: dict) -> None:
    schedule = report["sections"]["s9_next_day_plan"]["schedule"]
    assert is_missing(schedule["query"])
    assert "--no-schedule-query" in schedule["query"]["reason"]


def test_json_twin_mirrors_sections_and_missing_have_reasons(report: dict) -> None:
    twin = json.loads(json.dumps(report, ensure_ascii=False, sort_keys=True))
    assert twin["schema"] == REPORT_SCHEMA
    assert twin["report_date"] == REPORT_DATE
    assert set(twin["sections"]) == set(SECTION_TITLES)

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("status") == "MISSING":
                assert node.get("reason")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(twin)


def test_derived_fields_are_labelled_as_reconstruction(report: dict) -> None:
    md = render_markdown(report)
    assert "推算（重构）" in md
    books = report["sections"]["s5_strategy_pnl_risk"]["books"]["vol_target_10"]
    assert books["derivation_note"].startswith("推算（重构）")
    assert books["equity_points"] == 2


@pytest.mark.parametrize("status,expected,reached", [
    ("ACCEPTED", "ACCEPTED", True),
    ("EXPIRED", "EXPIRED", False),
    ("NOT_CONFIGURED", "NOT_CONFIGURED", False),
    ("EXTERNAL_OVERRIDE", "EXTERNAL_OVERRIDE", False),
    ("BRIDGED_UNVERIFIED", "BRIDGED_UNVERIFIED", None),
    ("absent", "UNKNOWN", None),
    ("cycle_id", "UNKNOWN", None),
    ("decision_hash", "UNKNOWN", None),
    ("decision_asof", "UNKNOWN", None),
    ("no_target", "UNKNOWN", None),
    ("zero", "UNKNOWN", None),
    ("late", "UNKNOWN", None),
])
def test_e4_receipt_cli(sources, status, expected, reached):
    cycle = sources.production_root / "daily_cycle_20261210_043002"
    path = cycle / "sessions" / "2026-12-08" / "summary.json"
    record = json.loads(path.read_text(encoding="utf-8"))["record"]
    aid = "b" * 64
    receipt = {
        "cycle_id": record["cycle_id"], "decision_asof": "2026-12-08T14:30:00Z",
        "decision_hash": record["target"]["decision_hash"], "status": "ACCEPTED",
        "assessment_id": aid, "locked_at": "2026-12-08T13:00:00Z",
        "impacts": [{"asset": asset, "direction": "BEARISH", "confidence": 0.55,
                     "assessment_id": f"{aid}-{asset}", "private": "never-echo"}
                    for asset in ("SPY", "QQQ")],
    }
    # Same hash on a separate book and unrelated assessment keys prove nothing.
    _write(cycle / "groups" / "2026-12-08" / "2026-12-08" / "group_summary.json",
           {"accounts": {"group_b_ai_fixed": {"r10_receipt": receipt}}})
    record["target"]["assessment_hint"] = "WIRED"
    if status in ("cycle_id", "decision_hash", "decision_asof"):
        receipt[status] = {"cycle_id": "other", "decision_hash": "c" * 64,
                           "decision_asof": "2026-12-08T14:30:01Z"}[status]
    elif status == "no_target":
        record["target"] = None
    elif status == "late":
        receipt["locked_at"] = "2026-12-08T14:30:01Z"
    elif status == "zero":
        receipt["impacts"][0]["confidence"] = 0
    elif status != "ACCEPTED":
        receipt = {k: receipt[k] for k in ("cycle_id", "decision_asof", "decision_hash")}
        receipt["status"] = status
    if status != "absent":
        record["r10_receipt"] = receipt
    _write(path, {"record": record})
    assert main(["--date", REPORT_DATE, "--now-utc", NOW, "--no-schedule-query",
                 "--production-root", str(sources.production_root),
                 "--shadow-root", str(sources.shadow_root),
                 "--r10-state-root", str(sources.r10_state_root),
                 "--state-root", str(sources.state_root),
                 "--cockpit-dir", str(sources.cockpit_dir),
                 "--out-dir", str(sources.evidence_dir)]) == 0
    base = sources.evidence_dir / f"e4_daily_business_report_{REPORT_DATE}"
    raw = base.with_suffix(".json").read_text(encoding="utf-8")
    md = base.with_suffix(".md").read_text(encoding="utf-8")
    bridge = json.loads(raw)["sections"]["s6_ai_influence"]["bridge"]
    assert bridge["status"] == expected
    assert bridge["reached_production"] is reached
    assert f"主链 R10 输入准入：{expected}" in md
    assert "never-echo" not in raw + md
    assert "ops 激活未执行" not in md
    if reached:
        assert bridge["assessment_id"] == aid
        assert bridge["decision_hash"] == "aa" * 32
        assert "SPY BEARISH" in md and "QQQ BEARISH" in md
    else:
        assert "assessment_id" not in bridge


def test_legacy_scan_cannot_certify_admission(report):
    report["sections"]["s6_ai_influence"]["bridge"] = {
        "record_keys_scanned": True, "assessment_fields_in_record": ["record.r10_view"],
        "reached_production": True,
    }
    assert "主链 R10 输入准入：UNKNOWN" in render_markdown(report)
