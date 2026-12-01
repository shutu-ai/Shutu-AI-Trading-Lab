"""Cockpit artifact discovery — latest-run resolution over the Shutu state root.

Read-only contract:
- This module only LISTS and STATs directories/files; it opens nothing and
  writes nothing. It never imports production (oms/risk/broker/business)
  modules and never touches the network.

Discovery contract (R5-R7 D线 phase 2):
- Run directories rotate (daily_YYYY-MM-DD[_rN], forward_run_YYYYMMDD,
  merged/forward_YYYYMMDD[_run], updates/YYYYMMDD[_HHMMSS][_backfill[_rN]]).
  The cockpit must therefore never hardcode a run directory: every rotating
  slot is resolved by parsing the timestamp out of the directory name,
  sorting newest-first (directory name as the deterministic tie-break), and
  taking the newest candidate that actually holds its artifact.
- A directory whose artifact has not been written yet (e.g. tonight's run
  directory without summary.json) is skipped for selection and disclosed
  separately (``discover_newer_incomplete_runs``) so the page can say so
  instead of silently showing yesterday's state as current.
- Missing roots / no candidates resolve to None — the renderer then shows
  NOT_STARTED / UNKNOWN. Nothing here raises on missing data.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

__all__ = [
    "SOURCE_KEYS",
    "SHUTU_ROOT",
    "DAILY_REQUESTS_COLUMNS",
    "dir_stamp",
    "discover_sources",
    "discover_latest_daily_run",
    "discover_newer_incomplete_runs",
    "discover_latest_merged",
    "discover_latest_updates",
    "discover_latest_forward_evidence",
    "discover_latest_learning_replay",
    "discover_latest_competition",
    "discover_latest_first_forward",
    "discover_latest_cline_run",
    "read_json",
    "read_jsonl",
    "read_sqlite_rows_ro",
    "read_daily_requests_ro",
    "auth_a_day_usage",
]

# Live state root (fixed roots per R4 T1.3; discovery only resolves the
# rotating run directories underneath it).
SHUTU_ROOT = Path(r"C:\shutu")

_RE_DAILY = re.compile(r"^daily_(\d{4})-(\d{2})-(\d{2})(?:_r(\d+))?$")
_RE_FORWARD_RUN = re.compile(r"^forward_run_(\d{8})$")
_RE_FORWARD = re.compile(r"^forward_(\d{8})(?:_.+)?$")
_RE_RESEARCH_WINDOW = re.compile(
    r"^research_window_\d{4}-\d{2}-\d{2}_(\d{4})-(\d{2})-(\d{2})$")
_RE_STAMP_TIME = re.compile(r"^(\d{8})_(\d{6})$")
_RE_STAMP_DAY = re.compile(r"^(\d{8})(?:_.+)?$")
_RE_TRAILING_DAY = re.compile(r"^.+[-_](\d{8})$")


def _date_int(y: str, m: str, d: str) -> int:
    return int(y) * 10000 + int(m) * 100 + int(d)


def dir_stamp(name: str) -> tuple[int, ...] | None:
    """Sortable timestamp tuple parsed from a run-directory name, or None.

    Families (checked in order):
    - daily_YYYY-MM-DD[_rN]           -> (date, N)  (N=0 for the plain name)
    - forward_run_YYYYMMDD            -> (date, 99) — the wrapper runs last
                                       in the nightly flow (it waits for the
                                       data window before cycling)
    - forward_YYYYMMDD[_suffix]       -> (date,)
    - research_window_START_END       -> (end date,)
    - YYYYMMDD_HHMMSS                 -> (date, hhmmss)
    - YYYYMMDD[_suffix]               -> (date,)    (updates backfills etc.)
    - <prefix>[-_]YYYYMMDD            -> (date,)    (research run dirs)
    """
    m = _RE_DAILY.match(name)
    if m:
        return (_date_int(m.group(1), m.group(2), m.group(3)),
                int(m.group(4) or 0))
    m = _RE_FORWARD_RUN.match(name)
    if m:
        return (int(m.group(1)), 99)
    m = _RE_FORWARD.match(name)
    if m:
        return (int(m.group(1)),)
    m = _RE_RESEARCH_WINDOW.match(name)
    if m:
        return (_date_int(m.group(1), m.group(2), m.group(3)),)
    m = _RE_STAMP_TIME.match(name)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m = _RE_STAMP_DAY.match(name)
    if m:
        return (int(m.group(1)),)
    m = _RE_TRAILING_DAY.match(name)
    if m:
        return (int(m.group(1)),)
    return None


def _file_stamp_int(name: str) -> int | None:
    m = re.match(r"^forward_evidence_(\d{8})\.json$", name)
    if m:
        return int(m.group(1))
    return None


def _iter_dirs(root: Path) -> list[Path]:
    try:
        return [p for p in Path(root).iterdir() if p.is_dir()]
    except OSError:
        return []


def _latest(candidates: list[tuple[tuple[int, ...], str, Path]]) -> Path | None:
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c[0], c[1]))[2]


def _summary_present(run_dir: Path) -> bool:
    if (run_dir / "summary.json").is_file():
        return True
    return (run_dir / "daily_cycle" / "summary.json").is_file()


def discover_latest_daily_run(runs_root: Path) -> Path | None:
    """Newest directory that actually holds a daily summary.json.

    Layouts: ``<runs>/daily_*/summary.json`` (plain daily flow) and
    ``<runs>/forward_run_*/daily_cycle/summary.json`` (first-forward wrapper).
    Incomplete newest directories (no summary yet) are skipped — and must be
    disclosed via :func:`discover_newer_incomplete_runs`.
    """
    runs_root = Path(runs_root)
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(runs_root):
        stamp = dir_stamp(d.name)
        if stamp is None:
            continue
        if d.name.startswith("daily_") and (d / "summary.json").is_file():
            candidates.append((stamp, d.name, d))
        elif d.name.startswith("forward_run_") \
                and (d / "daily_cycle" / "summary.json").is_file():
            candidates.append((stamp, d.name, d))
    return _latest(candidates)


def discover_newer_incomplete_runs(runs_root: Path, selected_name: str | None) -> list[str]:
    """Names of daily/forward run directories strictly newer than the selected
    run that have not produced a summary.json yet (run in flight or crashed
    before reporting). Newest first. The renderer discloses these so a stale
    run can never pass as current."""
    if not selected_name:
        return []
    selected_stamp = dir_stamp(selected_name)
    if selected_stamp is None:
        return []
    out: list[tuple[tuple[int, ...], str]] = []
    for d in _iter_dirs(Path(runs_root)):
        stamp = dir_stamp(d.name)
        if stamp is None or stamp <= selected_stamp:
            continue
        if not (d.name.startswith("daily_") or d.name.startswith("forward_run_")):
            continue
        if not _summary_present(d):
            out.append((stamp, d.name))
    out.sort(reverse=True)
    return [name for _, name in out]


def discover_latest_merged(merged_root: Path) -> Path | None:
    """Newest merged/forward data directory that holds a collection_manifest."""
    merged_root = Path(merged_root)
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(merged_root):
        stamp = dir_stamp(d.name)
        if stamp is None:
            continue
        if (d / "collection_manifest.json").is_file():
            candidates.append((stamp, d.name, d))
    return _latest(candidates)


def discover_latest_updates(updates_root: Path) -> Path | None:
    """Newest incremental-update directory (manifest optional — a directory
    that is still being written must still be disclosed by name)."""
    updates_root = Path(updates_root)
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(updates_root):
        stamp = dir_stamp(d.name)
        if stamp is None:
            continue
        candidates.append((stamp, d.name, d))
    return _latest(candidates)


def discover_latest_forward_evidence(state_root: Path) -> Path | None:
    """Newest ``daily_r4/forward_evidence_YYYYMMDD.json`` file."""
    daily_r4 = Path(state_root) / "daily_r4"
    candidates: list[tuple[int, Path]] = []
    try:
        for f in daily_r4.iterdir():
            if not f.is_file():
                continue
            stamp = _file_stamp_int(f.name)
            if stamp is not None:
                candidates.append((stamp, f))
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda c: c[0])[1]


def _latest_named_run_file(runs_root: Path, token: str, filename: str) -> Path | None:
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(Path(runs_root)):
        stamp = dir_stamp(d.name)
        if stamp is None or token not in d.name:
            continue
        f = d / filename
        if f.is_file():
            candidates.append((stamp, d.name, f))
    return _latest(candidates)


def discover_latest_learning_replay(runs_root: Path) -> Path | None:
    return _latest_named_run_file(runs_root, "learning", "learning_replay.json")


def discover_latest_competition(runs_root: Path) -> Path | None:
    return _latest_named_run_file(runs_root, "competition", "competition_report.json")


def discover_latest_first_forward(runs_root: Path) -> Path | None:
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(Path(runs_root)):
        stamp = dir_stamp(d.name)
        if stamp is None or not d.name.startswith("first_forward_"):
            continue
        candidates.append((stamp, d.name, d))
    return _latest(candidates)


def discover_latest_cline_run(runs_root: Path) -> Path | None:
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(Path(runs_root)):
        stamp = dir_stamp(d.name)
        if stamp is None or not d.name.startswith("cline-first-run-"):
            continue
        candidates.append((stamp, d.name, d))
    return _latest(candidates)


SOURCE_KEYS: tuple[str, ...] = (
    # rotating run slots (None = no candidate found)
    "daily_run_dir", "daily_summary", "forward_evidence",
    "merged_dir", "collection_manifest", "merge_report",
    "updates_dir", "update_manifest",
    "competition_report", "learning_replay",
    "first_forward_dir", "first_forward_evidence",
    "legacy_llm_jsonl", "legacy_fetch_report",
    # stable state slots (concrete path; existence checked at render time)
    "daily_state", "learning_versions", "learning_versions_dir",
    "daily_requests_sqlite", "shadow_accounts",
    "auth_states", "budget_sqlite", "llm_calls_sqlite", "llm_calls_jsonl",
    # disclosure slot: names of newer run dirs without a summary yet
    "newer_incomplete_runs",
)


def discover_sources(shutu_root: Path = SHUTU_ROOT) -> dict[str, Path | list[str] | None]:
    """Resolve every cockpit source slot for the given state root.

    Rotating slots resolve to the newest artifact-bearing directory (or a
    file inside it), or None when nothing exists. Stable slots resolve to
    their fixed path under ``shutu_root`` (existence is checked by the
    renderer). ``newer_incomplete_runs`` carries the names of run
    directories newer than the selected one that have no summary yet.
    """
    shutu_root = Path(shutu_root)
    runs = shutu_root / "runs"
    state = shutu_root / "state"
    data = shutu_root / "data"

    run_dir = discover_latest_daily_run(runs)
    merged = discover_latest_merged(data / "merged")
    updates = discover_latest_updates(data / "updates")
    ff_dir = discover_latest_first_forward(runs)
    cline = discover_latest_cline_run(runs)

    return {
        "daily_run_dir": run_dir,
        "daily_summary": (run_dir / "summary.json") if run_dir else None,
        "forward_evidence": discover_latest_forward_evidence(state),
        "merged_dir": merged,
        "collection_manifest": (merged / "collection_manifest.json") if merged else None,
        "merge_report": (merged / "merge-report.json") if merged else None,
        "updates_dir": updates,
        "update_manifest": (updates / "historical_research" / "update_manifest.json") if updates else None,
        "competition_report": discover_latest_competition(runs),
        "learning_replay": discover_latest_learning_replay(runs),
        "learning_versions": state / "learning" / "versions.json",
        "learning_versions_dir": state / "learning" / "versions",
        "daily_requests_sqlite": state / "market_data" / "daily_requests.sqlite3",
        "first_forward_dir": ff_dir,
        "first_forward_evidence": (ff_dir / "acceptance_evidence.json") if ff_dir else None,
        "legacy_llm_jsonl": (cline / "llm_calls.jsonl") if cline else None,
        "legacy_fetch_report": (cline / "fetch_report.json") if cline else None,
        "daily_state": state / "daily_r4" / "daily_state.json",
        "shadow_accounts": runs / "shadow" / "shadow_accounts.json",
        "auth_states": state / "llm" / "auth_states.json",
        "budget_sqlite": state / "llm" / "budget.sqlite3",
        "llm_calls_sqlite": state / "llm" / "llm_calls.sqlite3",
        "llm_calls_jsonl": state / "llm" / "llm_calls.jsonl",
        "newer_incomplete_runs": discover_newer_incomplete_runs(
            runs, run_dir.name if run_dir else None),
    }


# ---------------------------------------------------------------------------
# Fail-soft artifact readers (all read-only)
# ---------------------------------------------------------------------------

# AUTH-A daily GET counter schema (mirror of the market-gateway ledger).
DAILY_REQUESTS_COLUMNS = (
    "id", "ts_utc", "pid", "ref", "trading_day", "state",
    "requested_count", "actual_spent",
)


def read_json(path) -> tuple[object, str]:
    """Return (data, status) with status in {OK, MISSING, ERROR}."""
    if path is None:
        return None, "MISSING"
    path = Path(path)
    if not path.exists():
        return None, "MISSING"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), "OK"
    except (OSError, ValueError) as exc:
        return {"_error": str(exc)}, "ERROR"


def read_jsonl(path) -> tuple[list[dict], str]:
    if path is None:
        return [], "MISSING"
    path = Path(path)
    if not path.exists():
        return [], "MISSING"
    try:
        rows: list[dict] = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows, "OK"
    except (OSError, ValueError) as exc:
        return [{"_error": str(exc)}], "ERROR"


def read_sqlite_rows_ro(path, table: str = "budget_rows") -> tuple[list[tuple], str]:
    """Read a ledger table through a read-only URI connection."""
    if path is None:
        return [], "MISSING"
    path = Path(path)
    if not path.exists():
        return [], "MISSING"
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            cur = con.cursor()
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})")]
            if not cols:
                return [], "ERROR"
            rows = list(cur.execute(f"SELECT * FROM {table}"))
        finally:
            con.close()
        return [tuple(r) for r in rows], "OK"
    except sqlite3.Error as exc:
        return [{"_error": str(exc)}], "ERROR"  # type: ignore[list-item]


def read_daily_requests_ro(path) -> tuple[list[dict], str]:
    """AUTH-A per-trading-day GET counter, read through a mode=ro URI."""
    if path is None:
        return [], "MISSING"
    path = Path(path)
    if not path.exists():
        return [], "MISSING"
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            cur = con.cursor()
            cols = [r[1] for r in cur.execute("PRAGMA table_info(daily_requests)")]
            if not cols:
                return [], "ERROR"
            cols_lc = tuple(c.lower() for c in cols)
            rows = list(cur.execute("SELECT * FROM daily_requests"))
        finally:
            con.close()
        out: list[dict] = []
        for r in rows:
            rec = dict(zip(cols_lc, r))
            out.append({k: rec.get(k) for k in DAILY_REQUESTS_COLUMNS})
        return out, "OK"
    except sqlite3.Error as exc:
        return [{"_error": str(exc)}], "ERROR"


def auth_a_day_usage(rows: list[dict]) -> list[dict]:
    """Aggregate the AUTH-A counter per (ref, trading_day) with the
    ledger's conservative rule: a RESERVED row (in-flight, aborted or
    crashed) counts its full requested_count; a COMPLETED row counts its
    actual_spent (mirror of the ledger's used()). Pure derivation."""
    grouped: dict[tuple[str, str], dict] = {}
    for r in rows:
        ref = str(r.get("ref"))
        day = str(r.get("trading_day"))
        state = str(r.get("state"))
        req = r.get("requested_count")
        act = r.get("actual_spent")
        key = (ref, day)
        g = grouped.setdefault(key, {"ref": ref, "trading_day": day,
                                     "reserved_rows": 0, "completed_rows": 0,
                                     "used": 0})
        if state == "COMPLETED":
            g["completed_rows"] += 1
            g["used"] += int(act) if act is not None else int(req or 0)
        else:
            g["reserved_rows"] += 1
            g["used"] += int(req or 0)
    return sorted(grouped.values(), key=lambda g: (g["trading_day"], g["ref"]))
