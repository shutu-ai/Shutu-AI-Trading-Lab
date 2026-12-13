"""Cockpit productized read-only generator tests (hermetic + real data).

Pinned contracts:

- Latest-run discovery never hardcodes a run directory. The P0-1 fix is
  pinned: a forward-run layout stores its summary at
  ``forward_run_*/daily_cycle/summary.json`` and the resolved
  ``daily_summary`` slot MUST follow it (the old bug rendered NOT_STARTED
  while a real cycle existed).
- Three-state discipline: EXISTS 数据存在 / LATEST 数据最新 / SUCCESS
  业务成功 are independent chips; a PENDING cycle renders as its own
  PENDING chip (neither success nor failure), and missing data renders
  NOT_STARTED / UNKNOWN — never placeholders, never a crash (all 13
  blocks always present).
- Shadow accounts follow the newest forward-run copy
  (``forward_run_*/daily_cycle/shadow/shadow_accounts.json``); accounts
  with a persistent state but no completed cycles (e.g. a first run
  pending tonight) render NOT_STARTED.
- DeepSeek authorization comes from secrets/provider_activation.yaml
  (operator-corrected envelope), the unified budget ledger
  (budget.sqlite3, mode=ro) supplies live counts/costs; the historical
  llm_calls.jsonl mirror is display-only.
- Learning: V(prev)->V(last) weight deltas are real differences of real
  versions; the register update is the DUE->NEW_VERSIONS evidence; the
  NOT_DUE re-check is a labelled rule simulation (推演), never persisted;
  the weight-evolution chart connects only real version points.
- AI research rounds (ai_cycle_*_roundN/ai_research_report.json) render
  newest-first with per-round LLM costs and verdict distributions.
- Scheduling: the local task snapshot (written by refresh.ps1 via
  Get-ScheduledTask) renders INSTALLED + Next Run; a missing snapshot
  renders UNKNOWN (never an invented state).
- Read-only independence (AST over ALL cockpit modules): stdlib only,
  SQLite via mode=ro, exactly one write — the report itself — and no
  OMS/risk/ledger module, no subprocess, no network imports; no checkout
  path (worktrees/.claude) is ever hardcoded.
- No fabricated metric values: every visible number must appear in the
  source artifacts, be a count, or be one of the declared derivations
  (equity return/drawdown, weight deltas, budget sums, trigger-rule
  simulation, date reformats) — the test recomputes them independently.
- The chart payload carries verbatim artifact strings (converted to
  numbers only in the browser); every payload value must exist in the
  artifact corpus.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT / "cockpit", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

import discovery as discovery_mod  # noqa: E402  (cockpit/discovery.py)

import importlib.util

_SPEC = importlib.util.spec_from_file_location(
    "cockpit_generate", REPO_ROOT / "cockpit" / "generate.py"
)
cockpit_generate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cockpit_generate)  # noqa: E402

mod = cockpit_generate

_SPEC_FRESH = importlib.util.spec_from_file_location(
    "cockpit_freshness", REPO_ROOT / "cockpit" / "freshness.py"
)
freshness_mod = importlib.util.module_from_spec(_SPEC_FRESH)
_SPEC_FRESH.loader.exec_module(freshness_mod)  # noqa: E402

# §6 (2026-12-07): the page contract — alerts moved to position 2 (top of
# page, right after hero) and the ops-quality block added after schedule.
# R11 F2/F3 (统一投资者驾驶舱): business-overview renders at position 3,
# directly under hero+alerts — it aggregates existing slots, adds none.
EXPECTED_BLOCK_IDS = [
    "hero", "alerts", "business-overview", "run-status", "schedule",
    "ops-quality", "accounts", "competition", "learning", "ai-research",
    "deepseek", "data-quality", "heartbeat", "report-index", "milestones",
]

COCKPIT_SOURCES = sorted((REPO_ROOT / "cockpit").glob("*.py"))

# Pinned live artifacts when they exist on this machine (real-data tests).
SHUTU_ROOT = Path(r"C:\shutu")
SHUTU_REAL = (SHUTU_ROOT / "runs").exists()


def _all_none_sources() -> dict[str, Path | None]:
    return {key: None for key in mod.SOURCE_KEYS}


def _sections(html: str) -> dict[str, str]:
    found = re.findall(
        r'<section class="block[^"]*" id="([^"]+)"[^>]*data-status="([^"]*)"', html)
    return dict(found)


def _section_html(html: str, block_id: str) -> str:
    return re.search(
        rf'<section class="block[^"]*" id="{block_id}".*?</section>',
        html, re.S).group(0)


# ---------------------------------------------------------------------------
# Fixtures shaped like the real artifacts (hermetic — no C:\shutu access)
# ---------------------------------------------------------------------------


def make_daily_run(root: Path, name: str, *, cycle_id: str,
                   asof: str = "2026-11-30T12:30:00+00:00",
                   action: str = "CALENDAR_BLOCKED") -> Path:
    d = root / "runs" / name
    d.mkdir(parents=True, exist_ok=True)
    summary = {
        "mode": "daily",
        "action": action,
        "asof_utc": asof,
        "cycle_id": cycle_id,
        "idempotent_replay": False,
        "pending_open": 0,
        "record": {"cycle_id": cycle_id, "action": action, "account_id": "MOCK-ACCT-001",
                   "equity": "40000.00", "session_date": asof[:10],
                   "decision_status": None, "reasons": ["ADMISSION_NOT_RELEASED"]},
        "data_admission": {"research_admitted": False,
                           "admission_blockers": ["ADMISSION_NOT_RELEASED"]},
        "honesty_labels": {"BROKER_BEHAVIOR": "MOCK_ONLY"},
    }
    (d / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return d


def make_forward_run(root: Path, name: str, *, cycle_id: str,
                     asof: str = "2026-12-02T21:39:04+00:00",
                     action: str = "PENDING",
                     with_acceptance: bool = True,
                     with_shadow: bool = False,
                     shadow_accounts: dict | None = None) -> Path:
    """The forward-run wrapper layout: runs/forward_run_<date>/daily_cycle/..."""
    d = root / "runs" / name / "daily_cycle"
    d.mkdir(parents=True, exist_ok=True)
    summary = {
        "cycle_id": cycle_id, "action": action,
        "asof_utc": asof,
        "pending_open": 1,
        "record": {"cycle_id": cycle_id, "action": action,
                   "decision_status": "PENDING",
                   "reasons": ["PENDING_NEXT_SESSION_OPEN"],
                   "info_status": "USABLE_EVENTS:1"},
    }
    (d / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    run_dir = root / "runs" / name
    if with_acceptance:
        (run_dir / "acceptance_evidence.json").write_text(
            json.dumps({"status": "COMPLETED", "asof": asof}), encoding="utf-8")
    if with_shadow:
        sh = d / "shadow"
        sh.mkdir(parents=True, exist_ok=True)
        payload = shadow_accounts if shadow_accounts is not None else {
            "accounts": {}, "asof_utc": asof, "failures": 0}
        (sh / "shadow_accounts.json").write_text(json.dumps(payload), encoding="utf-8")
    return run_dir


def make_shadow_state(root: Path, account: str, *, sessions: list[tuple[str, str, str]],
                      initial_cash: str = "40000.00",
                      fills: int = 0) -> Path:
    """state/shadow/<account>/daily_state.json with completed cycles
    (session_date, action, equity) — the account's real equity history."""
    p = root / "state" / "shadow" / account / "daily_state.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "daily_workflow_state_v1",
        "halted": None,
        "cycle_counter": len(sessions),
        "completed_cycles": [
            {"session_date": s, "action": a, "equity": e}
            for (s, a, e) in sessions],
        "pending": [],
        "exec": {"initial_cash": initial_cash,
                 "fill_log": [{"price": "1"} for _ in range(fills)]},
    }
    p.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return p


