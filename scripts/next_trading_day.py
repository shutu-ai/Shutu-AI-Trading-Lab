"""Derive the next trading session to collect (AUTH-C production helper).

Reads the latest merged snapshot's window end (the last session with a
collected bar) and the operator's current calendar supply, then prints
the next legal trading session strictly after it as JSON. The
unattended scheduler uses this to target each night's update window —
the date is ALWAYS derived from real state (snapshot + supplied
calendar), never hardcoded.

Readiness-gate §3 extension: ``--session <YYYY-MM-DD>`` additionally
derives the BOUNDED DECISION INSTANT for that session — the earliest
asof at which the session's daily decision could legally be made:

    decision_asof = max(
        max(prev-bar ts_available_utc),   # information_available_at
        ET-midnight of the session,       # session-resolution floor
    )

Availability instants come verbatim from the snapshot's recorded
``ts_available_utc`` (PIT_ASSUMED_NEXT_OPEN) — they are NEVER re-derived
from the calendar. A catch-up firing uses this bounded asof so the
reconstructed decision sees exactly the information frame of the target
session (late-fetched info events are excluded by the workflow's
``max(available_at, received_at) <= asof`` PIT filter).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from trading_lab.data.calendar import ET  # noqa: E402


def _parse_utc_instant(raw: str) -> dt.datetime:
    """ISO-8601 with explicit offset (``Z`` accepted); naive refused."""
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"naive availability instant refused: {raw!r}")
    return parsed.astimezone(dt.timezone.utc)


def bounded_decision_asof(
    prev_availability: "list[dt.datetime] | tuple[dt.datetime, ...]",
    session: dt.date,
) -> dt.datetime:
    """Earliest legal decision instant for ``session`` (see module doc).

    ``prev_availability``: recorded ``ts_available_utc`` instants of all
    bars whose event date is strictly BEFORE ``session`` (any symbol).
    Naive instants raise — fail closed. Returns a UTC-aware datetime."""
    floor = dt.datetime.combine(session, dt.time(0, 0), tzinfo=ET) \
        .astimezone(dt.timezone.utc)
    for instant in prev_availability:
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError(
                f"naive availability instant refused: {instant!r}")
    if not prev_availability:
        return floor
    latest_prev = max(prev_availability)
    return latest_prev if latest_prev > floor else floor


def _prev_availability_instants(snapshot_dir: Path,
                                session: dt.date) -> list[dt.datetime]:
    """Recorded availability instants of bars from every symbol whose
    event date is strictly before ``session``."""
    instants: list[dt.datetime] = []
    for bars_file in sorted(snapshot_dir.glob("*/bars.jsonl")):
        for line in bars_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            event_date = dt.date.fromisoformat(
                str(row["ts_event_utc"])[:10])
            if event_date < session:
                instants.append(
                    _parse_utc_instant(str(row["ts_available_utc"])))
    return instants


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", default=None,
                    help="required by the default and --session modes "
                         "(NOT by --list-sessions or "
                         "--last-session-on-or-before)")
    ap.add_argument("--calendar-config", required=True)
    ap.add_argument("--session", default=None,
                    help="derive the BOUNDED DECISION ASOF for this "
                         "calendar trading session instead of only the "
                         "next session")
    ap.add_argument("--list-sessions", action="store_true",
                    help="emit the snapshot's session dates (bar event "
                         "dates, sorted, unique) as {\"sessions\": [...]} "
                         "— the wrapper's catch-up loop iterates this")
    ap.add_argument("--last-session-on-or-before", default=None,
                    metavar="YYYY-MM-DD",
                    help="the newest calendar trading session on or "
                         "before this date (the wrapper's collection-"
                         "range END: the newest session whose close has "
                         "passed). Calendar-only — no snapshot needed.")
    args = ap.parse_args(argv)

    from trading_lab.data.historical_calendar import VersionedMarketCalendar
    from trading_lab.data.historical_calendar_supply import (
        load_supply_from_config,
    )
    supply = load_supply_from_config(Path(args.calendar_config))
    calendar = VersionedMarketCalendar.from_supply(supply)

    if args.last_session_on_or_before is not None:
        requested = dt.date.fromisoformat(args.last_session_on_or_before)
        # Do not silently substitute the final covered trading day
        # when the requested collection horizon is already expired.
        if requested > supply.valid_until:
            print(json.dumps({"error": "SESSION_OUTSIDE_CALENDAR_SUPPLY",
                              "requested": requested.isoformat(),
                              "supply_valid_until": supply.valid_until.isoformat()}))
            return 1
        found = None
        day = requested
        for _ in range(15):   # bounded backward scan; outside-supply
            # dates are simply not sessions (same convention as the
            # forward scan in the default mode)
            try:
                if calendar.is_trading_day(day):
                    found = day
                    break
            except Exception:
                pass
            day -= dt.timedelta(days=1)
        print(json.dumps({
            "requested": requested.isoformat(),
            "session": None if found is None else found.isoformat(),
        }))
        return 0

    if not args.snapshot_dir:
        # fail closed with the modes that actually need a snapshot
        print(json.dumps({"error": "SNAPSHOT_DIR_REQUIRED",
                          "modes": ["default", "--session"]}))
        return 1
    manifest = json.loads(
        (Path(args.snapshot_dir) / "collection_manifest.json")
        .read_text(encoding="utf-8"))
    last_session = dt.date.fromisoformat(manifest["window"]["end"])

    if args.list_sessions:
        sessions = sorted({
            str(row["ts_event_utc"])[:10]
            for bars_file in sorted(Path(args.snapshot_dir).glob("*/bars.jsonl"))
            for row in (
                json.loads(line)
                for line in bars_file.read_text(encoding="utf-8")
                .splitlines() if line.strip())
        })
        print(json.dumps({"sessions": sessions}))
        return 0

    if args.session is not None:
        session = dt.date.fromisoformat(args.session)
        try:
            if not calendar.is_trading_day(session):
                print(json.dumps({
                    "error": "NOT_A_TRADING_SESSION",
                    "session": args.session,
                }))
                return 1
        except Exception as exc:
            print(json.dumps({
                "error": "SESSION_OUTSIDE_CALENDAR_SUPPLY",
                "session": args.session,
                "detail": str(exc),
            }))
            return 1
        prev = _prev_availability_instants(Path(args.snapshot_dir), session)
        asof = bounded_decision_asof(prev, session)
        floor = dt.datetime.combine(session, dt.time(0, 0), tzinfo=ET) \
            .astimezone(dt.timezone.utc)
        basis = ("prev_bar_available_at"
                 if prev and max(prev) >= floor
                 else "session_et_midnight")
        print(json.dumps({
            "last_session": last_session.isoformat(),
            "next_session": _next_session(calendar, last_session),
            "supply_valid_until": supply.valid_until.isoformat(),
            "target_session": session.isoformat(),
            "decision_asof_utc": asof.isoformat(),
            "information_available_at": asof.isoformat(),
            "availability_basis": basis,
        }))
        return 0

    day = last_session + dt.timedelta(days=1)
    for _ in range(15):   # bounded: a 15-day run of non-sessions means the
        # supply window ended — refuse rather than guess
        try:
            if calendar.is_trading_day(day):
                print(json.dumps({
                    "last_session": last_session.isoformat(),
                    "next_session": day.isoformat(),
                    "supply_valid_until": supply.valid_until.isoformat(),
                }))
                return 0
        except Exception:
            pass   # outside supply coverage: keep scanning one more hop
        day += dt.timedelta(days=1)
    print(json.dumps({"error": "NO_NEXT_SESSION_WITHIN_SCAN"}))
    return 1


def _next_session(calendar, last_session: dt.date) -> str | None:
    """The next legal trading session strictly after ``last_session``
    (bounded scan; None when the supply window ends within 15 days)."""
    day = last_session + dt.timedelta(days=1)
    for _ in range(15):
        try:
            if calendar.is_trading_day(day):
                return day.isoformat()
        except Exception:
            pass
        day += dt.timedelta(days=1)
    return None


if __name__ == "__main__":
    sys.exit(main())
