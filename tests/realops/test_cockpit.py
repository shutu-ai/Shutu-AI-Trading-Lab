"""Cockpit (R5-R7 D线) read-only generator tests — phase 2 contracts.

Pinned contracts:

- Latest-run discovery: the generator never hardcodes a run directory.
  It scans C:\\shutu\\runs\\daily_* (and forward_run_*/daily_cycle),
  C:\\shutu\\data\\merged\\* and C:\\shutu\\data\\updates\\*, sorts by the
  timestamp parsed from the directory name, and renders the newest. Directory
  rotation must never show stale state as current and must never crash:
  the selected run is always labelled with its directory name, and a newer
  incomplete run directory (no summary.json yet) is disclosed in alerts.
- Missing real artifacts degrade gracefully: the affected block renders an
  honest NOT_STARTED / UNKNOWN section — never placeholder metrics, never a
  crashed page (all nine blocks still present).
- Real new artifacts render when present: tonight's forward merge view
  (merged/forward_*), the AUTH-A per-trading-day GET counter
  (state/market_data/daily_requests.sqlite3, opened mode=ro, counted with
  the ledger's conservative rule), and the learning version register
  (state/learning/versions.json). Missing = NOT_STARTED.
- No fabricated metric values: every number visible in the generated HTML
  must appear in the source artifacts (or be a count derived from them,
  or an explicitly-exempt generated timestamp).
- Read-only independence (AST over ALL cockpit modules): stdlib only, SQLite
  via mode=ro, exactly one write — the report itself — and no OMS/risk/ledger
  module or network imports.
- Refresh entrypoint: cockpit/refresh.ps1 regenerates the report and opens
  it; README documents the one-command refresh and the manual open commands.
- Phase 3 contracts:
  * heartbeat block — daily_state.json mtime + cycle counts + the newest
    forward-evidence mtime; >48h without updates renders STALE (last: ts),
    no data renders NOT_STARTED. Filesystem mtimes are real metadata and
    must round-trip through the same mtime_iso helper in the generator and
    the no-fabrication corpus.
  * degradation block — state/learning/degradation_daily.json is shown ONLY
    when the file exists; versions.json degradation fields render as
    OK / DEGRADED / NOT_EVALUABLE chips; a register without degradation
    fields renders UNKNOWN (no invented status).
  * challenger block — state/learning/challenger.json renders the real
    competition (CHALLENGER_LEADING / INCUMBENT_LEADING / INSUFFICIENT_DATA
    + both Sharpes + the verbatim no-auto-promotion note); missing file =
    NOT_STARTED.
  * R7 research block — artifacts/evidence/r7/registry/*.jsonl counts
    (HYPOTHESIZED / PASS / FAIL / INCONCLUSIVE) plus the newest cycle
    report's next_research_inputs; nothing registered = NOT_STARTED.
  * report index block — report.html / research.html files under the runs
    root with mtimes, newest first, linked by RELATIVE href (opens on this
    machine); none found = NOT_STARTED.
  * post_run_refresh.ps1 — thin wiring entrypoint that reuses refresh.ps1
    (defaults to -NoOpen for flow tails); README documents the handoff to
    the A-line daily_run.ps1 owner.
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

EXPECTED_BLOCK_IDS = [
    "run-status", "heartbeat", "data-quality", "competition", "shadow",
    "deepseek", "degradation", "learning", "champion", "r7-research",
    "alerts", "report-index", "milestones",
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
        "record": {"cycle_id": cycle_id, "action": action,
                   "decision_status": None, "reasons": ["ADMISSION_NOT_RELEASED"]},
        "data_admission": {"research_admitted": False,
                           "admission_blockers": ["ADMISSION_NOT_RELEASED"]},
        "honesty_labels": {"BROKER_BEHAVIOR": "MOCK_ONLY"},
    }
    (d / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return d


def make_forward_run(root: Path, name: str, *, cycle_id: str) -> Path:
    """The first-forward wrapper layout: runs/forward_run_<date>/daily_cycle/summary.json."""
    d = root / "runs" / name / "daily_cycle"
    d.mkdir(parents=True, exist_ok=True)
    summary = {"cycle_id": cycle_id, "action": "NO_TRADE",
               "asof_utc": "2026-12-01T22:30:00+00:00",
               "record": {"cycle_id": cycle_id, "action": "NO_TRADE"}}
    (d / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return root / "runs" / name


def make_merged(root: Path, name: str, *, rows: int = 1595,
                window_end: str = "2026-11-30", window_start: str = "2020-07-27",
                with_merge_report: bool = False,
                derivation_rule: str | None = None) -> Path:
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
    if derivation_rule:
        manifest["research_window_derivation"] = {"rule": derivation_rule}
    (d / "collection_manifest.json").write_text(
        json.dumps(manifest, indent=1), encoding="utf-8")
    if with_merge_report:
        report = {
            "tool": "merge-session-v1",
            "conflicts": [],
            "inputs": [
                {"role": "base", "path": str(root / "data" / "merged" / "base"),
                 "rows": 2 * rows, "manifest_sha256": "c" * 64},
                {"role": "update[0]",
                 "path": str(root / "data" / "updates" / "upd"), "rows": 2},
            ],
            "per_symbol": {"QQQ": {"rows": rows}, "SPY": {"rows": rows}},
            "window": {"start": window_start, "end": window_end},
        }
        (d / "merge-report.json").write_text(
            json.dumps(report, indent=1), encoding="utf-8")
    return d


def make_updates_dir(root: Path, name: str, *, with_manifest: bool = True,
                     rows: int = 1) -> Path:
    d = root / "data" / "updates" / name / "historical_research"
    d.mkdir(parents=True, exist_ok=True)
    if with_manifest:
        manifest = {
            "schema": "update-manifest-v1",
            "admission": {"status": "NOT_RESEARCH_ADMITTED"},
            "symbols": {"QQQ": {"row_count": rows}, "SPY": {"row_count": rows}},
        }
        (d / "update_manifest.json").write_text(
            json.dumps(manifest, indent=1), encoding="utf-8")
    return root / "data" / "updates" / name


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
    """rows: (ts_utc, pid, ref, trading_day, state, requested_count, actual_spent)"""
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


def make_versions_register(path: Path, versions: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "learning-versions-v1",
               "learning_method": "anti-vol-blend-v1",
               "versions": versions}
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


# ---------------------------------------------------------------------------
# Phase 3 fixtures (heartbeat / degradation / challenger / r7 / report index)
# ---------------------------------------------------------------------------


def make_daily_state(root: Path, *, completed: int = 0, blocked: int = 1,
                     cycle_counter: int = 1) -> Path:
    p = root / "state" / "daily_r4" / "daily_state.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "daily-state-v2",
        "strategy_version": "V2",
        "halted": False,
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


def make_degradation_daily(path: Path, *, status: str = "OK") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "degradation-daily-v1",
        "as_of": "2026-12-01",
        "status": status,
        "version": "v-test0001",
        "reasons": [],
        "evaluated_at": "2026-12-01T09:00:00+00:00",
    }
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return path


def make_versions_with_degradation(path: Path, *, status: str = "OK") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    note = {"version": "v-prev0001", "status": status,
            "reason": "sharpe window check on the closed application period",
            "applied_window": ["2026-10-31", "2026-11-30"],
            "evaluated_at": "2026-12-01T09:00:00+00:00"}
    versions = [
        {"version": "v-new00001", "method": "anti-vol-blend-v1",
         "train_end": "2026-11-30", "weights": {"QQQ": 0.5, "SPY": 0.5}},
        {**{"version": "v-prev0001", "method": "anti-vol-blend-v1",
            "train_end": "2026-10-31", "weights": {"QQQ": 0.5, "SPY": 0.5}},
         "degradation": note},
    ]
    payload = {"schema": "learning-versions-v1",
               "learning_method": "anti-vol-blend-v1",
               "versions": versions, "degradation_last": note}
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return path


def make_challenger_state(path: Path, *, status: str = "CHALLENGER_LEADING",
                          challenger_sharpe: float | None = 0.42,
                          incumbent_sharpe: float | None = 0.17,
                          history: list[dict] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "challenger_state_v1",
        "as_of": "2026-12-01",
        "updated_at": "2026-12-01T09:00:00+00:00",
        "status": status,
        "reason": (f"trailing 20-day Sharpe: challenger {challenger_sharpe} "
                   f"vs incumbent {incumbent_sharpe} -> {status}"),
        "window_days": 20,
        "evaluation_days": 20,
        "comparison_window": ["2026-11-01", "2026-11-28"],
        "challenger": {"id": "learning_blend", "version": "v-new00001",
                       "sharpe": challenger_sharpe},
        "incumbent": {"id": "core_satellite_70_30", "sharpe": incumbent_sharpe},
        "promotion": ("PROHIBITED: this competition only RECORDS status — "
                      "auto-promotion is disabled"),
        "history": history if history is not None else [
            {"as_of": "2026-12-01", "status": status,
             "challenger_sharpe": challenger_sharpe,
             "incumbent_sharpe": incumbent_sharpe, "evaluation_days": 20}],
    }
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return path


def _hyp_record(seq: int, hid: str, factor: str, symbol: str, *,
                status: str = "HYPOTHESIZED", verdict: str | None = None,
                reasons: list[str] | None = None) -> dict:
    return {"seq": seq, "digest": f"d{seq}" * 4, "prev_digest": "GENESIS",
            "hypothesis_id": hid, "factor_name": factor, "symbol": symbol,
            "statement": f"{symbol} {factor} statement",
            "status": status, "verdict": verdict, "reasons": reasons or [],
            "note": "", "ts_utc": f"2026-12-01T08:10:0{seq}.000000+00:00",
            "evidence_path": ""}


def _exp_record(seq: int, hid: str, factor: str, verdict: str) -> dict:
    return {"seq": seq, "hypothesis_id": hid, "factor_name": factor,
            "verdict": verdict, "note": f"note {seq}",
            "evidence_path": f"evidence/{hid}.json",
            "ts_utc": f"2026-12-01T08:20:0{seq}.000000+00:00",
            "digest": f"e{seq}" * 4, "prev_digest": "GENESIS"}


def make_r7_registry(registry_dir: Path, *, hypotheses: list[dict],
                     experiments: list[dict]) -> Path:
    registry_dir.mkdir(parents=True, exist_ok=True)
    hp = registry_dir / "hypotheses.jsonl"
    ep = registry_dir / "experiments.jsonl"
    hp.write_text("".join(json.dumps(h) + "\n" for h in hypotheses),
                  encoding="utf-8")
    ep.write_text("".join(json.dumps(e) + "\n" for e in experiments),
                  encoding="utf-8")
    return registry_dir


def default_r7_records() -> tuple[list[dict], list[dict]]:
    """3 hypotheses (1 archived-FAIL, 1 validated-PASS, 1 still HYPOTHESIZED)
    and 2 experiment verdicts (PASS + FAIL)."""
    h_fail = "aaaa0001", "momentum_20d", "QQQ"
    h_pass = "bbbb0002", "mean_reversion_zscore_5d", "SPY"
    h_open = "cccc0003", "momentum_20d", "SPY"
    hypotheses = [
        _hyp_record(1, *h_fail, status="HYPOTHESIZED"),
        _hyp_record(2, *h_pass, status="HYPOTHESIZED"),
        _hyp_record(3, *h_open, status="HYPOTHESIZED"),
        _hyp_record(4, *h_fail, status="ARCHIVED", verdict="FAIL",
                    reasons=["OOS_SHARPE_BELOW_FLOOR"]),
        _hyp_record(5, *h_pass, status="VALIDATED", verdict="PASS"),
    ]
    experiments = [
        _exp_record(1, h_fail[0], h_fail[1], "FAIL"),
        _exp_record(2, h_pass[0], h_pass[1], "PASS"),
    ]
    return hypotheses, experiments


def make_r7_cycle(root: Path, name: str = "cycle_20261215") -> Path:
    d = root / "artifacts" / "evidence" / "r7" / name
    d.mkdir(parents=True, exist_ok=True)
    report = {
        "study_id": "r7-c-line-research-cycle",
        "conclusion_label": "HIST-EXP-UNVERIFIED",
        "honesty_note": "历史实验 ≠ 策略有效性",
        "llm_participation": "NONE",
        "trial_budget": {"cap_per_round": 12, "registered_this_round": 3,
                         "deferred": 0},
        "universe": {"symbols": ["QQQ", "SPY"],
                     "window_start": "2020-07-27", "window_end": "2026-11-27"},
        "verdict_distribution": {"PASS": 1, "FAIL": 1, "INCONCLUSIVE": 0},
        "hypotheses": [],
        "next_research_inputs": {
            "falsified": [
                {"hypothesis_id": "aaaa0001", "factor_name": "momentum_20d",
                 "symbol": "QQQ", "verdict": "FAIL",
                 "reasons": ["OOS_SHARPE_BELOW_FLOOR"]},
            ],
            "open_combinations": [
                {"factor_name": "momentum_20d", "symbol": "SPY",
                 "hypothesis_id": "cccc0003"},
            ],
            "promotion_note": "PASS 的下一站是影子账户前向观察，需另行授权",
        },
        "limitations": ["raw prices, no corporate actions"],
    }
    (d / "research_report.json").write_text(json.dumps(report, indent=1),
                                            encoding="utf-8")
    return d


def make_report_files(root: Path,
                      entries: list[tuple[str, str]]) -> list[Path]:
    """entries: (run_dir_name, html_filename) created under root/runs/."""
    out = []
    for dir_name, fname in entries:
        p = root / "runs" / dir_name / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("<html><body>report</body></html>", encoding="utf-8")
        out.append(p)
    return out


def base_sources(root: Path) -> dict[str, Path | None]:
    """A coherent fixture source map over a tmp tree (all rotating slots set
    to what discovery would find in that tree; stable slots — including the
    repo-tree R7 evidence — point inside it, fully hermetic)."""
    return discovery_mod.discover_sources(root, repo_root=root)


# ---------------------------------------------------------------------------
# 1. Directory-name timestamp parsing
# ---------------------------------------------------------------------------


def test_dir_stamp_parses_all_live_naming_schemes():
    assert discovery_mod.dir_stamp("daily_2026-11-28") == (20261128, 0)
    assert discovery_mod.dir_stamp("daily_2026-11-30_r1") == (20261130, 1)
    assert discovery_mod.dir_stamp("daily_2026-12-01_r2") == (20261201, 2)
    assert discovery_mod.dir_stamp("daily_2026-12-01") == (20261201, 0)
    assert discovery_mod.dir_stamp("forward_20261201") == (20261201,)
    assert discovery_mod.dir_stamp("forward_20261201_run") == (20261201,)
    assert discovery_mod.dir_stamp("forward_run_20261201") == (20261201, 99)
    assert discovery_mod.dir_stamp("20261128") == (20261128,)
    assert discovery_mod.dir_stamp("20261201_223000") == (20261201, 223000)
    assert discovery_mod.dir_stamp("20261130_backfill_r3") == (20261130,)
    assert discovery_mod.dir_stamp("20261128_backfill") == (20261128,)
    assert discovery_mod.dir_stamp("r4_competition_20261129") == (20261129,)
    assert discovery_mod.dir_stamp("cline-first-run-20261128") == (20261128,)
    assert discovery_mod.dir_stamp("research_window_2020-07-27_2026-11-27") == (20261127,)
    assert discovery_mod.dir_stamp("junk") is None
    assert discovery_mod.dir_stamp("logs") is None


def test_dir_stamp_orders_rotation_correctly():
    names = ["daily_2026-11-28", "daily_2026-11-30_r1", "daily_2026-12-01",
             "daily_2026-11-30_r2", "daily_2026-11-30"]
    ranked = sorted(names, key=lambda n: discovery_mod.dir_stamp(n) or ())
    assert ranked[-1] == "daily_2026-12-01"
    assert ranked[-2] == "daily_2026-11-30_r2"


# ---------------------------------------------------------------------------
# 2. Latest-run discovery + rotation safety
# ---------------------------------------------------------------------------


def test_discover_daily_run_picks_latest_and_survives_rotation(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-28", cycle_id="old-28")
    r1 = make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1-30")
    assert discovery_mod.discover_latest_daily_run(tmp_path / "runs") == r1

    # a newer plain daily dir wins
    newer = make_daily_run(tmp_path, "daily_2026-12-01", cycle_id="new-01")
    assert discovery_mod.discover_latest_daily_run(tmp_path / "runs") == newer

    # rotation: deleting the newest falls back — never None, never crash
    import shutil
    shutil.rmtree(newer)
    assert discovery_mod.discover_latest_daily_run(tmp_path / "runs") == r1


def test_discover_daily_run_includes_forward_wrapper_layout(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    fwd = make_forward_run(tmp_path, "forward_run_20261201", cycle_id="fwd-01")
    assert discovery_mod.discover_latest_daily_run(tmp_path / "runs") == fwd


def test_incomplete_newest_run_dir_is_skipped_and_disclosed(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    (tmp_path / "runs" / "daily_2026-12-01").mkdir(parents=True)
    # newest dir exists but has produced no summary.json yet (run in flight)
    assert discovery_mod.discover_latest_daily_run(
        tmp_path / "runs").name == "daily_2026-11-30_r1"
    stale = discovery_mod.discover_newer_incomplete_runs(
        tmp_path / "runs", "daily_2026-11-30_r1")
    assert stale == ["daily_2026-12-01"]


def test_discover_merged_and_updates(tmp_path):
    make_merged(tmp_path, "research_window_2020-07-27_2026-11-27", rows=1594,
                window_end="2026-11-27")
    make_merged(tmp_path, "20261128", rows=1594, window_end="2026-11-28")
    fwd = make_merged(tmp_path, "forward_20261201", rows=1595,
                      with_merge_report=True)
    assert discovery_mod.discover_latest_merged(tmp_path / "data" / "merged") == fwd
    fwd_run = make_merged(tmp_path, "forward_20261201_run", rows=1595)
    assert discovery_mod.discover_latest_merged(tmp_path / "data" / "merged") == fwd_run

    make_updates_dir(tmp_path, "20261128_backfill")
    make_updates_dir(tmp_path, "20261130_backfill_r3")
    upd_stamp = make_updates_dir(tmp_path, "20261201_223000", with_manifest=False)
    assert discovery_mod.discover_latest_updates(tmp_path / "data" / "updates") == upd_stamp


def test_discovery_returns_none_when_roots_missing(tmp_path):
    assert discovery_mod.discover_latest_daily_run(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_merged(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_updates(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_forward_evidence(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_learning_replay(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_competition(tmp_path / "nope") is None
    assert discovery_mod.discover_latest_first_forward(tmp_path / "nope") is None


def test_discover_sources_composes_fixture_root(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    make_merged(tmp_path, "forward_20261201")
    make_updates_dir(tmp_path, "20261130_backfill_r3")
    src = discovery_mod.discover_sources(tmp_path)
    assert src["daily_run_dir"] == tmp_path / "runs" / "daily_2026-11-30_r1"
    assert src["merged_dir"] == tmp_path / "data" / "merged" / "forward_20261201"
    assert src["updates_dir"] == tmp_path / "data" / "updates" / "20261130_backfill_r3"
    assert src["daily_summary"] == src["daily_run_dir"] / "summary.json"
    # stable slots resolve inside the given root, never another machine path
    assert src["daily_requests_sqlite"] == tmp_path / "state" / "market_data" / "daily_requests.sqlite3"
    assert src["learning_versions"] == tmp_path / "state" / "learning" / "versions.json"
    assert set(mod.SOURCE_KEYS) == set(src), "source map keys must be complete"


# ---------------------------------------------------------------------------
# 3. Graceful NOT_STARTED degradation when nothing exists
# ---------------------------------------------------------------------------


def test_missing_sources_render_not_started_blocks():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    statuses = _sections(html)
    assert set(statuses) == set(EXPECTED_BLOCK_IDS), "all blocks must still render"
    assert statuses["shadow"] == "NOT_STARTED"
    assert statuses["run-status"] == "NOT_STARTED"
    for bid in ("data-quality", "competition", "learning"):
        assert statuses[bid] == "UNKNOWN", (bid, statuses[bid])
    for bid in ("heartbeat", "degradation", "r7-research", "report-index",
                "champion"):
        assert statuses[bid] == "NOT_STARTED", (bid, statuses[bid])
    assert "NOT_STARTED" in html
    assert "等待数据" in html


def test_missing_sources_still_carry_evidence_paths():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    evidences = re.findall(r'data-evidence="([^"]*)"', html)
    assert len(evidences) == len(EXPECTED_BLOCK_IDS)
    assert all(e.strip() for e in evidences), "evidence annotation even when files are missing"


# ---------------------------------------------------------------------------
# 4. Rotation: the page shows the latest run, labelled with its directory
# ---------------------------------------------------------------------------


def test_page_renders_latest_cycle_after_rotation(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="cy-old")
    make_merged(tmp_path, "forward_20261201")
    make_updates_dir(tmp_path, "20261130_backfill_r3")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    assert "daily_2026-11-30_r1" in html  # selected run dir is labelled
    assert "cy-old" in html

    # tonight's run lands in a NEW directory — the page must follow it
    make_daily_run(tmp_path, "daily_2026-12-01", cycle_id="cy-new")
    html2 = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    assert "daily_2026-12-01" in html2
    assert "cy-new" in html2
    assert "cy-old" not in html2, "stale cycle must not render as current"

    # rotation removes the newest dir → honest fallback, no crash
    import shutil
    shutil.rmtree(tmp_path / "runs" / "daily_2026-12-01")
    html3 = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    assert "cy-old" in html3 and "daily_2026-11-30_r1" in html3


def test_incomplete_newest_run_disclosed_in_alerts(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    (tmp_path / "runs" / "daily_2026-12-01").mkdir(parents=True)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    assert "daily_2026-12-01" in html, "newer incomplete run dir must be disclosed"
    assert "cy-old" in html or "daily_2026-11-30_r1" in html


# ---------------------------------------------------------------------------
# 5. AUTH-A per-trading-day GET counter (mode=ro, conservative rule)
# ---------------------------------------------------------------------------


def test_auth_a_counter_rendered_from_sqlite(tmp_path):
    make_merged(tmp_path, "forward_20261201")
    db = tmp_path / "state" / "market_data" / "daily_requests.sqlite3"
    make_requests_db(db, [
        ("2026-11-30T21:14:54+00:00", 46984, "AUTH-A-CONTINUOUS-20261130",
         "2026-11-30", "RESERVED", 2, None),
        ("2026-11-30T21:44:55+00:00", 41944, "AUTH-A-CONTINUOUS-20261130",
         "2026-11-30", "RESERVED", 4, None),
        ("2026-12-01T21:00:00+00:00", 500, "AUTH-A-CONTINUOUS-20261201",
         "2026-12-01", "COMPLETED", 4, 3),
    ])
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    dq = re.search(r'<section class="block[^"]*" id="data-quality".*?</section>',
                   html, re.S).group(0)
    assert "AUTH-A" in dq
    assert "2026-11-30" in dq and "2026-12-01" in dq
    assert "AUTH-A-CONTINUOUS-20261130" in dq
    # conservative accounting: RESERVED rows count full request (2+4=6);
    # COMPLETED counts actual spend (3) — mirrored from the ledger's used()
    assert "6" in dq and "3" in dq
    assert "mode=ro" in dq or "只读" in dq
    rows, st = mod.read_daily_requests_ro(db)
    assert st == "OK" and len(rows) == 3
    usage = mod.auth_a_day_usage(rows)
    by_day = {u["trading_day"]: u for u in usage}
    assert by_day["2026-11-30"]["used"] == 6
    assert by_day["2026-12-01"]["used"] == 3
    assert by_day["2026-12-01"]["completed_rows"] == 1


def test_auth_a_missing_is_not_started(tmp_path):
    make_merged(tmp_path, "forward_20261201")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dq = re.search(r'<section class="block[^"]*" id="data-quality".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in dq
    assert "daily_requests.sqlite3" in dq


# ---------------------------------------------------------------------------
# 6. Forward merge view + learning registry (real new artifacts)
# ---------------------------------------------------------------------------


def test_forward_merged_view_rendered(tmp_path):
    make_merged(tmp_path, "forward_20261201", rows=1595, with_merge_report=True)
    make_updates_dir(tmp_path, "20261130_backfill_r3", rows=1)
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dq = re.search(r'<section class="block[^"]*" id="data-quality".*?</section>',
                   html, re.S).group(0)
    assert "forward_20261201" in dq
    assert "2026-11-30" in dq  # window end
    assert "1595" in dq        # per-symbol row counts
    assert "update[0]" in dq   # merge-report inputs disclosed
    assert "20261130_backfill_r3" in dq  # latest updates dir disclosed


def test_learning_registry_rendered_when_present(tmp_path):
    make_versions_register(
        tmp_path / "state" / "learning" / "versions.json",
        [{"version": "v-" + "x" * 8, "method": "anti-vol-blend-v1",
          "train_end": "2026-10-31", "weights": {"QQQ": 0.5, "SPY": 0.5}}])
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    lr = re.search(r'<section class="block[^"]*" id="learning".*?</section>',
                   html, re.S).group(0)
    assert "versions.json" in lr
    assert "2026-10-31" in lr          # registry's last train_end drives the view
    assert "1" in lr                   # version count


def test_learning_registry_missing_is_not_started(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    lr = re.search(r'<section class="block[^"]*" id="learning".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in lr
    assert "versions.json" in lr, "the probed registry path must be disclosed"


# ---------------------------------------------------------------------------
# 7. No stale hardcoded run directories anywhere in the generator
# ---------------------------------------------------------------------------


def test_no_stale_hardcoded_run_paths():
    forbidden = [
        "daily_2026-11-30_r1", "research_window_2020-07-27",
        "r4_competition_20261129", "r4_learning_20261129",
        "forward_evidence_20261130", "cline-first-run-20261128",
        "first_forward_20261130", "2026-11-27",
    ]
    for py in COCKPIT_SOURCES:
        src = py.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in src, f"{py.name} hardcodes stale path fragment {token!r}"


# ---------------------------------------------------------------------------
# 8. Read-only + independence guarantees (AST over both cockpit modules)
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
        allowed = {"__future__", "argparse", "datetime", "html", "json",
                   "os", "re", "sqlite3", "pathlib", "discovery", "page",
                   "sys"}
        unexpected = imported - allowed
        assert not unexpected, f"{py.name}: unexpected imports: {unexpected}"

    # across both modules: exactly one file write — the generated report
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
                    assert mode in ("r", "w"), f"open() with unexpected mode {mode!r} in {py.name}"
                    if mode == "w":
                        write_modes.append(py.name)
    assert len(write_modes) == 1 and write_modes[0] == "generate.py", \
        "exactly one write: the generated report (in generate.py)"

    assert "mode=ro" in all_text
    for forbidden in ("INSERT INTO", "UPDATE ", "DELETE FROM", "CREATE TABLE",
                      "DROP TABLE", ".commit(", "executescript"):
        assert forbidden not in all_text, f"forbidden write construct: {forbidden}"


# ---------------------------------------------------------------------------
# 9. Single-file page: inline styling, both themes, no external references
# ---------------------------------------------------------------------------


def test_page_is_self_contained_with_both_themes():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    assert "<style>" in html
    assert "prefers-color-scheme:dark" in html
    assert 'data-theme="dark"' in html
    assert 'name="viewport"' in html
    assert "<script src=" not in html
    assert 'rel="stylesheet"' not in html
    assert not re.search(r'(src|href)="https?://', html), "no external CDN/resource references"
    assert 'data-exempt="generated-at"' in html


# ---------------------------------------------------------------------------
# 10. No fabricated metric values (fixture-based, then real data when present)
# ---------------------------------------------------------------------------


def _dump_sqlite_all_tables(p: Path) -> str:
    """Full read-only dump of every table in a sqlite file (test-side corpus)."""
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


def _corpus_parts(src: dict[str, Path | None]) -> list[str]:
    parts: list[str] = []
    for path in src.values():
        if path is None:
            continue
        if isinstance(path, list):
            # disclosed run-directory names / report-index entries are real;
            # the index entries carry filesystem mtimes the page may show
            for item in path:
                ip = Path(item)
                parts.append(str(ip))
                if ip.exists() and ip.is_file():
                    parts.append(discovery_mod.mtime_iso(ip) or "")
            continue
        parts.append(str(path))
        p = Path(path)
        if not p.exists() or p.is_dir():
            continue
        # filesystem mtimes are real, sourceable metadata the page may display
        parts.append(discovery_mod.mtime_iso(p) or "")
        if p.suffix == ".sqlite3":
            parts.append(_dump_sqlite_all_tables(p))
        else:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return parts


def _assert_no_fabrication(src: dict[str, Path | None], html: str) -> None:
    corpus = "\n".join(_corpus_parts(src))

    visible = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    visible = re.sub(r"<script>.*?</script>", " ", visible, flags=re.S)
    visible = re.sub(r'<span data-exempt="generated-at">.*?</span>', " ", visible, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"<!--.*?-->", " ", visible, flags=re.S)
    import html as html_lib
    visible = html_lib.unescape(visible)

    derived: set[str] = {str(mod.TRIGGER_MIN_GAP_DAYS)}
    derived |= {str(mod.HEARTBEAT_STALE_HOURS), str(mod.REPORT_INDEX_CAP)}
    # counts derived from real sources are allowed (rank/index columns, sums)
    req = src.get("daily_requests_sqlite")
    if req is not None and Path(req).exists():
        rows, _ = mod.read_daily_requests_ro(Path(req))
        usage = mod.auth_a_day_usage(rows)
        derived |= {str(u["used"]) for u in usage}
        derived |= {str(u["reserved_rows"]) for u in usage}
        derived |= {str(u["completed_rows"]) for u in usage}
        derived |= {str(len(rows)), str(len(usage))}
    ds = src.get("daily_state")
    if ds is not None and Path(ds).exists():
        try:
            dstate = json.loads(Path(ds).read_text(encoding="utf-8"))
        except ValueError:
            dstate = {}
        derived |= {str(len(dstate.get("completed_cycles") or [])),
                    str(len(dstate.get("blocked_cycles") or []))}
        cc = dstate.get("cycle_counter")
        if cc is not None:
            derived.add(str(cc))
    hyp = src.get("r7_hypotheses")
    if hyp is not None and Path(hyp).exists():
        rows, _ = mod.read_jsonl(Path(hyp))
        latest: dict[str, dict] = {}
        for r in rows:
            hid = str(r.get("hypothesis_id"))
            if hid and hid != "None":
                latest[hid] = r
        derived |= {str(len(rows)), str(len(latest))}
        derived |= {str(i) for i in range(len(latest) + 1)}
        derived.add(str(sum(1 for r in latest.values()
                            if r.get("status") == "HYPOTHESIZED")))
    exps = src.get("r7_experiments")
    if exps is not None and Path(exps).exists():
        rows, _ = mod.read_jsonl(Path(exps))
        derived |= {str(len(rows))}
        derived |= {str(i) for i in range(len(rows) + 1)}
        for verdict in ("PASS", "FAIL", "INCONCLUSIVE"):
            derived.add(str(sum(1 for r in rows if r.get("verdict") == verdict)))
    idx = src.get("report_html_index") or []
    derived |= {str(len(idx))}
    derived |= {str(i) for i in range(len(idx) + 1)}
    chal = src.get("challenger_state")
    if chal is not None and Path(chal).exists():
        try:
            ch = json.loads(Path(chal).read_text(encoding="utf-8"))
        except ValueError:
            ch = {}
        derived |= {str(len(ch.get("history") or []))}
        derived |= {str(i) for i in range(min(10, len(ch.get("history") or [])) + 1)}
    for key, inner in (("competition_report", "ranking"),
                       ("learning_replay", "versions")):
        p = src.get(key)
        if p is not None and Path(p).exists():
            data = json.loads(Path(p).read_text(encoding="utf-8"))
            derived |= {str(i) for i in range(0, len(data.get(inner) or []) + 1)}
    # trigger-rule simulation gap (labelled 推演 on the page): asof minus the
    # newest recorded train_end from the registry, else the replay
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
            for key in ("learning_versions", "learning_replay"):
                p = src.get(key)
                if p is not None and Path(p).exists():
                    state = json.loads(Path(p).read_text(encoding="utf-8"))
                    last = mod.latest_train_end(state)
                    if last is not None:
                        derived.add(str((asof_date - last).days))
                        break
    for i in range(0, 21):
        derived.add(str(i))  # small table indices / block counters

    fabricated = []
    for token in re.findall(r"\d+(?:\.\d+)?", visible):
        if token not in corpus and token not in derived:
            fabricated.append(token)
    assert not fabricated, f"numbers not traceable to real artifacts: {fabricated[:20]}"


def test_no_fabricated_metric_values_fixtures(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    make_merged(tmp_path, "forward_20261201", rows=1595, with_merge_report=True)
    make_updates_dir(tmp_path, "20261130_backfill_r3", rows=1)
    db = tmp_path / "state" / "market_data" / "daily_requests.sqlite3"
    make_requests_db(db, [
        ("2026-11-30T21:14:54+00:00", 1, "AUTH-A-CONTINUOUS-20261130",
         "2026-11-30", "RESERVED", 2, None),
        ("2026-11-30T21:44:55+00:00", 2, "AUTH-A-CONTINUOUS-20261130",
         "2026-11-30", "COMPLETED", 4, 3),
    ])
    make_versions_register(tmp_path / "state" / "learning" / "versions.json",
                           [{"version": "v-abcd", "method": "anti-vol-blend-v1",
                             "train_end": "2026-10-31", "weights": {"QQQ": 0.5}}])
    src = base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z")
    _assert_no_fabrication(src, html)


@pytest.mark.skipif(not SHUTU_REAL, reason="live C:\\shutu artifacts not present")
def test_no_fabricated_metric_values_real_data():
    src = discovery_mod.discover_sources()
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z")
    _assert_no_fabrication(src, html)
    # the selected run dir must actually hold a summary — never a stale label
    run_dir = src.get("daily_run_dir")
    if run_dir is not None:
        assert (Path(run_dir) / "summary.json").exists()


# ---------------------------------------------------------------------------
# 11. Every block carries evidence paths (fixture-based)
# ---------------------------------------------------------------------------


def test_every_block_carries_evidence_paths(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    make_merged(tmp_path, "forward_20261201")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    evidences = re.findall(r'data-evidence="([^"]*)"', html)
    assert len(evidences) == len(EXPECTED_BLOCK_IDS)
    assert all(e.strip() for e in evidences)


def test_first_forward_evidence_missing_marks_not_started(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    (tmp_path / "runs" / "first_forward_20261130").mkdir(parents=True)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    run_status_block = re.search(
        r'<section class="block[^"]*" id="run-status".*?</section>', html, re.S).group(0)
    assert "NOT_STARTED" in run_status_block
    assert "acceptance_evidence.json" in run_status_block


# ---------------------------------------------------------------------------
# 12. Refresh entrypoint (one command: regenerate + open)
# ---------------------------------------------------------------------------


def test_refresh_entrypoint_and_readme_commands():
    refresh = REPO_ROOT / "cockpit" / "refresh.ps1"
    assert refresh.exists(), "cockpit/refresh.ps1 must exist"
    rtext = refresh.read_text(encoding="utf-8")
    assert "generate.py" in rtext
    assert "index.html" in rtext
    assert "Start-Process" in rtext
    assert "-NoOpen" in rtext, "wiring needs a no-open variant"

    readme = (REPO_ROOT / "cockpit" / "README.md").read_text(encoding="utf-8")
    assert "cockpit\\refresh.ps1" in readme or "cockpit/refresh.ps1" in readme
    assert "python cockpit\\generate.py --out cockpit\\index.html" in readme \
        or "python cockpit/generate.py --out cockpit/index.html" in readme
    assert "Start-Process" in readme


def test_discovery_module_never_imports_production_modules():
    src = (REPO_ROOT / "cockpit" / "discovery.py").read_text(encoding="utf-8")
    for token in ("trading_lab", "from apps", "import apps", "from oms",
                  "from risk", "from brokers", "import requests",
                  "urllib", "http.client", "socket"):
        assert token not in src, f"discovery.py must stay standalone: {token}"


# ---------------------------------------------------------------------------
# 13. Phase 3 — heartbeat (mtime + cycles + forward evidence, 48h staleness)
# ---------------------------------------------------------------------------


def test_mtime_iso_shapes_and_missing():
    import datetime as dt
    p = Path(REPO_ROOT / "cockpit" / "discovery.py")
    iso = discovery_mod.mtime_iso(p)
    assert iso is not None and iso.endswith("Z") and "T" in iso
    dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")
    assert discovery_mod.mtime_iso(p.parent / "nope.json") is None
    assert discovery_mod.mtime_iso(None) is None


def test_heartbeat_verdict_rule():
    now = 1_000_000_000.0
    assert mod.heartbeat_verdict(None, now) == "NOT_STARTED"
    assert mod.heartbeat_verdict(now - 47 * 3600, now) == "FRESH"
    assert mod.heartbeat_verdict(now - mod.HEARTBEAT_STALE_HOURS * 3600, now) \
        == "FRESH", "exactly 48h is not yet stale (超 48h 才 STALE)"
    assert mod.heartbeat_verdict(now - mod.HEARTBEAT_STALE_HOURS * 3600 - 1,
                                 now) == "STALE"


def test_heartbeat_block_renders_mtimes_and_cycle_counts(tmp_path):
    state = make_daily_state(tmp_path, completed=2, blocked=1, cycle_counter=3)
    fwd = make_forward_evidence(tmp_path)
    set_mtime(state, hours_ago=2)
    set_mtime(fwd, hours_ago=3)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    hb = re.search(r'<section class="block[^"]*" id="heartbeat".*?</section>',
                   html, re.S).group(0)
    assert "FRESH" in hb
    assert "daily_state.json" in hb and "cycle_counter" in hb
    assert "forward_evidence_20261130.json" in hb
    # counts straight from daily_state.json
    assert ">3<" in hb  # cycle_counter
    assert ">2<" in hb  # completed cycles
    assert ">1<" in hb  # blocked cycles


def test_heartbeat_block_stale_after_48h(tmp_path):
    state = make_daily_state(tmp_path)
    make_forward_evidence(tmp_path)
    set_mtime(state, hours_ago=72)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    hb = re.search(r'<section class="block[^"]*" id="heartbeat".*?</section>',
                   html, re.S).group(0)
    assert "STALE" in hb, "72h-old state must render STALE"
    assert "48" in hb, "the declared staleness threshold must be disclosed"
    iso = discovery_mod.mtime_iso(state)
    assert iso in hb, "STALE (last: <ts>) must carry the real mtime"


def test_heartbeat_block_not_started_without_sources():
    html = mod.generate_html(sources=_all_none_sources(), generated_at="FIXED")
    hb = re.search(r'<section class="block[^"]*" id="heartbeat".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in hb


# ---------------------------------------------------------------------------
# 14. Phase 3 — degradation display (OK / DEGRADED / NOT_EVALUABLE chips)
# ---------------------------------------------------------------------------


def test_degradation_renders_when_sources_exist(tmp_path):
    make_degradation_daily(tmp_path / "state" / "learning" / "degradation_daily.json",
                           status="DEGRADED")
    make_versions_with_degradation(
        tmp_path / "state" / "learning" / "versions.json", status="OK")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dg = re.search(r'<section class="block[^"]*" id="degradation".*?</section>',
                   html, re.S).group(0)
    assert "DEGRADED" in dg, "degradation_daily status must chip verbatim"
    assert "OK" in dg, "degradation_last chip from versions.json"
    assert "degradation_daily.json" in dg and "versions.json" in dg
    assert "v-prev0001" in dg, "the evaluated version must be named"


def test_degradation_missing_sources_are_honest(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dg = re.search(r'<section class="block[^"]*" id="degradation".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in dg
    assert "degradation_daily.json" in dg, "probed path disclosed"
    assert "versions.json" in dg


def test_degradation_register_without_fields_is_unknown(tmp_path):
    # register exists but predates degradation fields → UNKNOWN, no invented status
    make_versions_register(
        tmp_path / "state" / "learning" / "versions.json",
        [{"version": "v-plain01", "train_end": "2026-10-31"}])
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dg = re.search(r'<section class="block[^"]*" id="degradation".*?</section>',
                   html, re.S).group(0)
    assert "UNKNOWN" in dg
    assert "DEGRADED" not in dg and "NOT_EVALUABLE" not in dg


def test_degradation_daily_entries_table_rendered(tmp_path):
    # observed real producer shape: top-level summary + a list of per-day
    # note dicts, each carrying its own status — rendered as a verbatim table
    path = tmp_path / "state" / "learning" / "degradation_daily.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "as_of": "2024-09-17",
        "evaluated_at": "2026-12-01T12:50:03+00:00",
        "reason": "no return stream exists yet (EMPTY_SHADOW_STREAM)",
        "entries": [
            {"as_of": "2024-09-17", "status": "NOT_EVALUABLE",
             "version": None, "applied_days": 0,
             "stream_source": "shadow_learning_blend_engine_flow"},
            {"as_of": "2024-09-18", "status": "OK",
             "version": "v-abc00001", "applied_days": 20,
             "stream_source": "shadow_learning_blend_engine_flow"},
        ],
    }
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    dg = re.search(r'<section class="block[^"]*" id="degradation".*?</section>',
                   html, re.S).group(0)
    assert "NOT_EVALUABLE" in dg and ">OK<" in dg, "per-entry status chips"
    assert "shadow_learning_blend_engine_flow" in dg, "fields verbatim"
    assert "EMPTY_SHADOW_STREAM" in dg, "top-level reason verbatim"
    assert "v-abc00001" in dg


# ---------------------------------------------------------------------------
# 15. Phase 3 — challenger real competition
# ---------------------------------------------------------------------------


def test_challenger_renders_real_competition(tmp_path):
    make_challenger_state(
        tmp_path / "state" / "learning" / "challenger.json",
        status="CHALLENGER_LEADING", challenger_sharpe=0.42, incumbent_sharpe=0.17)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    ch = re.search(r'<section class="block[^"]*" id="champion".*?</section>',
                   html, re.S).group(0)
    assert "CHALLENGER_LEADING" in ch
    assert "0.42" in ch and "0.17" in ch, "both Sharpes must render"
    assert "learning_blend" in ch and "core_satellite_70_30" in ch
    assert "PROHIBITED" in ch, "the no-auto-promotion note must render verbatim"


def test_challenger_insufficient_data_renders(tmp_path):
    make_challenger_state(
        tmp_path / "state" / "learning" / "challenger.json",
        status="INSUFFICIENT_DATA", challenger_sharpe=None, incumbent_sharpe=None)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    ch = re.search(r'<section class="block[^"]*" id="champion".*?</section>',
                   html, re.S).group(0)
    assert "INSUFFICIENT_DATA" in ch


def test_challenger_missing_is_not_started(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    ch = re.search(r'<section class="block[^"]*" id="champion".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in ch
    assert "challenger.json" in ch, "the probed state path must be disclosed"


# ---------------------------------------------------------------------------
# 16. Phase 3 — R7 research registry + cycle report block
# ---------------------------------------------------------------------------


def test_r7_block_renders_registry_counts_and_cycle(tmp_path):
    hyps, exps = default_r7_records()
    make_r7_registry(tmp_path / "artifacts" / "evidence" / "r7" / "registry",
                     hypotheses=hyps, experiments=exps)
    make_r7_cycle(tmp_path, "cycle_20261215")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    r7 = re.search(r'<section class="block[^"]*" id="r7-research".*?</section>',
                   html, re.S).group(0)
    assert "HYPOTHESIZED 1" in r7, "latest-per-id ledger status counts"
    assert "PASS 1" in r7 and "FAIL 1" in r7 and "INCONCLUSIVE 0" in r7
    assert "OOS_SHARPE_BELOW_FLOOR" in r7, "failure reasons verbatim"
    assert "cycle_20261215" in r7, "selected cycle report labelled"
    assert "promotion_note" in r7.lower() or "影子账户前向观察" in r7
    assert "momentum_20d" in r7


def test_r7_block_missing_is_not_started(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    r7 = re.search(r'<section class="block[^"]*" id="r7-research".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in r7
    assert "registry" in r7


# ---------------------------------------------------------------------------
# 17. Phase 3 — historical report index (relative links, newest first)
# ---------------------------------------------------------------------------


def test_report_index_lists_relative_links_newest_first(tmp_path):
    files = make_report_files(tmp_path, [
        ("daily_2026-11-28", "report.html"),
        ("daily_2026-11-30_r1", "report.html"),
        ("r2_research_20261128", "research.html"),
    ])
    set_mtime(files[0], hours_ago=50)
    set_mtime(files[1], hours_ago=1)
    set_mtime(files[2], hours_ago=25)
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED",
                             html_dir=tmp_path / "cockpit")
    ri = re.search(r'<section class="block[^"]*" id="report-index".*?</section>',
                   html, re.S).group(0)
    assert "daily_2026-11-30_r1" in ri and "r2_research_20261128" in ri
    # newest first
    assert ri.index("daily_2026-11-30_r1") < ri.index("r2_research_20261128")
    # relative href that opens on this machine from the report's own directory
    rel = os.path.relpath(files[1], tmp_path / "cockpit")
    assert f"href='{rel}'" in html
    # real mtime displayed
    assert discovery_mod.mtime_iso(files[1]) in ri


def test_report_index_empty_is_not_started(tmp_path):
    make_daily_run(tmp_path, "daily_2026-11-30_r1", cycle_id="r1")
    html = mod.generate_html(sources=base_sources(tmp_path), generated_at="FIXED")
    ri = re.search(r'<section class="block[^"]*" id="report-index".*?</section>',
                   html, re.S).group(0)
    assert "NOT_STARTED" in ri


# ---------------------------------------------------------------------------
# 18. Phase 3 — post-run refresh wiring entrypoint
# ---------------------------------------------------------------------------


def test_post_run_refresh_entrypoint_and_readme_wiring():
    entry = REPO_ROOT / "cockpit" / "post_run_refresh.ps1"
    assert entry.exists(), "cockpit/post_run_refresh.ps1 must exist"
    text = entry.read_text(encoding="utf-8")
    assert "refresh.ps1" in text, "must reuse the phase-2 refresh entrypoint"
    assert "-NoOpen" in text, "wiring default must not pop a browser window"
    assert "daily_run.ps1" in text, "document the A-line wiring target in-script"

    readme = (REPO_ROOT / "cockpit" / "README.md").read_text(encoding="utf-8")
    assert "post_run_refresh" in readme
    assert "daily_run.ps1" in readme, "README must explain the A-line handoff"


# ---------------------------------------------------------------------------
# 19. Phase 3 — discovery of r7 + report index slots
# ---------------------------------------------------------------------------


def test_discover_r7_slots(tmp_path):
    hyps, exps = default_r7_records()
    make_r7_registry(tmp_path / "artifacts" / "evidence" / "r7" / "registry",
                     hypotheses=hyps, experiments=exps)
    newest = make_r7_cycle(tmp_path, "cycle_20261215")
    make_r7_cycle(tmp_path, "cycle_20261201")
    src = discovery_mod.discover_sources(tmp_path, repo_root=tmp_path)
    assert src["r7_hypotheses"] == \
        tmp_path / "artifacts/evidence/r7/registry/hypotheses.jsonl"
    assert src["r7_experiments"] == \
        tmp_path / "artifacts/evidence/r7/registry/experiments.jsonl"
    assert src["r7_cycle_report"] == newest / "research_report.json"


def test_discover_r7_slots_missing(tmp_path):
    src = discovery_mod.discover_sources(tmp_path, repo_root=tmp_path)
    assert src["r7_cycle_report"] is None
    assert src["r7_hypotheses"] == \
        tmp_path / "artifacts/evidence/r7/registry/hypotheses.jsonl"
    assert set(mod.SOURCE_KEYS) == set(src)


def test_discover_report_html_files(tmp_path):
    files = make_report_files(tmp_path, [
        ("daily_2026-11-28", "report.html"),
        ("daily_2026-11-30_r1", "report.html"),
        ("r2_research_20261128", "research.html"),
        ("first_forward_20261130", "other.html"),  # not an indexed name
    ])
    set_mtime(files[0], hours_ago=50)
    set_mtime(files[1], hours_ago=1)
    set_mtime(files[2], hours_ago=25)
    out = discovery_mod.discover_report_html_files(tmp_path / "runs")
    assert [p.parent.name for p in out] == [
        "daily_2026-11-30_r1", "r2_research_20261128", "daily_2026-11-28"]
    assert discovery_mod.discover_report_html_files(tmp_path / "nope") == []
