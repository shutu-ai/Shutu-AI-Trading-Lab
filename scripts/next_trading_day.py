"""Derive the next trading session to collect (AUTH-C production helper).

Reads the latest merged snapshot's window end (the last session with a
collected bar) and the operator's current calendar supply, then prints
the next legal trading session strictly after it as JSON. The
unattended scheduler uses this to target each night's update window —
the date is ALWAYS derived from real state (snapshot + supplied
calendar), never hardcoded."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--calendar-config", required=True)
    args = ap.parse_args(argv)

    manifest = json.loads(
        (Path(args.snapshot_dir) / "collection_manifest.json")
        .read_text(encoding="utf-8"))
    last_session = dt.date.fromisoformat(manifest["window"]["end"])

    from trading_lab.data.historical_calendar import VersionedMarketCalendar
    from trading_lab.data.historical_calendar_supply import (
        load_supply_from_config,
    )
    supply = load_supply_from_config(Path(args.calendar_config))
    calendar = VersionedMarketCalendar.from_supply(supply)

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


if __name__ == "__main__":
    sys.exit(main())