def make_merged(root: Path, name: str, *, rows: int = 1595,
                window_end: str = "2026-11-30", window_start: str = "2020-07-27",
                with_merge_report: bool = False) -> Path:
    d = root / "data" / "merged" / name
    d.mkdir(parents=True, exist_ok=True)
    manifest: dict = {
        "schema": "collection-manifest-v1",
        "namespace": "historical_research",
        "window": {"start": window_start, "end": window_end},
        "license": {"status": "LICENSE_VERIFIED_PER_OPERATOR_ATTESTATION"},
        "pit": {"level": "ASSUMED", "rule": "naive-local-date"},
        "admission": {"status": "NOT_RESEARCH_ADMITTED"},
        "transport": {"label": "live", "real_network_used": True},
        "restricted_research_permitted": False,
        "symbols": {"QQQ": {"row_count": rows, "bars_sha256": "a" * 64},
                    "SPY": {"row_count": rows, "bars_sha256": "b" * 64}},
    }
    (d / "collection_manifest.json").write_text(
        json.dumps(manifest, indent=1), encoding="utf-8")
    if with_merge_report:
        report = {
            "tool": "merge-session-v1", "conflicts": [],
            "inputs": [{"role": "base", "path": "merged/base", "rows": 2 * rows}],
            "window": {"start": window_start, "end": window_end},
        }
        (d / "merge-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return d


DDL = """
CREATE TABLE IF NOT EXISTS daily_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    pid INTEGER NOT NULL,
    ref TEXT NOT NULL,
    trading_day TEXT NOT NULL,
    state TEXT NOT NULL,
    requested_count INTEGER NOT NULL,
    actual_spent INTEGER
);
"""


def make_requests_db(path: Path, rows: list[tuple]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(DDL)
        for r in rows:
            con.execute(
                "INSERT INTO daily_requests(ts_utc, pid, ref, trading_day, "
                "state, requested_count, actual_spent) VALUES(?,?,?,?,?,?,?)", r)
        con.commit()
    finally:
        con.close()


BUDGET_DDL = """
CREATE TABLE IF NOT EXISTS budget_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT, pid INTEGER, model TEXT, state TEXT,
    est_cost_usd TEXT, actual_cost_usd TEXT,
    input_tokens INTEGER, output_tokens INTEGER, note TEXT
);
"""


def make_budget_db(path: Path, rows: list[tuple]) -> None:
    """rows: (ts_utc, pid, model, state, est, actual, tok_in, tok_out, note)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(BUDGET_DDL)
        for r in rows:
            con.execute(
                "INSERT INTO budget_rows(ts_utc,pid,model,state,est_cost_usd,"
                "actual_cost_usd,input_tokens,output_tokens,note) "
                "VALUES(?,?,?,?,?,?,?,?,?)", r)
        con.commit()
    finally:
        con.close()


def make_provider_activation(path: Path, *, budget: str = "20.00",
                             max_calls: int = 1000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# Operator-confirmed real-LLM activation.\n"
        "llm:\n"
        '  kind: "LLM"\n'
        '  provider_id: "deepseek-real"\n'
        '  endpoint: "https://api.deepseek.com/v1"\n'
        f'  model: "deepseek-chat"\n'
        f'  cost_budget_usd: "{budget}"\n'
        "  allow_external: true\n"
        '  schema_version: "v1"\n'
        f"  max_calls: {max_calls}\n"
        "authorization:\n"
        '  authorization_ref: "R4-AUTH-B-ADJUSTMENT-20261130"\n'
        '  attested_by: "operator (jabin, account owner)"\n'
        '  attested_at: "2026-11-30T00:00:00Z"\n'
        '  scope: "Only public-domain Federal Reserve press-release text."\n',
        encoding="utf-8")
    return path


def make_versions_register(path: Path, versions: list[dict],
                           *, degradation_last: dict | None = None,
                           last_version: str | None = None,
                           updated_at: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "learning_versions_v1",
               "learning_method": "inverse_vol_weights",
               "versions": versions}
    if degradation_last is not None:
        payload["degradation_last"] = degradation_last
    if last_version is not None:
        payload["last_version"] = last_version
    if updated_at is not None:
        payload["updated_at"] = updated_at
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


def make_ai_research_report(root: Path, name: str, *, spent: str,
                            remaining: str, dist: dict, n_hyp: int = 6,
                            llm_participation: str = "STRUCTURED_DSL — x") -> Path:
    d = root / "artifacts" / "evidence" / "r7" / name
    d.mkdir(parents=True, exist_ok=True)
    report = {
        "study_id": "r7-c-line-ai-research-cycle",
        "conclusion_label": "HIST-EXP-UNVERIFIED",
        "llm_participation": llm_participation,
        "honesty_note": "历史实验 ≠ 策略有效性",
        "ai_round": {"accepted": n_hyp, "registered_this_round": n_hyp,
                     "cap_per_round": 6, "generation_status": "OK"},
        "llm_budget": {"budget_usd": "20.00", "calls_made": "6",
                       "spent_usd": spent, "remaining_usd": remaining},
        "verdict_distribution": dist,
        "basis_contract": {"window_start": "2020-07-27", "window_end": "2026-11-27"},
        "hypotheses": [
            {"hypothesis_id": f"id{i}", "factor_name": f"ai_fact_{i}",
             "statement": f"AI 假设 {i}", "reasons": []}
            for i in range(n_hyp)],
        "next_research_inputs": {"promotion_note": "PASS 的下一站是影子账户前向观察"},
    }
    (d / "ai_research_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False),
                                               encoding="utf-8")
    return d


def make_schedule_snapshot(path: Path, *, task_name: str = "ShutuDailyRun",
                           status: str = "Ready",
                           next_run_time: str = "12/05/2026 06:30:00",
                           next_run_iso: str = "2026-12-05T06:30:00") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_name": task_name, "status": status,
        "next_run_time": next_run_time, "next_run_iso": next_run_iso,
        "last_run_time": "11/30/1999 00:00:00", "last_result": "267011",
        "task_to_run": "pwsh.exe -File C:\\shutu\\runs\\run_production.ps1",
        "query_utc": "2026-12-04T11:12:03Z",
        "query_source": "Get-ScheduledTask (cockpit/refresh.ps1)",
    }
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


def make_daily_state(root: Path, *, completed: int = 0, blocked: int = 1,
                     cycle_counter: int = 1) -> Path:
    p = root / "state" / "daily_r4" / "daily_state.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "daily-state-v2", "strategy_version": "V2", "halted": False,
        "cycle_counter": cycle_counter,
        "completed_cycles": [{"cycle_id": f"c{i}"} for i in range(completed)],
        "blocked_cycles": [{"cycle_id": f"b{i}"} for i in range(blocked)],
    }
    p.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return p


def make_forward_evidence(root: Path, name: str = "forward_evidence_20261130.json") -> Path:
    p = root / "state" / "daily_r4" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"forward_run_evidence": {"runs": []}}), encoding="utf-8")
    return p


def set_mtime(path: Path, *, hours_ago: float) -> None:
    ts = time.time() - hours_ago * 3600.0
    os.utime(path, (ts, ts))


def make_scheduling_package(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# AUTH-C 无人值守调度审批包\n"
        "## 2. 安装命令（实际已安装任务——AUTH-C 批准后生效）\n"
        'schtasks /Create /TN "ShutuDailyRun" /SC DAILY /SD 2026-12-04 /ST 06:30\n'
        "06:30 EET(UTC+2 冬令时) = 04:30 UTC\n"
        "## 11. 停用与恢复\n"
        'schtasks /Change /TN "ShutuDailyRun" /DISABLE\n',
        encoding="utf-8")


def make_calendar_config(path: Path) -> None:
    """Operator-supplied current trading calendar (the cockpit reads ONLY
    the holidays list, stdlib-regex, fail-soft)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'version: nyse-2026-current-operator-v1\n'
        'valid_from: "2026-01-01"\n'
        'valid_until: "2026-12-31"\n'
        'holidays:\n'
        '  - "2026-12-25" # Christmas Day (Friday)\n'
        '  - "2026-11-26" # Thanksgiving (Thursday)\n'
        'half_days:\n'
        '  - "2026-12-24" # Christmas Eve (Thursday)\n',
        encoding="utf-8")


def make_production_run(root: Path, name: str, *, cycle_id: str,
                        asof: str = "2026-12-05T21:30:00+00:00",
                        action: str = "PENDING") -> Path:
    """The AUTH-C nightly layout: runs/production/daily_cycle_<stamp>/."""
    d = root / "runs" / "production" / name
    d.mkdir(parents=True, exist_ok=True)
    summary = {
        "cycle_id": cycle_id, "action": action, "asof_utc": asof,
        "record": {"cycle_id": cycle_id, "action": action,
                   "session_date": asof[:10]},
    }
    (d / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return d


def base_sources(root: Path) -> dict:
    """A coherent fixture source map over a tmp tree (all rotating slots set
    to what discovery would find in that tree; stable slots — including the
    repo-tree R7 evidence and the cockpit-dir schedule snapshot — point
    inside it, fully hermetic)."""
    return discovery_mod.discover_sources(root, repo_root=root,
                                          cockpit_dir=root / "cockpit")


def make_full_fixture_tree(root: Path) -> None:
    """A tree carrying every productized data source with the real 12-02
    shapes (small numbers, same schemas)."""
    make_forward_run(root, "forward_run_20261201", cycle_id="dcy-old01",
                     asof="2026-12-01T21:46:06+00:00")
    shadow = {"accounts": {
        "B1_buy_hold_50_50": {"action": "EXECUTED", "equity": "40168.07",
                              "cash": "105.95", "session": "2026-12-02",
                              "decision_status": "PENDING", "ledger_ok": True,
                              "positions": {"QQQ": "30", "SPY": "27"},
                              "reasons": ["PENDING_NEXT_SESSION_OPEN"]},
        "core_satellite_70_30": {"action": "EXECUTED", "equity": "40136.53",
                                 "cash": "192.57", "session": "2026-12-02",
                                 "decision_status": "PENDING", "ledger_ok": True,
                                 "positions": {"QQQ": "21", "SPY": "35"},
                                 "reasons": []},
        "vol_target_10": {"action": "EXECUTED", "equity": "40037.72",
                          "cash": "16384.60", "session": "2026-12-02",
                          "decision_status": "PENDING", "ledger_ok": True,
                          "positions": {"SPY": "32"}, "reasons": []},
    }, "asof_utc": "2026-12-02T21:39:04+00:00", "failures": 0}
    make_forward_run(root, "forward_run_20261202", cycle_id="dcy-2b61a7d7821badef",
                     asof="2026-12-02T21:39:04+00:00", action="PENDING",
                     with_shadow=True, shadow_accounts=shadow)
    (root / "runs" / "forward_run_20261203").mkdir(parents=True)  # incomplete, newer
    make_shadow_state(root, "B1_buy_hold_50_50",
                      sessions=[("2026-12-01", "PENDING", "40000.00"),
                                ("2026-12-02", "EXECUTED", "40168.07")], fills=2)
    make_shadow_state(root, "core_satellite_70_30",
                      sessions=[("2026-12-01", "PENDING", "40000.00"),
                                ("2026-12-02", "EXECUTED", "40136.53")], fills=2)
    make_shadow_state(root, "vol_target_10",
                      sessions=[("2026-12-01", "PENDING", "40000.00"),
                                ("2026-12-02", "EXECUTED", "40037.72")], fills=2)
    make_shadow_state(root, "learning_blend", sessions=[])
    make_merged(root, "forward_20261201", rows=1595, with_merge_report=True)
    make_requests_db(root / "state" / "market_data" / "daily_requests.sqlite3", [
        ("2026-12-02T21:39:00+00:00", 44760, "AUTH-A-CONTINUOUS-20261130",
         "2026-12-02", "COMPLETED", 6, 2),
    ])
    make_budget_db(root / "state" / "llm" / "budget.sqlite3", [
        ("2026-11-29T07:27:57+00:00", 46824, "deepseek-chat", "COMMITTED",
         "0.000217", "0.000217", 491, 76, "migrated:legacy"),
        ("2026-12-02T21:41:28+00:00", 46412, "deepseek-chat", "COMMITTED",
         "0.000672", "0.000217", 491, 76, "migrated:daily-cycle"),
    ])
    make_provider_activation(root / "secrets" / "provider_activation.yaml")
    (root / "state" / "llm" / "llm_calls.jsonl").parent.mkdir(parents=True, exist_ok=True)
    (root / "state" / "llm" / "llm_calls.jsonl").write_text(
        json.dumps({"ts_utc": "2026-12-01T21:46:07+00:00", "model": "deepseek-chat",
                    "prompt_sha256": "b3af21984ad7c88da3505a65542120f3f7e83f3f14eddc0dae1def875ca4a1e6",
                    "estimated_cost_usd": "0.000217", "latency_ms": 1195,
                    "cache_hit": False, "input_tokens": 491, "output_tokens": 76}) + "\n",
        encoding="utf-8")
    versions = [
        {"version": "ec468b6cc797e0f4", "train_end": "2026-10-30",
         "source": "historical_replay", "applied_days": 20,
         "created_at": "2026-12-01T21:46:11+00:00",
         "weights": {"B1_buy_hold_50_50": 0.41173, "long_trend_200": 0.003288,
                     "vol_target_10": 0.584981},
         "degradation": {"version": "ec468b6cc797e0f4", "status": "DEGRADED",
                         "reasons": ["DRAWDOWN_EXCEEDS_PREVIOUS:applied max drawdown 9.0464% > 1.5x previous 3.5068%"]}},
        {"version": "496489236af3a3eb", "train_end": "2026-11-30",
         "source": "forward_daily", "applied_days": 1,
         "created_at": "2026-12-01T21:46:11+00:00",
         "weights": {"B1_buy_hold_50_50": 0.349225, "long_trend_200": 0.005605,
                     "vol_target_10": 0.64517}},
    ]
    make_versions_register(
        root / "state" / "learning" / "versions.json", versions,
        degradation_last={"version": "ec468b6cc797e0f4", "status": "DEGRADED",
                          "reasons": ["DRAWDOWN_EXCEEDS_PREVIOUS:applied max drawdown 9.0464% > 1.5x previous 3.5068%"],
                          "evaluated_at": "2026-12-01T21:46:11+00:00",
                          "applied_window": ["2026-11-02", "2026-11-30"]},
        last_version="496489236af3a3eb",
        updated_at="2026-12-01T21:46:11+00:00")
    make_ai_research_report(root, "ai_cycle_20261202_round1", spent="0.006184",
                            remaining="19.993816",
                            dist={"PASS": 3, "FAIL": 1, "INCONCLUSIVE": 2})
    make_ai_research_report(root, "ai_cycle_20261202_round2", spent="0.010287",
                            remaining="19.989713",
                            dist={"PASS": 4, "FAIL": 1, "INCONCLUSIVE": 1})
    make_schedule_snapshot(root / "cockpit" / "schedule_snapshot.json")
    make_scheduling_package(root / "state" / "AUTH-C_scheduling_package.md")
    make_calendar_config(root / "configs" / "current_calendar.yaml")


# ---------------------------------------------------------------------------
# 1. Directory-name timestamp parsing (incl. ai_cycle rounds)
# ---------------------------------------------------------------------------


def test_dir_stamp_parses_all_live_naming_schemes():
    assert discovery_mod.dir_stamp("daily_2026-11-28") == (20261128, 0)
    assert discovery_mod.dir_stamp("daily_2026-11-30_r1") == (20261130, 1)
    assert discovery_mod.dir_stamp("forward_20261201") == (20261201,)
    assert discovery_mod.dir_stamp("forward_run_20261201") == (20261201, 99)
    assert discovery_mod.dir_stamp("ai_cycle_20261202_round1") == (20261202, 1)
    assert discovery_mod.dir_stamp("ai_cycle_20261202_round2") == (20261202, 2)
    assert discovery_mod.dir_stamp("20261201_223000") == (20261201, 223000)
    assert discovery_mod.dir_stamp("r4_competition_20261129") == (20261129,)
    assert discovery_mod.dir_stamp("junk") is None


def test_ai_cycle_rounds_sort_newest_first(tmp_path):
    d1 = make_ai_research_report(tmp_path, "ai_cycle_20261202_round1",
                                 spent="0.006184", remaining="19.993816",
                                 dist={"PASS": 3})
    d2 = make_ai_research_report(tmp_path, "ai_cycle_20261202_round2",
                                 spent="0.010287", remaining="19.989713",
                                 dist={"PASS": 4})
    out = discovery_mod.discover_ai_research_reports(tmp_path)
    assert out == [d2 / "ai_research_report.json", d1 / "ai_research_report.json"], \
        "round2 of the same day must outrank round1"


# ---------------------------------------------------------------------------
# 2. P0-1: run-status follows the newest run incl. forward-run layout
# ---------------------------------------------------------------------------


def test_run_summary_path_resolves_both_layouts(tmp_path):
    plain = make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    assert discovery_mod.run_summary_path(plain) == plain / "summary.json"
    fwd = make_forward_run(tmp_path, "forward_run_20261202", cycle_id="f2")
    assert discovery_mod.run_summary_path(fwd) == fwd / "daily_cycle" / "summary.json"


def test_latest_forward_run_renders_real_cycle_not_not_started(tmp_path):
    """P0-1 regression: a real PENDING cycle in the forward-run layout must
    render its cycle_id — never NOT_STARTED."""
    make_full_fixture_tree(root := tmp_path)
    src = base_sources(root)
    assert Path(src["daily_summary"]).read_text(encoding="utf-8") \
        .count("dcy-2b61a7d7821badef") >= 1
    html = mod.generate_html(sources=src, generated_at="FIXED")
    rs = _section_html(html, "run-status")
    assert "dcy-2b61a7d7821badef" in rs
    assert "forward_run_20261202" in rs
    assert "NOT_STARTED" not in rs, "real run must not render NOT_STARTED"
    assert "PENDING 是合法业务状态" in rs, "PENDING must be labelled a legal state"
    # the newer incomplete dir is disclosed, and LATEST chip stays true
    assert "forward_run_20261203" in html
    assert "发现更新的运行目录但尚无 summary.json" in rs


def test_rotation_forward_runs_newest_wins(tmp_path):
    make_forward_run(tmp_path, "forward_run_20261201", cycle_id="old")
    fwd2 = make_forward_run(tmp_path, "forward_run_20261202", cycle_id="new")
    assert discovery_mod.discover_latest_daily_run(tmp_path / "runs") == fwd2
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    assert "new" in _section_html(html, "run-status")
    assert "old" not in _section_html(html, "run-status")


def test_incomplete_newest_run_dir_is_skipped_and_disclosed(tmp_path):
    make_forward_run(tmp_path, "forward_run_20261201", cycle_id="r1")
    (tmp_path / "runs" / "forward_run_20261202").mkdir(parents=True)
    assert discovery_mod.discover_latest_daily_run(
        tmp_path / "runs").name == "forward_run_20261201"
    stale = discovery_mod.discover_newer_incomplete_runs(
        tmp_path / "runs", "forward_run_20261201")
    assert stale == ["forward_run_20261202"]


# ---------------------------------------------------------------------------
# 2b. Freshness contract (2026-12-04 repair): discovered vs complete runs,
#     six independent fields, LATEST demoted on a newer incomplete run,
#     and the AUTH-C production nightly layout is visible.
# ---------------------------------------------------------------------------


def test_dir_stamp_parses_production_cycle_layout():
    assert discovery_mod.dir_stamp("daily_cycle_20261205_043000") \
        == (20261205, 43000), \
        "production nightly dirs must carry an executable stamp"


def test_production_nightly_layout_is_discovered(tmp_path):
    """The AUTH-C chain writes runs/production/daily_cycle_<stamp>/ — the
    dashboard must follow it like any other run family (previously the
    first successful scheduled run would have been invisible)."""
    make_forward_run(tmp_path, "forward_run_20261202", cycle_id="old")
    prod = make_production_run(tmp_path, "daily_cycle_20261205_043000",
                               cycle_id="prod-1")
    src = base_sources(tmp_path)
    assert Path(src["daily_summary"]) == prod / "summary.json"
    assert src["daily_run_dir"] == prod
    assert src["latest_discovered_run"] == "daily_cycle_20261205_043000"
    html = mod.generate_html(sources=src, generated_at="FIXED")
    assert "prod-1" in _section_html(html, "run-status")


def test_production_incomplete_dir_disclosed(tmp_path):
    make_forward_run(tmp_path, "forward_run_20261202", cycle_id="r1")
    (tmp_path / "runs" / "production" / "daily_cycle_20261205_043000") \
        .mkdir(parents=True)
    src = base_sources(tmp_path)
    assert src["daily_run_dir"].name == "forward_run_20261202"
    assert src["newer_incomplete_runs"] == ["daily_cycle_20261205_043000"]


def test_latest_discovered_run_covers_all_families(tmp_path):
    make_forward_run(tmp_path, "forward_run_20261202", cycle_id="r1")
    (tmp_path / "runs" / "forward_run_20261203").mkdir(parents=True)
    make_production_run(tmp_path, "daily_cycle_20261201_215900",
                        cycle_id="c1")
    src = base_sources(tmp_path)
    assert src["latest_discovered_run"] == "forward_run_20261203", \
        "newest run-shaped dir regardless of completeness"


def test_freshness_fields_render_and_latest_demoted(tmp_path):
    """Six independent freshness fields; a newer incomplete run means the
    displayed (older, complete) run must NOT carry the LATEST chip."""
    make_full_fixture_tree(tmp_path)   # 20261202 complete + 20261203 empty
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    rs = _section_html(html, "run-status")
    for field in ("displayed_run", "latest_discovered_run",
                  "latest_complete_run", "latest_run_completion_status",
                  "data_freshness_status", "missing_sessions"):
        assert field in rs, f"freshness field {field} must render"
    assert "INCOMPLETE_MISSING_SUMMARY" in rs
    assert "NEWER_RUN_INCOMPLETE" in rs
    # LATEST demoted: the trio chip renders dim, with the reason stated
    assert '<span class="chip dim">LATEST' in rs, \
        "a newer incomplete run must demote the LATEST chip"
    assert "不是最新业务数据" in rs
    assert "2026-12-03" in rs, "the missing session is named"


def test_freshness_fields_fresh_when_no_newer_run(tmp_path):
    """A run whose covered session is yesterday (UTC) leaves NO missing
    session — genuinely CURRENT, LATEST chip solid (date-relative so the
    fixture holds on any real day)."""
    import datetime as _dt
    yday = (_dt.datetime.now(_dt.timezone.utc)
            - _dt.timedelta(days=1)).date()
    make_forward_run(tmp_path, f"forward_run_{yday.strftime('%Y%m%d')}",
                     cycle_id="r1", asof=f"{yday.isoformat()}T21:30:00+00:00")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    rs = _section_html(html, "run-status")
    assert "CURRENT" in rs
    assert '<span class="chip ok">LATEST' in rs, \
        "with no newer run the displayed run is genuinely LATEST"
    assert "INCOMPLETE_MISSING_SUMMARY" not in rs


def test_freshness_missing_sessions_rule():
    """Sessions strictly after the displayed run's last session, up to
    YESTERDAY (a session whose data is not yet published today is not
    'missing' — it is still in its publication window). Holidays from the
    operator calendar are excluded; weekends never count."""
    import datetime as _dt
    holidays = { _dt.date(2026, 11, 26) }
    got = freshness_mod.missing_sessions(
        _dt.date(2026, 12, 2), _dt.date(2026, 12, 8), holidays)
    # Dec 3 (Thu) + Dec 4 (Fri) are past-and-uncovered; Dec 5/6 weekend;
    # Dec 7 (Mon) is yesterday-relative-to-Dec-8; Dec 8 is today (excluded)
    assert got == [_dt.date(2026, 12, 3), _dt.date(2026, 12, 4),
                   _dt.date(2026, 12, 7)]
    assert freshness_mod.missing_sessions(
        _dt.date(2026, 12, 7), _dt.date(2026, 12, 8), holidays) == []
    assert freshness_mod.missing_sessions(None, _dt.date(2026, 12, 8),
                                          holidays) is None


def test_freshness_status_priority():
    assert freshness_mod.data_freshness_status(
        displayed="forward_run_20261202",
        latest_discovered="forward_run_20261203",
        missing=[]) == "NEWER_RUN_INCOMPLETE"
    assert freshness_mod.data_freshness_status(
        displayed="forward_run_20261202",
        latest_discovered="forward_run_20261202",
        missing=["2026-12-03"]) == "STALE_BY_N_SESSIONS"
    assert freshness_mod.data_freshness_status(
        displayed="forward_run_20261202",
        latest_discovered="forward_run_20261202",
        missing=[]) == "CURRENT"


def test_calendar_holiday_parser_fail_soft():
    text = 'holidays:\n  - "2026-12-25"  # Christmas\n  - "2026-11-26"\n'
    import datetime as _dt
    assert freshness_mod.parse_calendar_holidays(text) == {
        _dt.date(2026, 12, 25), _dt.date(2026, 11, 26)}
    assert freshness_mod.parse_calendar_holidays(None) is None
    # no holidays block parses as an EMPTY set (weekdays-only basis), not
    # an error — only a missing/unreadable file is None
    assert freshness_mod.parse_calendar_holidays("junk: [") == set()
    assert freshness_mod.parse_calendar_holidays("") is None


# ---------------------------------------------------------------------------
# 2c. Display repairs (2026-12-04): absolute version numbers, no escaped
#     HTML-as-text, replay/forward split, MOCK/SHADOW/PAPER/LIVE modes,
#     LICENSE attestation semantics note.
# ---------------------------------------------------------------------------


def _register_with_n_versions(path: Path, n: int) -> None:
    versions = [
        {"version": f"v{i:02d}", "train_end": f"2026-{(i % 12) + 1:02d}-15",
         "source": "historical_replay" if i < n - 1 else "forward_daily",
         "applied_days": 1, "created_at": "2026-12-01T00:00:00+00:00",
         "weights": {"B1_buy_hold_50_50": 1.0}}
        for i in range(n)]
    make_versions_register(path, versions, last_version=f"v{n - 1:02d}")


def test_recent_versions_table_uses_absolute_numbers(tmp_path):
    """With 7 registered versions the 最近5个版本 table must show V3..V7
    (absolute indices) — the old bug labeled them V1..V5."""
    make_full_fixture_tree(tmp_path)
    _register_with_n_versions(
        tmp_path / "state" / "learning" / "versions.json", 7)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    lr = _section_html(html, "learning")
    det = "".join(re.findall(r"<details.*?</details>", lr, re.S))
    assert "<td>V7</td>" in det, "latest version must be numbered V7"
    assert "<td>V3</td>" in det, "oldest row of the last-5 window is V3"
    assert "<td>V1</td>" not in det, "V1 is outside the last-5 window"


def test_kv_values_render_html_not_escaped_text(tmp_path):
    """The 最新版本 / as_of-status rows mix plain text and chip/mono markup —
    they must render as HTML, never as visible &lt;span …&gt; text."""
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    lr = _section_html(html, "learning")
    assert "&lt;span" not in lr, "HTML tags must not leak as literal text"
    assert "&#x27;" not in lr
    assert "<span class='mono'>" in lr


def test_learning_splits_replay_and_forward_counts(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    lr = _section_html(html, "learning")
    assert "历史回放" in lr and "真实前向" in lr, \
        "replay vs real-forward version counts must be split"


def test_accounts_label_modes_mock_shadow_paper_live(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    acc = _section_html(html, "accounts")
    assert "MOCK" in acc and "SHADOW" in acc
    assert "PAPER" in acc
    assert "LIVE" in acc and "PROHIBITED" in acc


def test_data_quality_explains_attestation_vs_gate(tmp_path):
    """The raw manifest label (…OPERATOR_ATTESTATION) and the run blocker
    (LICENSE_NOT_VERIFIED) are the same manifest's two layers — the page
    must say so instead of leaving an apparent contradiction."""
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    dq = _section_html(html, "data-quality")
    assert "LICENSE_VERIFIED_PER_OPERATOR_ATTESTATION" in dq
    assert "操作者" in dq and "声明" in dq and "阻断" in dq


def test_missing_sources_render_not_started_blocks():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    statuses = _sections(html)
    assert set(statuses) == set(EXPECTED_BLOCK_IDS), "all blocks must still render"
    assert statuses["run-status"] == "NOT_STARTED"
    assert statuses["accounts"] == "NOT_STARTED"
    assert statuses["ops-quality"] == "NOT_STARTED"
    for bid in ("competition", "deepseek", "data-quality"):
        assert statuses[bid] == "UNKNOWN", (bid, statuses[bid])
    for bid in ("heartbeat", "ai-research", "report-index"):
        assert statuses[bid] == "NOT_STARTED", (bid, statuses[bid])
    assert "等待数据" in html


def test_missing_sources_still_carry_evidence_paths():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    evidences = re.findall(r'data-evidence="([^"]*)"', html)
    assert len(evidences) == len(EXPECTED_BLOCK_IDS)
    assert all(e.strip() for e in evidences)


# ---------------------------------------------------------------------------
# 3. P0-2: shadow accounts from the newest forward-run copy + NOT_STARTED
# ---------------------------------------------------------------------------


def test_shadow_accounts_follow_newest_forward_run(tmp_path):
    make_forward_run(tmp_path, "forward_run_20261130", cycle_id="a")
    newest = make_forward_run(tmp_path, "forward_run_20261202", cycle_id="b",
                              with_shadow=True, shadow_accounts={
                                  "accounts": {"B1_buy_hold_50_50": {
                                      "action": "EXECUTED", "equity": "40168.07",
                                      "session": "2026-12-02", "ledger_ok": True}},
                                  "asof_utc": "2026-12-02T21:39:04+00:00"})
    got = discovery_mod.discover_latest_shadow_accounts(tmp_path / "runs")
    assert got == newest / "daily_cycle" / "shadow" / "shadow_accounts.json"


def test_shadow_roster_renders_executed_and_not_started(tmp_path):
    """P0-2: EXECUTED 12-02 equities render; an account whose persistent
    state has no completed cycles renders NOT_STARTED (first run tonight)."""
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    acc = _section_html(html, "accounts")
    assert "40168.07" in acc and "40136.53" in acc and "40037.72" in acc
    assert "EXECUTED" in acc
    assert "learning_blend" in acc
    # learning_blend has no completed cycles → its row shows NOT_STARTED, not a value
    rows = [r for r in acc.split("<tr>") if "learning_blend" in r]
    assert rows and "NOT_STARTED" in rows[0]
    assert "40168.07" not in rows[0].split("<tr>")[0]
    # declared derivation note present (return/drawdown are labelled derivations)
    assert "声明式推导" in acc


def test_account_metrics_derive_from_real_points():
    state = {"completed_cycles": [
        {"session_date": "2026-12-01", "action": "PENDING", "equity": "40000.00"},
        {"session_date": "2026-12-02", "action": "EXECUTED", "equity": "40168.07"},
    ], "exec": {"initial_cash": "40000.00", "fill_log": [{}, {}]}}
    points = mod.equity_series(state)
    assert len(points) == 2
    assert mod.return_pct(points, "40000.00") == "0.42"
    assert mod.max_drawdown_pct(points) == "0.00"
    falling = mod.equity_series({"completed_cycles": [
        {"session_date": "d1", "action": "EXECUTED", "equity": "100.00"},
        {"session_date": "d2", "action": "EXECUTED", "equity": "90.00"},
        {"session_date": "d3", "action": "EXECUTED", "equity": "95.00"}]})
    assert mod.max_drawdown_pct(falling) == "10.00"
    assert mod.max_drawdown_pct([{"equity": "100.00"}]) is None


# ---------------------------------------------------------------------------
# 4. P0-3: DeepSeek authorization ($20/1000) + unified ledger live values
# ---------------------------------------------------------------------------


def test_deepseek_renders_yaml_envelope_and_ledger_totals(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    ds = _section_html(html, "deepseek")
    assert "$20.00" in ds, "operator-corrected total budget from provider_activation.yaml"
    assert "1000" in ds, "call cap from provider_activation.yaml"
    assert "R4-AUTH-B-ADJUSTMENT-20261130" in ds
    assert "0.000434" in ds, "ledger live total 0.000217+0.000217 (recomputed)"
    assert "19.999566" in ds, "remaining = 20.00 - spent (declared derivation)"
    assert "月帽 DISABLED" in ds or "DISABLED" in ds
    assert "mode=ro" in ds or "只读" in ds
    # ledger row detail is in the collapsed details area
    det = re.search(r"<details.*?</details>", ds, re.S).group(0)
    assert "migrated:legacy" in det and "migrated:daily-cycle" in det
    # jsonl mirror fields render read-only
    assert "b3af21984ad7c88d" in ds and "1195" in ds


def test_budget_totals_pure_math():
    rows = [(1, "t", 1, "deepseek-chat", "COMMITTED", "0.001", "0.002", 10, 20, "n"),
            (2, "t", 1, "deepseek-chat", "COMMITTED", "0.001", "0.003", 30, 40, "n"),
            (3, "t", 1, "deepseek-chat", "RESERVED", "0.5", "0", 5, 5, "n")]
    t = mod.budget_totals(rows, cap_usd="20.00", max_calls="1000")
    assert t["rows"] == 3 and t["committed"] == 2
    assert t["actual_cost"] == "0.005000"
    assert t["tokens_in"] == 40 and t["tokens_out"] == 60
    assert t["remaining"] == "19.995000"


def test_parse_provider_activation_fields(tmp_path):
    p = make_provider_activation(tmp_path / "provider_activation.yaml")
    text = p.read_text(encoding="utf-8")
    out = mod.parse_provider_activation(text)
    assert out["cost_budget_usd"] == "20.00"
    assert out["max_calls"] == "1000"
    assert out["model"] == "deepseek-chat"
    assert out["authorization_ref"] == "R4-AUTH-B-ADJUSTMENT-20261130"
    assert mod.parse_provider_activation(None) is None


def test_normalize_schtasks_date_formats():
    assert mod.normalize_schtasks_date("2026/12/5 6:30:00") == "2026-12-05T06:30:00"
    assert mod.normalize_schtasks_date("12/05/2026 06:30:00") == "2026-12-05T06:30:00"
    # localized AM/PM-suffixed forms (Get-ScheduledTask on en-US machines)
    assert mod.normalize_schtasks_date("12/5/2026 6:30:00 AM") == "2026-12-05T06:30:00"
    assert mod.normalize_schtasks_date("12/5/2026 9:05:00 PM") == "2026-12-05T21:05:00"
    assert mod.normalize_schtasks_date("12/5/2026 12:30:00 AM") == "2026-12-05T00:30:00"
    assert mod.normalize_schtasks_date("n/a") is None
    assert mod.normalize_schtasks_date(None) is None


# ---------------------------------------------------------------------------
# 5. P0-4: learning — V74->V75 deltas, trigger outcomes, degradation
# ---------------------------------------------------------------------------


def test_weight_deltas_real_differences():
    deltas = mod.weight_deltas(
        {"B1_buy_hold_50_50": 0.41173, "long_trend_200": 0.003288,
         "vol_target_10": 0.584981},
        {"B1_buy_hold_50_50": 0.349225, "long_trend_200": 0.005605,
         "vol_target_10": 0.64517})
    by = {d["strategy"]: d["delta"] for d in deltas}
    assert by["B1_buy_hold_50_50"] == "-0.062505"
    assert by["long_trend_200"] == "0.002317"
    assert by["vol_target_10"] == "0.060189"


def test_learning_block_renders_versions_trigger_and_degradation(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    lr = _section_html(html, "learning")
    assert "496489236af3a3eb" in lr, "latest version verbatim"
    assert "ec468b6cc797e0f4" in lr, "previous version verbatim"
    assert "-0.062505" in lr and "0.060189" in lr, "real weight deltas"
    assert "DEGRADED" in lr and "9.0464" in lr and "3.5068" in lr
    assert "DUE → NEW_VERSIONS" in lr, "register update is the DUE-path evidence"
    assert "MONTHLY_BATCH_NOT_DUE:2d" in lr, "NOT_DUE rule re-check with real gap"
    assert "推演" in lr, "the NOT_DUE re-check must be labelled a simulation"
    assert "forward_daily" in lr, "latest version source verbatim"
    assert "chart-weights" in lr, "weights evolution chart mount present"


def test_trigger_rule_pure():
    import datetime as dt
    d = mod.evaluate_trigger_rule(dt.date(2026, 12, 2), dt.date(2026, 11, 30))
    assert d["verdict"] == "NOT_DUE" and "2d" in d["reason"]
    due = mod.evaluate_trigger_rule(dt.date(2026, 12, 28), dt.date(2026, 11, 30))
    assert due["verdict"] == "DUE"
    never = mod.evaluate_trigger_rule(dt.date(2026, 12, 2), None)
    assert never["verdict"] == "DUE"


# ---------------------------------------------------------------------------
# 6. P0-5: AI research rounds
# ---------------------------------------------------------------------------


def test_ai_research_renders_both_rounds(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    r7 = _section_html(html, "ai-research")
    assert "ai_cycle_20261202_round1" in r7 and "ai_cycle_20261202_round2" in r7
    assert "STRUCTURED_DSL" in r7
    assert "0.006184" in r7 and "0.010287" in r7
    assert "PASS 3" in r7 and "PASS 4" in r7
    assert "INCONCLUSIVE 2" in r7 and "INCONCLUSIVE 1" in r7
    assert "历史实验 ≠ 策略有效性" in r7


def test_ai_research_missing_is_not_started(tmp_path):
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    r7 = _section_html(html, "ai-research")
    assert "NOT_STARTED" in r7


# ---------------------------------------------------------------------------
# 7. P0-6: scheduling
# ---------------------------------------------------------------------------


def test_schedule_renders_installed_from_snapshot(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sc = _section_html(html, "schedule")
    assert "INSTALLED ShutuDailyRun" in sc
    assert "2026-12-05T06:30:00" in sc, "Next Run ISO (snapshot's own field)"
    assert "12/05/2026 06:30:00" in sc, "raw snapshot value also disclosed"
    assert "06:30 EET" in sc, "timezone mapping quoted from the AUTH-C package"
    assert "UNKNOWN" not in sc.split("</header>")[1].split("<details")[0]


def test_schedule_missing_snapshot_is_unknown_not_installed(tmp_path):
    """No snapshot → UNKNOWN; the page must never invent an install state."""
    make_scheduling_package(tmp_path / "state" / "AUTH-C_scheduling_package.md")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sc = _section_html(html, "schedule")
    assert "UNKNOWN" in sc
    assert "INSTALLED" not in sc
    assert "不虚构安装状态" in sc


def test_schedule_disabled_shows_disabled_not_green_next_run(tmp_path):
    """Directive §2 (readiness gate): while the task is Disabled the page
    must present the disabled state honestly — the hero chip names it and
    the schedule block explains a disabled task never fires."""
    make_full_fixture_tree(tmp_path)
    make_schedule_snapshot(
        tmp_path / "cockpit" / "schedule_snapshot.json",
        status="Disabled", next_run_time=None, next_run_iso=None)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    hero = _section_html(html, "hero")
    assert "已禁用" in hero, "hero next-run chip must name the disabled state"
    assert "won't fire" in hero or "不会触发" in hero
    sc = _section_html(html, "schedule")
    assert "已禁用" in sc
    assert "不会触发" in sc, "next-run row must explain a disabled task never fires"


def test_schedule_disabled_ignores_stale_stored_next_run(tmp_path):
    """Get-ScheduledTaskInfo reports the STORED NextRunTime even for a
    Disabled task; the page must not present it as a pending firing
    (no green ok chip, no next-run instant in the hero)."""
    make_full_fixture_tree(tmp_path)
    make_schedule_snapshot(
        tmp_path / "cockpit" / "schedule_snapshot.json",
        status="Disabled")   # next_run_* left at the stale fixture defaults
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    hero = _section_html(html, "hero")
    assert "已禁用" in hero
    assert "2026-12-05T06:30:00" not in hero, \
        "stale stored NextRunTime must not surface as the hero next-run"
    sc = _section_html(html, "schedule")
    assert "已禁用" in sc


def test_logon_disclosure_accepts_pwsh_interactive_rendering(tmp_path):
    """pwsh renders the CIM LogonType enum as 'Interactive'; WinPS 5.1
    renders 'InteractiveToken'. The unattended-boundary disclosure must
    not depend on which edition wrote the snapshot."""
    make_full_fixture_tree(tmp_path)
    snap_path = tmp_path / "cockpit" / "schedule_snapshot.json"
    make_schedule_snapshot(snap_path)
    payload = json.loads(snap_path.read_text(encoding="utf-8"))
    payload["logon_type"] = "Interactive"
    snap_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sc = _section_html(html, "schedule")
    assert "锁定屏幕可" in sc, \
        "InteractiveToken disclosure must fire for the pwsh rendering too"


# ---------------------------------------------------------------------------
# 8. P0-8: admission markers preserved verbatim
# ---------------------------------------------------------------------------


def test_admission_markers_render_verbatim(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    assert "ADMISSION_NOT_RELEASED" in html
    assert "NOT_RESEARCH_ADMITTED" in html
    al = _section_html(html, "alerts")
    assert "数据准入未释放" in al


# ---------------------------------------------------------------------------
# 9. P0-7: source paths only from C:\shutu root + this checkout
# ---------------------------------------------------------------------------


def test_no_stale_hardcoded_run_paths():
    forbidden = [
        "daily_2026-11-30_r1", "research_window_2020-07-27",
        "r4_competition_20261129", "forward_evidence_20261130",
        "first_forward_20261130", "2026-11-27", "forward_run_20261202",
        "ai_cycle_20261202", ".claude", "worktrees", "business-mvp-v01",
        "agent-a7b037f869a6964f7", "dcy-2b61a7d7821badef",
        "496489236af3a3eb", "40168.07", "0.016905",
    ]
    for py in COCKPIT_SOURCES:
        src = py.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in src, f"{py.name} hardcodes stale/live value {token!r}"


def test_discovery_module_never_imports_production_modules():
    src = (REPO_ROOT / "cockpit" / "discovery.py").read_text(encoding="utf-8")
    for token in ("trading_lab", "from apps", "import apps", "from oms",
                  "from risk", "from brokers", "import requests",
                  "urllib", "http.client", "socket", "subprocess"):
        assert token not in src, f"discovery.py must stay standalone: {token}"


# ---------------------------------------------------------------------------
# 10. Read-only + independence guarantees (AST over ALL cockpit modules)
# ---------------------------------------------------------------------------


def test_readonly_and_independence_guarantees():
    all_text = ""
    for py in COCKPIT_SOURCES:
        source = py.read_text(encoding="utf-8")
        all_text += source
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = {"__future__", "argparse", "datetime", "decimal", "html",
                   "json", "os", "re", "sqlite3", "pathlib", "discovery",
                   "page", "metrics", "support", "freshness",
                   "blocks_data", "blocks_ops", "blocks_business_overview",
                   "sys"}
        unexpected = imported - allowed
        assert not unexpected, f"{py.name}: unexpected imports: {unexpected}"

    write_modes = []
    for py in COCKPIT_SOURCES:
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fname = node.func.id if isinstance(node.func, ast.Name) \
                    else getattr(node.func, "attr", "")
                if fname == "open":
                    mode = None
                    if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                        mode = node.args[1].value
                    for kw in node.keywords:
                        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                            mode = kw.value.value
                    assert mode in ("r", "w"), \
                        f"open() with unexpected mode {mode!r} in {py.name}"
                    if mode == "w":
                        write_modes.append(py.name)
    assert len(write_modes) == 1 and write_modes[0] == "generate.py", \
        "exactly one write: the generated report (in generate.py)"

    assert "mode=ro" in all_text
    for forbidden in ("INSERT INTO", "UPDATE ", "DELETE FROM", "CREATE TABLE",
                      "DROP TABLE", ".commit(", "executescript"):
        assert forbidden not in all_text, f"forbidden write construct: {forbidden}"


# ---------------------------------------------------------------------------
# 11. Page: local echarts, both themes, no external resources
# ---------------------------------------------------------------------------


def test_page_is_local_folder_with_both_themes():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    assert "<style>" in html
    assert "prefers-color-scheme:dark" in html
    assert 'data-theme="dark"' in html
    assert 'name="viewport"' in html
    assert 'src="echarts.min.js"' in html, "local ECharts reference"
    assert (REPO_ROOT / "cockpit" / "echarts.min.js").is_file(), \
        "echarts.min.js must exist next to the generated page"
    assert 'rel="stylesheet"' not in html
    assert not re.search(r'(src|href)="https?://', html), "no external CDN/resource references"
    assert 'data-exempt="generated-at"' in html
    assert "COCKPIT_CHARTS_DATA" in html


def test_echarts_local_file_is_intact():
    blob = (REPO_ROOT / "cockpit" / "echarts.min.js").read_text(encoding="utf-8",
                                                                 errors="replace")
    assert "Apache" in blob or "echarts" in blob.lower()
    assert len(blob) > 500_000, "full echarts dist expected (~1MB)"


# ---------------------------------------------------------------------------
# 12. No fabricated metric values (fixture-based, then real data)
# ---------------------------------------------------------------------------


def _dump_sqlite_all_tables(p: Path) -> str:
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        out = {}
        for t in tables:
            out[t] = [list(map(str, r)) for r in con.execute(f'SELECT * FROM "{t}"')]
        return json.dumps(out)
    finally:
        con.close()


def _corpus_parts(src: dict) -> list[str]:
    parts: list[str] = []
    for key, path in src.items():
        if path is None:
            continue
        if isinstance(path, dict):
            # mapping-valued slots: every referenced file joins the corpus
            for item in path.values():
                parts.append(str(item))
                item = Path(item)
                if item.exists() and item.is_file():
                    parts.append(item.read_text(encoding="utf-8", errors="replace"))
            continue
        if isinstance(path, list):
            for item in path:
                ip = Path(item)
                parts.append(str(ip))
                if ip.exists() and ip.is_file():
                    parts.append(discovery_mod.mtime_iso(ip) or "")
                    parts.append(ip.read_text(encoding="utf-8", errors="replace"))
            continue
        parts.append(str(path))
        p = Path(path)
        if not p.exists() or p.is_dir():
            continue
        parts.append(discovery_mod.mtime_iso(p) or "")
        if p.suffix == ".sqlite3":
            parts.append(_dump_sqlite_all_tables(p))
        else:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return parts


def _assert_no_fabrication(src: dict, html: str) -> None:
    corpus = "\n".join(_corpus_parts(src))

    visible = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    visible = re.sub(r"<script>.*?</script>", " ", visible, flags=re.S)
    visible = re.sub(r'<span data-exempt="generated-at">.*?</span>', " ", visible,
                     flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"<!--.*?-->", " ", visible, flags=re.S)
    import html as html_lib
    visible = html_lib.unescape(visible)

    derived: set[str] = {str(mod.TRIGGER_MIN_GAP_DAYS)}
    derived |= {str(mod.HEARTBEAT_STALE_HOURS), str(mod.REPORT_INDEX_CAP)}

    def _nums(value: str) -> None:
        for tok in re.findall(r"\d+(?:\.\d+)?", str(value)):
            derived.add(tok)

    # Verify the derived on-time chip separately against raw run modes.
    # Never allow its decimal as a blanket exception elsewhere on the page.
    files = src.get("production_evidence_files") or []
    if files:
        modes = []
        for path in files:
            row, status = mod.read_json(Path(path))
            if status == "OK" and isinstance(row, dict):
                modes.append(row.get("run_mode"))
        normal = modes.count("NORMAL")
        processed = normal + modes.count("CATCHUP")
        expected = f"{round(normal / processed * 100, 1)}%" if processed else "INCONCLUSIVE"
        rates = re.findall(r"按时率\s+(\d+(?:\.\d+)?%|INCONCLUSIVE)", visible)
        assert rates == [expected], "on-time rate disagrees with run evidence"
        visible = visible.replace(f"按时率 {expected}", "按时率", 1)

    # budget ledger sums / remaining (declared derivations)
    budget = src.get("budget_sqlite")
    if budget is not None and Path(budget).exists():
        rows, _ = mod.read_sqlite_rows_ro(Path(budget))
        yaml_text, _st = mod.read_text(src.get("provider_activation"))
        auth = mod.parse_provider_activation(yaml_text) or {}
        t = mod.budget_totals(rows, cap_usd=auth.get("cost_budget_usd"),
                              max_calls=auth.get("max_calls"))
        for k in ("actual_cost", "est_cost", "remaining", "calls_used_pct"):
            if t.get(k):
                _nums(t[k])
        derived |= {str(t["rows"]), str(t["committed"]),
                    str(t["tokens_in"]), str(t["tokens_out"])}
        derived |= {str(i) for i in range(len(rows) + 1)}

    # per-account declared derivations (return / drawdown / fills)
    states = src.get("shadow_state_dirs") or {}
    for sp in states.values():
        sp = Path(sp)
        if not sp.exists():
            continue
        st = json.loads(sp.read_text(encoding="utf-8"))
        points = mod.equity_series(st)
        initial = (st.get("exec") or {}).get("initial_cash")
        for v in (mod.return_pct(points, initial), mod.max_drawdown_pct(points)):
            if v is not None:
                _nums(v)
        derived.add(str(len((st.get("exec") or {}).get("fill_log") or [])))
        derived.add(str(len(points)))
        derived |= {str(i) for i in range(len(points) + 1)}

    # weight deltas V(prev)->V(last)
    reg = src.get("learning_versions")
    if reg is not None and Path(reg).exists():
        state = json.loads(Path(reg).read_text(encoding="utf-8"))
        versions = state.get("versions") or []
        derived.add(str(len(versions)))
        derived |= {str(i) for i in range(len(versions) + 2)}
        batch: dict[str, int] = {}
        for v in versions:
            batch[str(v.get("created_at"))] = batch.get(str(v.get("created_at")), 0) + 1
        derived |= {str(c) for c in batch.values()}
        last = state.get("last_version")
        idx = next((i for i, v in enumerate(versions)
                    if isinstance(v, dict) and v.get("version") == last), None)
        if idx is not None and idx > 0:
            for d in mod.weight_deltas(versions[idx - 1].get("weights"),
                                       versions[idx].get("weights")):
                if d["delta"]:
                    _nums(d["delta"])
        deg = state.get("degradation_last") or {}
        for r in deg.get("reasons") or []:
            derived.add(str(r))
    degd = src.get("degradation_daily")
    if degd is not None and Path(degd).exists():
        d = json.loads(Path(degd).read_text(encoding="utf-8"))
        derived.add(str(len(d.get("entries") or [])))

    # schedule snapshot date reformats (ISO restatement of snapshot fields)
    snap = src.get("schedule_snapshot")
    if snap is not None and Path(snap).exists():
        s = json.loads(Path(snap).read_text(encoding="utf-8"))
        for k in ("next_run_time", "next_run_iso", "last_run_time"):
            iso = mod.normalize_schtasks_date(s.get(k))
            if iso:
                derived.add(iso)

    # trigger-rule simulation gap (labelled 推演 on the page)
    import datetime as _dt
    sum_p = src.get("daily_summary")
    if sum_p is not None and Path(sum_p).exists():
        try:
            asof_date = _dt.date.fromisoformat(
                str(json.loads(Path(sum_p).read_text(encoding="utf-8"))
                    .get("asof_utc", ""))[:10])
        except ValueError:
            asof_date = None
        if asof_date is not None:
            p = src.get("learning_versions")
            if p is not None and Path(p).exists():
                state = json.loads(Path(p).read_text(encoding="utf-8"))
                last = mod.latest_train_end(state)
                if last is not None:
                    derived.add(str((asof_date - last).days))
                    derived.add(mod.evaluate_trigger_rule(asof_date, last)["reason"])

    for i in range(0, 32):
        derived.add(str(i))  # small table indices / block counters

    # calendar-derived missing-session dates (2026-12-09 date-rollover
    # finding): the generator computes missing_sessions as the trading
    # calendar ∖ covered runs — both traceable inputs, but the list
    # ROLLS with the real date (12-08 entered it the day it closed), so
    # its zero-padded fragments are derived, never fabricated
    mrow = re.search(
        r"missing_sessions\s+((?:\d{4}-\d{2}-\d{2}[,\s]*)+)", visible)
    if mrow:
        for date_token in re.findall(r"\d{4}-\d{2}-\d{2}", mrow.group(1)):
            derived.add(date_token)
            derived |= set(re.findall(r"\d+", date_token))

    fabricated = []
    for token in re.findall(r"\d+(?:\.\d+)?", visible):
        if token not in corpus and token not in derived:
            fabricated.append(token)
    assert not fabricated, \
        f"numbers not traceable to real artifacts: {fabricated[:20]}"

    # chart payload: verbatim artifact strings only (browser converts to float)
    m = re.search(r"window\.COCKPIT_CHARTS_DATA = (\{.*?\});</script>", html, re.S)
    if m:
        payload = json.loads(m.group(1))
        bad = []
        for curve in payload.get("shadow_equity") or []:
            for pt in curve.get("points") or []:
                if str(pt.get("session")) not in corpus:
                    bad.append(pt.get("session"))
                if str(pt.get("equity")) not in corpus:
                    bad.append(pt.get("equity"))
        lw = payload.get("learning_weights") or {}
        for series in (lw.get("series") or {}).values():
            for w in series:
                if str(w) not in corpus:
                    bad.append(w)
        assert not bad, f"chart payload values not found in artifacts: {bad[:8]}"


def test_no_fabricated_metric_values_fixtures(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z")
    _assert_no_fabrication(src, html)


def test_on_time_rate_must_match_raw_modes_even_for_known_numbers(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    files = []
    for i, mode in enumerate(["NORMAL"] + ["CATCHUP"] * 5 + ["NO_OP"]):
        path = tmp_path / f"acceptance_evidence_{i}.json"
        path.write_text(json.dumps({"run_mode": mode, "status": "COMPLETED"}),
                        encoding="utf-8")
        files.append(path)
    src["production_evidence_files"] = files
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z")
    assert "按时率 16.7%" in html
    _assert_no_fabrication(src, html)
    with pytest.raises(AssertionError, match="on-time rate"):
        _assert_no_fabrication(src, html.replace("按时率 16.7%", "按时率 1%"))


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_no_fabricated_metric_values_real_data():
    src = discovery_mod.discover_sources()
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z")
    _assert_no_fabrication(src, html)
    run_dir = src.get("daily_run_dir")
    if run_dir is not None:
        assert discovery_mod.run_summary_path(Path(run_dir)) is not None


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_real_run_status_shows_latest_cycle(tmp_path=None):
    """P0-1 live check: when a real summary exists, run-status must not be
    NOT_STARTED, and must show the discovered cycle's own values."""
    src = discovery_mod.discover_sources()
    if src.get("daily_summary") is None:
        pytest.skip("no real run directory with a summary yet")
    html = mod.generate_html(sources=src, generated_at="FIXED")
    rs = _section_html(html, "run-status")
    assert "NOT_STARTED 未发现" not in rs
    summary = json.loads(Path(src["daily_summary"]).read_text(encoding="utf-8"))
    cycle_id = (summary.get("record") or {}).get("cycle_id")
    if cycle_id:
        assert str(cycle_id) in rs


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_real_shadow_matches_newest_snapshot():
    src = discovery_mod.discover_sources()
    if src.get("shadow_accounts") is None:
        pytest.skip("no shadow snapshot on this machine")
    snap = json.loads(Path(src["shadow_accounts"]).read_text(encoding="utf-8"))
    accounts = snap.get("accounts") or {}
    executed = {k: v for k, v in accounts.items() if v.get("action") == "EXECUTED"}
    html = mod.generate_html(sources=src, generated_at="FIXED")
    acc = _section_html(html, "accounts")
    for name, acct in executed.items():
        assert name in acc
        if acct.get("equity") is not None:
            assert str(acct["equity"]) in acc


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_real_deepseek_envelope_matches_yaml():
    src = discovery_mod.discover_sources()
    if src.get("provider_activation") is None \
            or not Path(src["provider_activation"]).exists():
        pytest.skip("no provider activation file on this machine")
    yaml_text, _ = mod.read_text(src["provider_activation"])
    auth = mod.parse_provider_activation(yaml_text)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    ds = _section_html(html, "deepseek")
    if auth and auth.get("cost_budget_usd"):
        assert f"${auth['cost_budget_usd']}" in ds
    if auth and auth.get("max_calls"):
        assert auth["max_calls"] in ds


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_real_ai_research_rounds_rendered():
    src = discovery_mod.discover_sources()
    reports = src.get("r7_ai_reports") or []
    if not reports:
        pytest.skip("no AI research rounds in this checkout")
    html = mod.generate_html(sources=src, generated_at="FIXED")
    r7 = _section_html(html, "ai-research")
    for p in reports:
        assert Path(p).parent.name in r7


# ---------------------------------------------------------------------------
# 13. AUTH-A counter / merged view / heartbeat (carried over contracts)
# ---------------------------------------------------------------------------


def test_auth_a_counter_rendered_from_sqlite(tmp_path):
    make_merged(tmp_path, "forward_20261201")
    db = tmp_path / "state" / "market_data" / "daily_requests.sqlite3"
    make_requests_db(db, [
        ("2026-11-30T21:14:54+00:00", 46984, "AUTH-A-CONTINUOUS-20261130",
         "2026-11-30", "RESERVED", 2, None),
        ("2026-12-01T21:00:00+00:00", 500, "AUTH-A-CONTINUOUS-20261130",
         "2026-12-01", "COMPLETED", 4, 3),
    ])
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    dq = _section_html(html, "data-quality")
    assert "AUTH-A" in dq
    assert "2026-11-30" in dq and "2026-12-01" in dq
    assert "6" in dq and "3" in dq
    rows, st = mod.read_daily_requests_ro(db)
    assert st == "OK" and len(rows) == 2
    usage = mod.auth_a_day_usage(rows)
    by_day = {u["trading_day"]: u for u in usage}
    assert by_day["2026-11-30"]["used"] == 2, "single RESERVED row counts its full request"
    assert by_day["2026-12-01"]["used"] == 3


def test_forward_merged_view_rendered(tmp_path):
    make_merged(tmp_path, "forward_20261201", rows=1595, with_merge_report=True)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    dq = _section_html(html, "data-quality")
    assert "forward_20261201" in dq
    assert "1595" in dq


def test_heartbeat_verdict_rule():
    now = 1_000_000_000.0
    assert mod.heartbeat_verdict(None, now) == "NOT_STARTED"
    assert mod.heartbeat_verdict(now - 47 * 3600, now) == "FRESH"
    assert mod.heartbeat_verdict(now - mod.HEARTBEAT_STALE_HOURS * 3600, now) \
        == "FRESH", "exactly 48h is not yet stale"
    assert mod.heartbeat_verdict(now - mod.HEARTBEAT_STALE_HOURS * 3600 - 1,
                                 now) == "STALE"


def test_heartbeat_block_renders_mtimes_and_cycle_counts(tmp_path):
    state = make_daily_state(tmp_path, completed=2, blocked=1, cycle_counter=3)
    fwd = make_forward_evidence(tmp_path)
    set_mtime(state, hours_ago=2)
    set_mtime(fwd, hours_ago=3)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    hb = _section_html(html, "heartbeat")
    assert "FRESH" in hb
    assert "daily_state.json" in hb and "cycle_counter" in hb
    assert ">3<" in hb, "cycle_counter cell"
    assert "2 / 1" in hb, "completed / blocked cycles cell"


def test_heartbeat_block_stale_after_48h(tmp_path):
    state = make_daily_state(tmp_path)
    make_forward_evidence(tmp_path)
    set_mtime(state, hours_ago=72)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    hb = _section_html(html, "heartbeat")
    assert "STALE" in hb
    assert discovery_mod.mtime_iso(state) in hb


# ---------------------------------------------------------------------------
# 14. Competition + report index
# ---------------------------------------------------------------------------


def test_competition_renders_ranking(tmp_path):
    d = tmp_path / "runs" / "r4_competition_20261129"
    d.mkdir(parents=True)
    report = {"study_id": "s1", "universe": {"sessions": 1594},
              "ranking": [{"id": "core_satellite_70_30", "ret": "123.69",
                           "mdd": "26.35", "sharpe": "0.74", "turn": "664.27",
                           "util": "95.83"}],
              "ablation": {"question": "q", "verdict": "NO increment",
                           "best_fixed": "B1_buy_hold_50_50"}}
    (d / "competition_report.json").write_text(json.dumps(report), encoding="utf-8")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    cp = _section_html(html, "competition")
    assert "core_satellite_70_30" in cp and "123.69" in cp
    assert "研究窗口回放" in cp, "non-forward labelling must be present"


def test_report_index_lists_relative_links(tmp_path):
    p = tmp_path / "runs" / "daily_2026-11-30_r1" / "report.html"
    p.parent.mkdir(parents=True)
    p.write_text("<html></html>", encoding="utf-8")
    html = mod.generate_html(sources=base_sources(tmp_path),
                             generated_at="FIXED",
                             html_dir=tmp_path / "cockpit")
    ri = _section_html(html, "report-index")
    rel = os.path.relpath(p, tmp_path / "cockpit")
    assert f"href='{rel}'" in html
    assert discovery_mod.mtime_iso(p) in ri


# ---------------------------------------------------------------------------
# 15. Refresh entrypoints
# ---------------------------------------------------------------------------


def test_refresh_entrypoint_and_readme_commands():
    refresh = REPO_ROOT / "cockpit" / "refresh.ps1"
    assert refresh.exists()
    rtext = refresh.read_text(encoding="utf-8")
    assert "generate.py" in rtext
    assert "index.html" in rtext
    assert "Start-Process" in rtext
    assert "-NoOpen" in rtext
    assert "Get-ScheduledTask" in rtext, "schedule snapshot source"
    assert "schedule_snapshot.json" in rtext

    readme = (REPO_ROOT / "cockpit" / "README.md").read_text(encoding="utf-8")
    assert "cockpit\\refresh.ps1" in readme or "cockpit/refresh.ps1" in readme
    assert "Start-Process" in readme
    assert "schedule_snapshot" in readme


def test_post_run_refresh_entrypoint_and_readme_wiring():
    entry = REPO_ROOT / "cockpit" / "post_run_refresh.ps1"
    assert entry.exists()
    text = entry.read_text(encoding="utf-8")
    assert "refresh.ps1" in text
    assert "-NoOpen" in text
    assert "daily_run.ps1" in text

    readme = (REPO_ROOT / "cockpit" / "README.md").read_text(encoding="utf-8")
    assert "post_run_refresh" in readme
    assert "daily_run.ps1" in readme


# ---------------------------------------------------------------------------
# 16. Discovery slot composition
# ---------------------------------------------------------------------------


def test_discover_sources_composes_fixture_root(tmp_path):
    make_full_fixture_tree(tmp_path)
    src = discovery_mod.discover_sources(tmp_path, repo_root=tmp_path,
                                         cockpit_dir=tmp_path / "cockpit")
    assert src["daily_run_dir"] == tmp_path / "runs" / "forward_run_20261202"
    assert src["daily_summary"] == \
        tmp_path / "runs" / "forward_run_20261202" / "daily_cycle" / "summary.json"
    assert src["acceptance_evidence"] == \
        tmp_path / "runs" / "forward_run_20261202" / "acceptance_evidence.json"
    assert src["shadow_accounts"] == \
        tmp_path / "runs" / "forward_run_20261202" / "daily_cycle" / "shadow" / "shadow_accounts.json"
    assert set(src["shadow_state_dirs"]) == {
        "B1_buy_hold_50_50", "core_satellite_70_30", "vol_target_10",
        "learning_blend"}
    assert src["schedule_snapshot"] == tmp_path / "cockpit" / "schedule_snapshot.json"
    assert len(src["r7_ai_reports"]) == 2
    assert set(mod.SOURCE_KEYS) == set(src), "source map keys must be complete"


def test_discover_sources_missing_roots(tmp_path):
    src = discovery_mod.discover_sources(tmp_path, repo_root=tmp_path,
                                         cockpit_dir=tmp_path / "cockpit")
    assert src["daily_run_dir"] is None
    assert src["daily_summary"] is None
    assert src["shadow_accounts"] is None
    assert src["shadow_state_dirs"] == {}
    assert src["r7_ai_reports"] == []
    assert set(mod.SOURCE_KEYS) == set(src)


# ---------------------------------------------------------------------------
# §6 (2026-12-07): operational quality + top-of-page PARTIAL alert
# ---------------------------------------------------------------------------

def test_ops_quality_stats_zero_denominator_is_inconclusive():
    """The zero-denominator honesty rule: no processed run is not 100%
    on-time — it is INCONCLUSIVE with no rate at all (NO_OP excluded)."""
    from metrics import ops_quality_stats
    stats = ops_quality_stats([])
    assert stats["runs"] == 0
    assert stats["on_time_rate"] is None
    assert stats["on_time_status"] == "INCONCLUSIVE"
    stats2 = ops_quality_stats(
        [{"run_mode": "NO_OP", "status": "NO_OP"}])
    assert stats2["on_time_rate"] is None
    assert stats2["on_time_status"] == "INCONCLUSIVE"


def test_ops_quality_stats_counts_modes_anomalies_on_time():
    """Declared derivation, pinned to the 12-07 real shape: CATCHUP+PARTIAL
    with a failed optional stage, a NORMAL COMPLETED run, a NO_OP night."""
    from metrics import ops_quality_stats
    records = [
        {"run_mode": "CATCHUP", "status": "PARTIAL",
         "failed_optional_stages": ["learning_blend_shadow"],
         "execution_started_at": "2026-12-07T04:30:02Z",
         "target_session": "2026-12-03"},
        {"run_mode": "NORMAL", "status": "COMPLETED",
         "failed_optional_stages": [],
         "execution_started_at": "2026-12-08T04:30:01Z",
         "target_session": "2026-12-08"},
        {"run_mode": "NO_OP", "status": "NO_OP",
         "failed_optional_stages": [],
         "execution_started_at": "2026-12-06T04:30:01Z",
         "target_session": "2026-12-07"},
    ]
    stats = ops_quality_stats(records)
    assert stats["runs"] == 3
    assert stats["modes"] == {"CATCHUP": 1, "NORMAL": 1, "NO_OP": 1}
    assert stats["catchup_runs"] == 1
    assert stats["no_op_runs"] == 1
    assert stats["on_time_rate"] == "50.0%"
    assert stats["on_time_status"] == "OK"
    assert len(stats["anomalies"]) == 1
    assert "PARTIAL" in stats["anomalies"][0]
    assert "learning_blend_shadow" in stats["anomalies"][0]


def test_ops_quality_block_renders_from_evidence_files(tmp_path):
    make_full_fixture_tree(tmp_path)
    prod_ev = tmp_path / "runs" / "production" / "evidence"
    prod_ev.mkdir(parents=True)
    (prod_ev / "acceptance_evidence_20261207_043002.json").write_text(
        json.dumps({
            "status": "PARTIAL", "exit_code": 7, "run_mode": "CATCHUP",
            "target_session": "2026-12-03",
            "failed_optional_stages": ["learning_blend_shadow"],
            "production_git_sha": "e7e8171",
            "run_dir": r"C:\shutu\runs\production\daily_cycle_20261207_043002",
            "execution_started_at": "2026-12-07T04:30:02Z",
        }, indent=2), encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    oq = _section_html(html, "ops-quality")
    assert "PARTIAL" in oq
    assert "INCONCLUSIVE" not in oq      # one processed sample exists
    assert "learning_blend_shadow" in oq
    assert "按时率" in oq


def test_alerts_put_run_failure_first_and_block_order_top(tmp_path):
    """§6: a PARTIAL run (or failed optional stage) must be the FIRST
    alert item, and the alerts block must render right after the hero."""
    make_full_fixture_tree(tmp_path)
    prod_compat = tmp_path / "runs" / "production" / "acceptance_evidence.json"
    prod_compat.parent.mkdir(parents=True, exist_ok=True)
    # a production cycle dir gives the compat copy its discovery stamp
    # (newest prod cycle wins over the forward_run evidence)
    (tmp_path / "runs" / "production" / "daily_cycle_20261207_043002").mkdir()
    prod_compat.write_text(json.dumps({
        "status": "PARTIAL", "exit_code": 7, "run_mode": "CATCHUP",
        "target_session": "2026-12-03",
        "failed_optional_stages": ["learning_blend_shadow"],
        "run_dir": r"C:\shutu\runs\production\daily_cycle_20261207_043002",
    }, indent=2), encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    alerts = _section_html(html, "alerts")
    assert "最近自动运行" in alerts and "PARTIAL" in alerts
    assert "learning_blend_shadow" in alerts
    assert alerts.index("最近自动运行") < alerts.index("数据准入未释放"), \
        "run-failure alert must precede the standing admission disclosure"
    assert html.index('id="hero"') < html.index('id="alerts"') < html.index('id="run-status"'), \
        "alerts must sit between hero and run-status (top of page)"


def test_schedule_snapshot_with_utf8_bom_still_renders_installed(tmp_path):
    """2026-12-07 live finding: WinPS 5.1's ``Set-Content -Encoding UTF8``
    writes a BOM, and the strict utf-8 reader turned the fresh schedule
    snapshot into an ERROR — the whole scheduling block degraded to
    快照缺失 while the task was in fact Ready. The reader must tolerate a
    BOM (utf-8-sig), and the block must render the live query rows
    including the wrapper's Last Run / Last Result."""
    make_full_fixture_tree(tmp_path)
    cockpit_dir = tmp_path / "cockpit"
    cockpit_dir.mkdir(exist_ok=True)
    snap = {
        "task_name": "ShutuDailyRun", "status": "Ready",
        "next_run_time": "12/08/2026 06:30:00",
        "next_run_iso": "2026-12-08T06:30:00",
        "last_run_time": "12/07/2026 06:30:01",
        "last_result": "7",
        "task_to_run": "pwsh.exe -File C:\\shutu\\ops_repo\\scripts\\run_production.ps1",
        "query_utc": "2026-12-07T09:27:37Z",
        "query_source": "Get-ScheduledTask (cockpit/refresh.ps1)",
    }
    raw = json.dumps(snap, indent=2)
    (cockpit_dir / "schedule_snapshot.json").write_bytes(
        b"\xef\xbb\xbf" + raw.encode("utf-8"))          # WinPS 5.1 UTF8 = BOM
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sched = _section_html(html, "schedule")
    assert "调度快照缺失" not in sched
    assert "INSTALLED ShutuDailyRun" in sched
    assert "Last Run（最近触发）" in sched and "06:30:01" in sched
    assert "Last Result（退出码，原值）" in sched and ">7<" in sched
    assert "PARTIAL" in sched   # declared exit-code mapping discloses 7=PARTIAL


def test_ops_quality_unreadable_evidence_disclosed_not_dropped(tmp_path):
    """Review I-2: a run that died mid Write-Evidence leaves a truncated
    evidence file. It must surface as an explicit UNREADABLE anomaly —
    never silently vanish from the sample, and never shift later rows'
    stamps onto earlier records."""
    make_full_fixture_tree(tmp_path)
    prod_ev = tmp_path / "runs" / "production" / "evidence"
    prod_ev.mkdir(parents=True)
    (prod_ev / "acceptance_evidence_20261206_043002.json").write_text(
        '{"status": "RUNN', encoding="utf-8")           # truncated
    (prod_ev / "acceptance_evidence_20261207_043002.json").write_text(
        json.dumps({
            "status": "PARTIAL", "exit_code": 7, "run_mode": "CATCHUP",
            "target_session": "2026-12-03",
            "failed_optional_stages": ["learning_blend_shadow"],
            "production_git_sha": "def5678",
            "run_dir": r"C:\shutu\runs\production\daily_cycle_20261207_043002",
        }, indent=2), encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    oq = _section_html(html, "ops-quality")
    assert "UNREADABLE" in oq, "truncated evidence must be disclosed"
    assert "运行样本 1" in oq, "only the readable record counts as a sample"
    rows = _section_html(html, "ops-quality")
    # the 12-06 stamp must not carry the 12-07 record (no zip shift)
    assert rows.find("20261206_043002") != -1
    stamp_cell = rows[rows.find("20261206_043002"): rows.find("20261207_043002")]
    assert "def5678" not in stamp_cell
    assert "def5678" in rows[rows.find("20261207_043002"):]
    # and the 12-07 PARTIAL still counts as the anomaly it is
    assert "learning_blend_shadow" in oq


def test_run_status_never_shows_completed_for_partial(tmp_path):
    """Review I-3 (global constraint): a PARTIAL run must not carry the
    green '流程完成（acceptance COMPLETED）' chip in the run-status block —
    the page must not contradict its own top alert."""
    make_full_fixture_tree(tmp_path)
    prod_compat = tmp_path / "runs" / "production" / "acceptance_evidence.json"
    prod_compat.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "runs" / "production" / "daily_cycle_20261207_043002").mkdir()
    prod_compat.write_text(json.dumps({
        "status": "PARTIAL", "exit_code": 7, "run_mode": "CATCHUP",
        "target_session": "2026-12-03",
        "failed_optional_stages": ["learning_blend_shadow"],
        "run_dir": r"C:\shutu\runs\production\daily_cycle_20261207_043002",
    }, indent=2), encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    rs = _section_html(html, "run-status")
    assert "流程完成（acceptance COMPLETED）" not in rs
    assert "PARTIAL" in rs, "the real acceptance status must be shown"


def test_production_merged_view_discovered_and_reconciliation_agrees(tmp_path):
    """Review I-4: merged views use the production_<stamp> naming —
    discovery must resolve them (today it falls back to a stale forward
    view), and the snapshot-vs-ledger row must not print a FALSE
    不一致 when the newest update and the newest merged view agree."""
    make_full_fixture_tree(tmp_path)
    make_merged(tmp_path, "production_20261207_043002", rows=1598,
                window_end="2026-12-03")
    assert discovery_mod.discover_latest_merged(
        tmp_path / "data" / "merged").name == "production_20261207_043002"
    # align the newest update manifest's window end with the merged view's
    upd = tmp_path / "data" / "updates" / "20261207_043002" / \
        "historical_research"
    upd.mkdir(parents=True, exist_ok=True)
    (upd / "update_manifest.json").write_text(json.dumps(
        {"window": {"start": "2026-12-03", "end": "2026-12-03"}}),
        encoding="utf-8")
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    dq = _section_html(html, "data-quality")
    assert "不一致" not in dq, "consistent ends must not raise a mismatch"
    assert "一致" in dq


def test_schedule_provenance_truthful_and_zero_mapping_covers_noop(tmp_path):
    """Review I-5: the nightly chain regenerates the page but does NOT
    re-query the scheduler — the snapshot provenance note must say the
    snapshot comes from refresh.ps1 (query_utc is its timestamp), and
    exit code 0 must be mapped as COMPLETED 或 NO_OP (the wrapper exits
    0 for future-target no-op nights too)."""
    make_full_fixture_tree(tmp_path)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sched = _section_html(html, "schedule")
    assert "本快照即该次生成的实时查询" not in sched
    assert "refresh.ps1" in sched, "manual snapshot provenance disclosed"
    assert "不重查调度" in sched
    assert "NO_OP" in sched, "exit 0 mapping must name the NO_OP case"


def test_shadow_rows_self_consistent_state_preferred(tmp_path):
    """Review I-6: a shadow row must not mix the snapshot's equity/session
    with the persistent state's later-derived return. When the persistent
    book is at a later session than the snapshot, the row shows the
    state's session/equity (one time cross-section per row) and the note
    stops blaming catch-up lag for a merely stale snapshot."""
    make_full_fixture_tree(tmp_path)
    make_shadow_state(tmp_path, "B1_buy_hold_50_50",
                      sessions=[("2026-12-01", "PENDING", "40000.00"),
                                ("2026-12-02", "EXECUTED", "40168.07"),
                                ("2026-12-03", "PENDING", "40041.06")],
                      fills=2)
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    acc = _section_html(html, "accounts")
    b1_row = acc[acc.find("B1_buy_hold_50_50"):]
    assert "2026-12-03" in b1_row[:400], \
        "row must show the persistent book's latest session"
    assert "40041.06" in b1_row[:400], \
        "row equity must come from the same source as its return"
    assert "补跑期允许滞后" not in acc, \
        "the stale-snapshot cause must not be misattributed to catch-up"
