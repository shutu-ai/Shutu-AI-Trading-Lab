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

Phase 3 additions:
- R7 research evidence lives in the REPO tree (artifacts/evidence/r7/...),
  resolved against the checkout that contains this cockpit module — never a
  hardcoded absolute path.
- Report index: every report.html / research.html under the runs root,
  newest filesystem mtime first (metadata, not content).
- ``mtime_iso`` renders a file's filesystem mtime as UTC ISO — the single
  helper both the generator and the no-fabrication test use, so displayed
  timestamps are byte-identical to the metadata they cite.

Productization additions:
- shadow accounts follow the newest forward-run copy
  (``forward_run_*/daily_cycle/shadow/shadow_accounts.json``), falling back
  to the legacy fixed ``runs/shadow/shadow_accounts.json`` slot.
- ``discover_shadow_state_dirs`` enumerates every shadow account's
  persistent ``state/shadow/<account>/daily_state.json`` (real equity
  history, including accounts that have not started yet).
- ``discover_ai_research_reports`` lists the newest AI research rounds.
- scheduling facts resolve to the AUTH-C package under the state root plus
  an optional ``schedule_snapshot.json`` beside this module (written by
  refresh.ps1 from a local schtasks query — the Python layer stays
  stdlib-only and never spawns processes).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from pathlib import Path

__all__ = [
    "SOURCE_KEYS",
    "SHUTU_ROOT",
    "REPO_ROOT",
    "COCKPIT_DIR",
    "DAILY_REQUESTS_COLUMNS",
    "dir_stamp",
    "run_summary_path",
    "discover_sources",
    "discover_latest_daily_run",
    "discover_newer_incomplete_runs",
    "discover_latest_run_name",
    "discover_latest_merged",
    "discover_latest_updates",
    "discover_latest_forward_evidence",
    "discover_latest_learning_replay",
    "discover_latest_competition",
    "discover_latest_first_forward",
    "discover_latest_cline_run",
    "discover_latest_r7_cycle_report",
    "discover_latest_acceptance_evidence",
    "discover_latest_cycles_jsonl",
    "discover_latest_shadow_accounts",
    "discover_shadow_state_dirs",
    "discover_ai_research_reports",
    "discover_report_html_files",
    "mtime_iso",
    "read_json",
    "read_jsonl",
    "read_text",
    "read_sqlite_rows_ro",
    "read_daily_requests_ro",
    "auth_a_day_usage",
]

# Cockpit's own directory (schedule snapshot written by refresh.ps1 lives
# here; resolved from this module's location — never a hardcoded checkout).
COCKPIT_DIR = Path(__file__).resolve().parent

# Live state root (fixed roots per R4 T1.3; discovery only resolves the
# rotating run directories underneath it).
SHUTU_ROOT = Path(r"C:\shutu")

# Repo-tree evidence root: the checkout that contains this cockpit module.
# The R7 registry is committed evidence, so it resolves relative to here.
REPO_ROOT = Path(__file__).resolve().parents[1]

_RE_DAILY = re.compile(r"^daily_(\d{4})-(\d{2})-(\d{2})(?:_r(\d+))?$")
_RE_FORWARD_RUN = re.compile(r"^forward_run_(\d{8})$")
_RE_FORWARD = re.compile(r"^forward_(\d{8})(?:_.+)?$")
_RE_AI_CYCLE = re.compile(r"^ai_cycle_(\d{8})_round(\d+)$")
_RE_RESEARCH_WINDOW = re.compile(
    r"^research_window_\d{4}-\d{2}-\d{2}_(\d{4})-(\d{2})-(\d{2})$")
_RE_STAMP_TIME = re.compile(r"^(\d{8})_(\d{6})$")
_RE_STAMP_DAY = re.compile(r"^(\d{8})(?:_.+)?$")
_RE_TRAILING_DAY = re.compile(r"^.+[-_](\d{8})$")
# AUTH-C nightly production cycle dirs (runs/production/daily_cycle_<stamp>)
_RE_PROD_CYCLE = re.compile(r"^(?:daily_cycle|production)_(\d{8})_(\d{6})$")


def _date_int(y: str, m: str, d: str) -> int:
    return int(y) * 10000 + int(m) * 100 + int(d)


