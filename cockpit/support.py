"""Shared cockpit block support — constants, status vocabulary, readers.

Split out of generate.py (file-size discipline): pure helpers plus the
fail-soft source readers shared by the block builders. No HTML assembly
here beyond chips/kv wrappers imported from page.py.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from discovery import read_json, read_sqlite_rows_ro, read_text
from metrics import budget_totals, parse_provider_activation
from page import chip

__all__ = [
    "NOT_STARTED", "UNKNOWN", "WAITING_DATA",
    "TRIGGER_MIN_GAP_DAYS", "HEARTBEAT_STALE_HOURS",
    "REPORT_INDEX_CAP", "AI_ROUNDS_CAP",
    "exists_path", "slot", "mtime_ts", "heartbeat_verdict",
    "evaluate_trigger_rule", "latest_train_end", "asof_date",
    "status_kind", "action_chip", "learning_state", "budget", "shadow_roster",
]

NOT_STARTED = "NOT_STARTED"
UNKNOWN = "UNKNOWN"
WAITING_DATA = "等待数据"

# Preregistered learning-trigger constant (mirrors the strategy-learning
# trigger module — pure function, no state).
TRIGGER_MIN_GAP_DAYS = 28

# Heartbeat staleness rule (declared here, labelled on the page): no
# daily-state / forward-evidence update for more than this many hours is
# STALE. Strictly greater — exactly 48h is not yet stale.
HEARTBEAT_STALE_HOURS = 48

# Display caps (total counts are always disclosed next to them).
REPORT_INDEX_CAP = 50
AI_ROUNDS_CAP = 2


def exists_path(path) -> bool:
    return path is not None and Path(path).exists()


def slot(path, pattern: str) -> str:
    """Evidence-path string for a source slot (pattern text when undiscovered)."""
    return str(path) if path is not None else pattern


def mtime_ts(path) -> float | None:
    if path is None:
        return None
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def heartbeat_verdict(latest_mtime_ts: float | None, now_ts: float,
                      *, stale_hours: float = HEARTBEAT_STALE_HOURS) -> str:
    """The declared staleness rule (pure): more than ``stale_hours`` since
    the newest update is STALE; exactly-at-threshold is not yet stale;
    no data at all is NOT_STARTED."""
    if latest_mtime_ts is None:
        return NOT_STARTED
    if (now_ts - latest_mtime_ts) > stale_hours * 3600.0:
        return "STALE"
    return "FRESH"


def evaluate_trigger_rule(today: dt.date, last_train_end: dt.date | None,
                          *, min_gap_days: int = TRIGGER_MIN_GAP_DAYS) -> dict[str, str]:
    """Mirror of the preregistered monthly-batch rule (read-only derivation)."""
    if last_train_end is None:
        return {"verdict": "DUE", "reason": "NEVER_TRAINED: no recorded training month exists"}
    gap = (today - last_train_end).days
    if gap >= min_gap_days:
        return {"verdict": "DUE",
                "reason": f"MONTHLY_BATCH_DUE:{gap}d since last training ({last_train_end.isoformat()}) >= {min_gap_days}d"}
    return {"verdict": "NOT_DUE",
            "reason": f"MONTHLY_BATCH_NOT_DUE:{gap}d since last training ({last_train_end.isoformat()}) < {min_gap_days}d"}


def latest_train_end(state: dict) -> dt.date | None:
    versions = state.get("versions") or []
    dates: list[dt.date] = []
    for v in versions:
        raw = v.get("train_end") if isinstance(v, dict) else None
        if raw:
            try:
                dates.append(dt.date.fromisoformat(str(raw)))
            except ValueError:
                continue
    return max(dates) if dates else None


def asof_date(summary: dict | None) -> dt.date | None:
    if not isinstance(summary, dict):
        return None
    try:
        return dt.date.fromisoformat(str(summary.get("asof_utc", ""))[:10])
    except ValueError:
        return None


def status_kind(status: str) -> str:
    if status in ("OK", "CHALLENGER_LEADING", "COMPLETED", "EXECUTED", "ENABLED"):
        return "ok"
    if status in ("DEGRADED", "INCUMBENT_LEADING", "PENDING", "STALE"):
        return "warn"
    if status in ("NOT_EVALUABLE", "INSUFFICIENT_DATA", "NONE"):
        return "ns"
    return "unk"


def action_chip(action: str | None) -> str:
    """Business-action chip: PENDING is a legal state — never success/failure."""
    a = str(action) if action is not None else "NONE"
    return chip(a, status_kind(a))


# ---------------------------------------------------------------------------
# Shared readers (per render, fail-soft)
# ---------------------------------------------------------------------------


def learning_state(src: dict) -> tuple[dict | None, str]:
    reg, st = read_json(src["learning_versions"])
    return (reg if isinstance(reg, dict) else None), st


def budget(src: dict) -> tuple[dict | None, list[tuple], str]:
    rows, st = read_sqlite_rows_ro(src["budget_sqlite"])
    if st != "OK":
        return None, [], st
    yaml_text, st_y = read_text(src["provider_activation"])
    auth = parse_provider_activation(yaml_text) if st_y == "OK" else None
    cap = (auth or {}).get("cost_budget_usd")
    max_calls = (auth or {}).get("max_calls")
    totals = budget_totals(rows, cap_usd=cap, max_calls=max_calls)
    totals["auth"] = auth
    return totals, rows, st


def shadow_roster(src: dict) -> tuple[dict, list[dict], str]:
    """(snapshot accounts, per-account persistent states, status)."""
    shadow, st = read_json(src["shadow_accounts"])
    accounts = (shadow or {}).get("accounts") if isinstance(shadow, dict) else None
    states = src.get("shadow_state_dirs") or {}
    return (accounts or {}), (states or {}), st


# ---------------------------------------------------------------------------
# Block: hero KPI row
# ---------------------------------------------------------------------------


