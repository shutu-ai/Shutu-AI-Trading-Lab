"""REALTIME_FIRST_CONNECTION_GATE CLI (directive §6).

Run the short-window real-connection acceptance. Without credentials and
a signed AUTH-A-RT record on disk this refuses BLOCKED_ENV — honestly.

Real run (operator, during a US equity session):
  python scripts/run_r10_realtime_acceptance.py \
      --state-root artifacts/r10_state \
      --stream-auth-record <signed record.json> --minutes 20

Offline wiring walk (DEV evidence only, never VERIFIED):
  python scripts/run_r10_realtime_acceptance.py --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from apps.r10_runtime.acceptance import run_acceptance  # noqa: E402
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402
from trading_lab.data.historical_calendar import (  # noqa: E402
    VersionedMarketCalendar,
)
from trading_lab.data.historical_calendar_supply import (  # noqa: E402
    load_supply_from_config,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default=str(
        REPO_ROOT / "artifacts" / "r10_state"))
    parser.add_argument("--stream-auth-record", default=None)
    parser.add_argument("--calendar-config", default=str(
        REPO_ROOT / "configs" / "current_calendar.yaml"),
        help="operator-maintained calendar supply (a fixture calendar "
        "never gates a real window)")
    parser.add_argument("--minutes", type=int, default=20)
    parser.add_argument("--force-offhours", action="store_true")
    parser.add_argument("--dry-run", action="store_true",
                        help="offline wiring walk — DEV_READY evidence only")
    args = parser.parse_args()

    state_root = DevStateRoot.bind(args.state_root)
    try:
        calendar = VersionedMarketCalendar.from_supply(
            load_supply_from_config(args.calendar_config))
    except Exception as exc:
        print(f"status=BLOCKED_ENV")
        print(f"  BLOCKED: calendar: {exc}")
        return 1
    report = run_acceptance(
        minutes=args.minutes,
        state_root=state_root,
        authorization_record_path=(
            Path(args.stream_auth_record)
            if args.stream_auth_record else None),
        force_offhours=args.force_offhours,
        dry_run=args.dry_run,
        calendar=calendar,
    )
    print(f"status={report.status} window={report.window_minutes}min")
    for item in report.blocked_items:
        print(f"  BLOCKED: {item}")
    for note in report.notes:
        print(f"  note: {note}")
    # BLOCKED_ENV / REFUSED_OFFHOURS are honest refusals — non-zero exit
    return 0 if report.status in ("DEV_READY", "REAL_CONNECTION_VERIFIED") \
        else 1


if __name__ == "__main__":
    raise SystemExit(main())