def dir_stamp(name: str) -> tuple[int, ...] | None:
    """Sortable timestamp tuple parsed from a run-directory name, or None.

    Families (checked in order):
    - daily_YYYY-MM-DD[_rN]           -> (date, N)  (N=0 for the plain name)
    - forward_run_YYYYMMDD            -> (date, 99) — the wrapper runs last
                                       in the nightly flow (it waits for the
                                       data window before cycling)
    - daily_cycle_YYYYMMDD_HHMMSS     -> (date, hhmmss) — the AUTH-C
                                       production nightly cycle dir
                                       (runs/production/daily_cycle_*)
    - production_YYYYMMDD_HHMMSS      -> (date, hhmmss) — the production
                                       merged view (data/merged/production_*)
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
    m = _RE_PROD_CYCLE.match(name)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m = _RE_FORWARD.match(name)
    if m:
        return (int(m.group(1)),)
    m = _RE_AI_CYCLE.match(name)
    if m:
        # ai_cycle_YYYYMMDD_roundN -> (date, round) — round sorts after the
        # plain day family so round 2 of the same day outranks round 1.
        return (int(m.group(1)), int(m.group(2)))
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


def _run_scan_roots(runs_root: Path) -> list[Path]:
    """Run-directory scan roots: the runs tree itself plus the AUTH-C
    nightly production root (``runs/production/``), whose
    ``daily_cycle_<stamp>`` dirs are the scheduled chain's real output
    (previously invisible to discovery — the dashboard would have kept
    showing the last manual forward_run forever)."""
    root = Path(runs_root)
    return [root, root / "production"]


def _iter_run_dirs(runs_root: Path) -> list[Path]:
    out: list[Path] = []
    for base in _run_scan_roots(runs_root):
        out.extend(_iter_dirs(base))
    return out


def _latest(candidates: list[tuple[tuple[int, ...], str, Path]]) -> Path | None:
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c[0], c[1]))[2]


def _summary_present(run_dir: Path) -> bool:
    if (run_dir / "summary.json").is_file():
        return True
    return (run_dir / "daily_cycle" / "summary.json").is_file()


def run_summary_path(run_dir: Path) -> Path | None:
    """The summary.json of a discovered run directory, whichever layout the
    producer used: ``<run>/summary.json`` (plain daily flow) or
    ``<run>/daily_cycle/summary.json`` (forward-run wrapper). None when
    neither exists (caller renders NOT_STARTED)."""
    run_dir = Path(run_dir)
    for cand in (run_dir / "summary.json",
                 run_dir / "daily_cycle" / "summary.json"):
        if cand.is_file():
            return cand
    return None


def discover_latest_daily_run(runs_root: Path) -> Path | None:
    """Newest directory that actually holds a daily summary.json.

    Layouts: ``<runs>/daily_*/summary.json`` (plain daily flow),
    ``<runs>/forward_run_*/daily_cycle/summary.json`` (forward wrapper),
    and ``<runs>/production/daily_cycle_<stamp>/summary.json`` (AUTH-C
    nightly). Incomplete newest directories (no summary yet) are skipped —
    and must be disclosed via :func:`discover_newer_incomplete_runs`.
    """
    runs_root = Path(runs_root)
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_run_dirs(runs_root):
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
    """Names of daily/forward/production run directories strictly newer than
    the selected run that have not produced a summary.json yet (run in flight
    or crashed before reporting). Newest first. The renderer discloses these
    so a stale run can never pass as current."""
    if not selected_name:
        return []
    selected_stamp = dir_stamp(selected_name)
    if selected_stamp is None:
        return []
    out: list[tuple[tuple[int, ...], str]] = []
    for d in _iter_run_dirs(Path(runs_root)):
        stamp = dir_stamp(d.name)
        if stamp is None or stamp <= selected_stamp:
            continue
        if not (d.name.startswith("daily_") or d.name.startswith("forward_run_")):
            continue
        if not _summary_present(d):
            out.append((stamp, d.name))
    out.sort(reverse=True)
    return [name for _, name in out]


_RUN_FAMILY_PREFIXES = ("daily_", "forward_run_")


def discover_latest_run_name(runs_root: Path) -> str | None:
    """Newest run-shaped directory NAME across both roots, complete or not
    (``latest_discovered_run`` — something fresher may exist that has not
    reported yet; disclosed next to what is actually displayed)."""
    candidates: list[tuple[tuple[int, ...], str]] = []
    for d in _iter_run_dirs(Path(runs_root)):
        if not d.name.startswith(_RUN_FAMILY_PREFIXES):
            continue
        stamp = dir_stamp(d.name)
        if stamp is None:
            continue
        candidates.append((stamp, d.name))
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c[0], c[1]))[1]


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


def discover_latest_r7_cycle_report(repo_root: Path) -> Path | None:
    """Newest ``artifacts/evidence/r7/cycle_*/research_report.json`` in the
    repo tree (directory-name timestamp newest, name as tie-break)."""
    root = Path(repo_root) / "artifacts" / "evidence" / "r7"
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(root):
        f = d / "research_report.json"
        stamp = dir_stamp(d.name)
        if stamp is None or not f.is_file():
            continue
        candidates.append((stamp, d.name, f))
    return _latest(candidates)


def discover_ai_research_reports(repo_root: Path, cap: int = 2) -> list[Path]:
    """Newest-first ``artifacts/evidence/r7/ai_cycle_*/ai_research_report.json``
    reports (directory-name timestamp desc, name tie-break), capped (the
    newest AI rounds; the cap is always disclosed next to the display)."""
    root = Path(repo_root) / "artifacts" / "evidence" / "r7"
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_dirs(root):
        if not d.name.startswith("ai_cycle_"):
            continue
        f = d / "ai_research_report.json"
        stamp = dir_stamp(d.name)
        if stamp is None or not f.is_file():
            continue
        candidates.append((stamp, d.name, f))
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return [f for _, _, f in candidates[:cap]] if cap and cap > 0 \
        else [f for _, _, f in candidates]


def discover_latest_acceptance_evidence(runs_root: Path) -> Path | None:
    """Newest ``forward_run_*/acceptance_evidence.json`` (the nightly
    wrapper's own run record; stamped by directory name), falling back to
    the AUTH-C production root's single overwritten
    ``runs/production/acceptance_evidence.json`` when any production
    cycle exists (stamped by that newest cycle — the file itself carries
    no per-run name)."""
    root = Path(runs_root)
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_run_dirs(root):
        if not d.name.startswith("forward_run_"):
            continue
        f = d / "acceptance_evidence.json"
        stamp = dir_stamp(d.name)
        if stamp is None or not f.is_file():
            continue
        candidates.append((stamp, d.name, f))
    prod_file = Path(root) / "production" / "acceptance_evidence.json"
    if prod_file.is_file():
        prod_stamp = _newest_prod_cycle_stamp(Path(root) / "production")
        if prod_stamp is not None:
            candidates.append((prod_stamp, "production", prod_file))
    return _latest(candidates)


def discover_production_evidence_files(runs_root: Path) -> list[Path]:
    """Every per-stamp production evidence file
    (``runs/production/evidence/acceptance_evidence_<stamp>.json``), oldest
    first — one record per real scheduler-triggered run (§6 真实按时运行率
    的原始样本；compat copy ``runs/production/acceptance_evidence.json`` is
    the same newest record overwritten, so it is excluded here)."""
    ev_dir = Path(runs_root) / "production" / "evidence"
    if not ev_dir.is_dir():
        return []
    files = sorted(ev_dir.glob("acceptance_evidence_*.json"),
                   key=lambda p: _file_stamp_int(p.name) or (0,))
    return files


def _newest_prod_cycle_stamp(prod_root: Path) -> tuple[int, ...] | None:
    stamps: list[tuple[int, int]] = []
    for d in _iter_dirs(prod_root):
        m = _RE_PROD_CYCLE.match(d.name)
        if m:
            stamps.append((int(m.group(1)), int(m.group(2))))
    return max(stamps) if stamps else None


def discover_latest_cycles_jsonl(runs_root: Path) -> Path | None:
    """Newest ``forward_run_*/daily_cycle/cycles.jsonl`` or AUTH-C
    ``production/daily_cycle_*/cycles.jsonl``."""
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_run_dirs(Path(runs_root)):
        if d.name.startswith("forward_run_"):
            f = d / "daily_cycle" / "cycles.jsonl"
        elif _RE_PROD_CYCLE.match(d.name):
            f = d / "cycles.jsonl"
        else:
            continue
        stamp = dir_stamp(d.name)
        if stamp is None or not f.is_file():
            continue
        candidates.append((stamp, d.name, f))
    return _latest(candidates)


def discover_latest_shadow_accounts(runs_root: Path) -> Path | None:
    """Newest shadow-accounts snapshot.

    Preferred: ``forward_run_*/daily_cycle/shadow/shadow_accounts.json``
    or AUTH-C ``production/daily_cycle_*/shadow/shadow_accounts.json``
    (each nightly run writes its own copy — newest stamped directory
    wins, so the page follows the newest EXECUTED session). Fallback: the
    older fixed ``runs/shadow/shadow_accounts.json`` slot when no
    forward-run copy exists."""
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for d in _iter_run_dirs(Path(runs_root)):
        if d.name.startswith("forward_run_"):
            f = d / "daily_cycle" / "shadow" / "shadow_accounts.json"
        elif _RE_PROD_CYCLE.match(d.name):
            f = d / "shadow" / "shadow_accounts.json"
        else:
            continue
        stamp = dir_stamp(d.name)
        if stamp is None or not f.is_file():
            continue
        candidates.append((stamp, d.name, f))
    found = _latest(candidates)
    if found is not None:
        return found
    legacy = Path(runs_root) / "shadow" / "shadow_accounts.json"
    return legacy if legacy.is_file() else None


def discover_shadow_state_dirs(state_root: Path) -> dict[str, Path]:
    """Every shadow account's persistent state file
    ``state/shadow/<account>/daily_state.json`` (the equity history the
    account actually accumulated; missing accounts simply don't appear —
    the renderer shows the known account roster as NOT_STARTED)."""
    root = Path(state_root) / "shadow"
    out: dict[str, Path] = {}
    try:
        for d in sorted(root.iterdir()):
            f = d / "daily_state.json"
            if d.is_dir() and f.is_file():
                out[d.name] = f
    except OSError:
        return {}
    return out


def discover_report_html_files(
    runs_root: Path,
    names: tuple[str, ...] = ("report.html", "research.html"),
    cap: int = 500,
) -> list[Path]:
    """Every ``report.html`` / ``research.html`` under the runs root,
    newest filesystem mtime first (path as deterministic tie-break).
    Filesystem mtimes are metadata, not artifact content — listing them is
    still read-only (stat only, never opened)."""
    root = Path(runs_root)
    found: list[Path] = []
    try:
        seen: set[str] = set()
        for name in names:
            for p in root.rglob(name):
                if p.is_file() and str(p) not in seen:
                    seen.add(str(p))
                    found.append(p)
    except OSError:
        return []

    def _key(p: Path) -> tuple[float, str]:
        try:
            return (p.stat().st_mtime, str(p))
        except OSError:
            return (float("-inf"), str(p))

    found.sort(key=_key, reverse=True)
    return found[:cap] if cap and cap > 0 else found


def mtime_iso(path) -> str | None:
    """A file's filesystem mtime as UTC ISO (``...Z``), or None when the
    file is missing/unstattable. Single shared formatter so the generator,
    the evidence annotations and the no-fabrication test all cite the
    identical metadata string."""
    if path is None:
        return None
    try:
        mtime = Path(path).stat().st_mtime
    except OSError:
        return None
    return dt.datetime.fromtimestamp(mtime, tz=dt.timezone.utc) \
        .strftime("%Y-%m-%dT%H:%M:%SZ")


SOURCE_KEYS: tuple[str, ...] = (
    # rotating run slots (None = no candidate found)
    "daily_run_dir", "daily_summary", "acceptance_evidence", "cycles_jsonl",
    "forward_evidence",
    "merged_dir", "collection_manifest", "merge_report",
    "updates_dir", "update_manifest",
    "competition_report", "learning_replay",
    "first_forward_dir", "first_forward_evidence",
    "legacy_llm_jsonl", "legacy_fetch_report",
    # stable state slots (concrete path; existence checked at render time)
    "daily_state", "learning_versions", "learning_versions_dir",
    "daily_requests_sqlite", "shadow_accounts", "shadow_state_dirs",
    "auth_states", "provider_activation", "budget_sqlite",
    "llm_calls_sqlite", "llm_calls_jsonl",
    # phase 3: learning degradation + challenger state (fixed paths)
    "degradation_daily", "challenger_state",
    # phase 3: R7 research evidence (repo tree, relative to this module)
    "r7_registry_dir", "r7_hypotheses", "r7_experiments", "r7_cycle_report",
    "r7_ai_reports",
    # scheduling: AUTH-C package facts + a query snapshot written by
    # cockpit/refresh.ps1 (schtasks/Get-ScheduledTask output, fail-soft)
    "scheduling_package", "schedule_snapshot",
    # phase 3: report index (stat-only listing of runs-tree reports)
    "report_html_index",
    # disclosure slot: names of newer run dirs without a summary yet
    "newer_incomplete_runs",
    # freshness contract (2026-12-04 repair): newest run-shaped dir name
    # (complete or not) + the operator calendar (missing-session basis)
    "latest_discovered_run", "calendar_config",
    # §6 (2026-12-07): every per-stamp production evidence record (one
    # per real scheduler run) feeding the operational-quality block
    "production_evidence_files",
    # R10 runtime state (统一投资者总览 block): the real-time market
    # intelligence plane's heartbeat / fused view / fused assessment and
    # its detail page — resolved against the checkout that contains this
    # cockpit module (same repo-tree rule as the R7 evidence), so a tree
    # without an R10 state root resolves to honest MISSING, never a guess.
    "r10_heartbeat", "r10_view_latest", "r10_assessment", "r10_intel_html",
)


def discover_sources(shutu_root: Path = SHUTU_ROOT,
                     *, repo_root: Path | None = None,
                     cockpit_dir: Path | None = None) -> dict:
    """Resolve every cockpit source slot for the given state root.

    Rotating slots resolve to the newest artifact-bearing directory (or a
    file inside it), or None when nothing exists. Stable slots resolve to
    their fixed path under ``shutu_root`` (existence is checked by the
    renderer). ``newer_incomplete_runs`` carries the names of run
    directories newer than the selected one that have no summary yet.
    R7 evidence resolves against ``repo_root`` (default: the checkout that
    contains this module). ``report_html_index`` is the mtime-sorted
    report.html / research.html listing under the runs root.
    ``shadow_state_dirs`` maps every discovered shadow account to its
    persistent daily_state.json. ``schedule_snapshot`` lives in the
    cockpit's own directory (``cockpit_dir``; default: this module's dir).
    """
    shutu_root = Path(shutu_root)
    repo = Path(repo_root) if repo_root is not None else REPO_ROOT
    cockpit = Path(cockpit_dir) if cockpit_dir is not None else COCKPIT_DIR
    runs = shutu_root / "runs"
    state = shutu_root / "state"
    data = shutu_root / "data"

    run_dir = discover_latest_daily_run(runs)
    summary_path = run_summary_path(run_dir) if run_dir is not None else None
    merged = discover_latest_merged(data / "merged")
    updates = discover_latest_updates(data / "updates")
    ff_dir = discover_latest_first_forward(runs)
    cline = discover_latest_cline_run(runs)
    r7_registry = repo / "artifacts" / "evidence" / "r7" / "registry"
    r10_runtime = repo / "artifacts" / "r10_state" / "runtime"

    return {
        "daily_run_dir": run_dir,
        "daily_summary": summary_path,
        "acceptance_evidence": discover_latest_acceptance_evidence(runs),
        "cycles_jsonl": discover_latest_cycles_jsonl(runs),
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
        "shadow_accounts": discover_latest_shadow_accounts(runs),
        "shadow_state_dirs": discover_shadow_state_dirs(state),
        "auth_states": state / "llm" / "auth_states.json",
        "provider_activation": shutu_root / "secrets" / "provider_activation.yaml",
        "budget_sqlite": state / "llm" / "budget.sqlite3",
        "llm_calls_sqlite": state / "llm" / "llm_calls.sqlite3",
        "llm_calls_jsonl": state / "llm" / "llm_calls.jsonl",
        "degradation_daily": state / "learning" / "degradation_daily.json",
        "challenger_state": state / "learning" / "challenger.json",
        "r7_registry_dir": r7_registry,
        "r7_hypotheses": r7_registry / "hypotheses.jsonl",
        "r7_experiments": r7_registry / "experiments.jsonl",
        "r7_cycle_report": discover_latest_r7_cycle_report(repo),
        "r7_ai_reports": discover_ai_research_reports(repo),
        "scheduling_package": state / "AUTH-C_scheduling_package.md",
        "schedule_snapshot": cockpit / "schedule_snapshot.json",
        "report_html_index": discover_report_html_files(runs),
        "newer_incomplete_runs": discover_newer_incomplete_runs(
            runs, run_dir.name if run_dir else None),
        "latest_discovered_run": discover_latest_run_name(runs),
        "calendar_config": repo / "configs" / "current_calendar.yaml",
        "production_evidence_files": discover_production_evidence_files(runs),
        "r10_heartbeat": r10_runtime / "heartbeat.json",
        "r10_view_latest": r10_runtime / "view_latest.json",
        "r10_assessment": r10_runtime / "assessment_latest.json",
        "r10_intel_html": r10_runtime / "market_intel_real.html",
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
        with open(path, "r", encoding="utf-8-sig") as fh:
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
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows, "OK"
    except (OSError, ValueError) as exc:
        return [{"_error": str(exc)}], "ERROR"


def read_text(path) -> tuple[str, str]:
    """Read a text artifact verbatim: (text, status) with status in
    {OK, MISSING, ERROR}."""
    if path is None:
        return "", "MISSING"
    path = Path(path)
    if not path.exists():
        return "", "MISSING"
    try:
        return path.read_text(encoding="utf-8-sig"), "OK"
    except (OSError, ValueError) as exc:
        return str(exc), "ERROR"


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
