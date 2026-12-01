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
"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
import sys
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
    "run-status", "data-quality", "competition", "shadow", "deepseek",
    "learning", "champion", "alerts", "milestones",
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


def base_sources(root: Path) -> dict[str, Path | None]:
    """A coherent fixture source map over a tmp tree (all rotating slots set
    to what discovery would find in that tree; stable slots point inside it)."""
    return discovery_mod.discover_sources(root)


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
    assert set(statuses) == set(EXPECTED_BLOCK_IDS), "all nine blocks must still render"
    assert statuses["shadow"] == "NOT_STARTED"
    assert statuses["run-status"] == "NOT_STARTED"
    for bid in ("data-quality", "competition", "learning", "champion"):
        assert statuses[bid] == "UNKNOWN", (bid, statuses[bid])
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
                   "re", "sqlite3", "pathlib", "discovery", "page", "sys"}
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
            parts.extend(path)  # disclosed run-directory names are real names
            continue
        parts.append(str(path))
        p = Path(path)
        if not p.exists() or p.is_dir():
            continue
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
    # counts derived from real sources are allowed (rank/index columns, sums)
    req = src.get("daily_requests_sqlite")
    if req is not None and Path(req).exists():
        rows, _ = mod.read_daily_requests_ro(Path(req))
        usage = mod.auth_a_day_usage(rows)
        derived |= {str(u["used"]) for u in usage}
        derived |= {str(u["reserved_rows"]) for u in usage}
        derived |= {str(u["completed_rows"]) for u in usage}
        derived |= {str(len(rows)), str(len(usage))}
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
