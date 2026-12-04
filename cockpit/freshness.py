"""Cockpit freshness derivations — displayed run vs discovered runs.

Pure functions (no I/O beyond the caller's inputs; stdlib only), split
out of the run-status block (2026-12-04 repair, P0): the cockpit used to
stamp every rendered run "LATEST 数据最新" unconditionally, so a newer
incomplete run directory (or the AUTH-C nightly layout) could leave a
days-old snapshot displayed as current. The honest model separates:

- ``latest_discovered_run`` — newest run-shaped directory BY NAME,
  complete or not;
- ``latest_complete_run`` / ``displayed_run`` — the newest directory that
  actually holds its summary.json (what the page renders);
- ``latest_run_completion_status`` — COMPLETE / INCOMPLETE_MISSING_SUMMARY;
- ``missing_sessions`` — operator-calendar sessions strictly after the
  displayed run's last covered session and up to YESTESTERDAY-UTC-1:
  a session whose close/publication window has not fully passed (today,
  UTC) is "awaiting publication", never counted as missing;
- ``data_freshness_status`` — NEWER_RUN_INCOMPLETE / STALE_BY_N_SESSIONS /
  CURRENT (priority in that order).
"""

from __future__ import annotations

import datetime as dt
import re

__all__ = [
    "COMPLETE", "INCOMPLETE_MISSING_SUMMARY",
    "STATUS_NEWER_RUN_INCOMPLETE", "STATUS_STALE_BY_N_SESSIONS",
    "STATUS_CURRENT",
    "run_completion_status", "parse_calendar_holidays",
    "missing_sessions", "data_freshness_status",
]

COMPLETE = "COMPLETE"
INCOMPLETE_MISSING_SUMMARY = "INCOMPLETE_MISSING_SUMMARY"
STATUS_NEWER_RUN_INCOMPLETE = "NEWER_RUN_INCOMPLETE"
STATUS_STALE_BY_N_SESSIONS = "STALE_BY_N_SESSIONS"
STATUS_CURRENT = "CURRENT"

_RE_HOLIDAY = re.compile(r"^\s*-\s*\"(\d{4}-\d{2}-\d{2})\"")


def run_completion_status(has_summary: bool) -> str:
    return COMPLETE if has_summary else INCOMPLETE_MISSING_SUMMARY


def parse_calendar_holidays(text: str | None) -> set[dt.date] | None:
    """The operator calendar's ``holidays:`` list (stdlib regex — the
    cockpit stays stdlib-only; the file's contract is a plain sorted list
    of ``YYYY-MM-DD`` scalars). Unparsable/missing -> None (weekdays-only
    approximation, disclosed by the caller)."""
    if not text:
        return None
    out: set[dt.date] = set()
    in_holidays = False
    for line in text.splitlines():
        if re.match(r"^\S", line):
            in_holidays = line.strip().startswith("holidays:")
            continue
        m = _RE_HOLIDAY.match(line) if in_holidays else None
        if not m:
            continue
        try:
            out.add(dt.date.fromisoformat(m.group(1)))
        except ValueError:
            return None
    return out


def missing_sessions(last_session: dt.date | None, today: dt.date,
                     holidays: set[dt.date] | None) -> list[dt.date] | None:
    """NYSE-weekday sessions in ``(last_session, yesterday]`` that no
    displayed run covers. ``today`` (UTC) and everything after it is
    excluded — a same-day session's data is legitimately not published
    yet (close + vendor publication lands ~21:15 UTC). Weekends never
    count; operator-declared holidays are excluded. ``None`` when the
    displayed run carries no session basis (honest UNKNOWN)."""
    if last_session is None:
        return None
    yesterday = today - dt.timedelta(days=1)
    if yesterday <= last_session:
        return []
    holidays = holidays or set()
    out: list[dt.date] = []
    day = last_session + dt.timedelta(days=1)
    while day <= yesterday:
        if day.weekday() < 5 and day not in holidays:
            out.append(day)
        day += dt.timedelta(days=1)
    return out


def data_freshness_status(*, displayed: str | None,
                          latest_discovered: str | None,
                          missing: list[dt.date] | None) -> str:
    """Priority: a newer discovered-but-incomplete run first (something
    fresher exists and has not reported), then an uncovered-session gap,
    else CURRENT."""
    if latest_discovered and displayed and latest_discovered != displayed:
        return STATUS_NEWER_RUN_INCOMPLETE
    if missing:
        return STATUS_STALE_BY_N_SESSIONS
    return STATUS_CURRENT
