"""R6 B线: daily-flow entry for the continuous-learning trigger.

Reads the version register (default ``C:\\shutu\\state\\learning\\versions.json``;
a missing register means never trained), evaluates the preregistered
monthly trigger (DUE at >= 28 days since the last recorded training
cutoff), and on DUE re-runs the ``run_c_learning_replay.py`` method over
the research-window snapshot (``--snapshot-dir``) to roll-train the three
library strategies and append new versions (register + one standalone
JSON per version; each record carries its ``source`` —
``historical_replay`` vs ``forward_daily``). After a DUE run that
appended versions, the previous version's closed application period is
evaluated by the degradation watchdog and recorded in the register
(``NOT_EVALUABLE`` is recorded honestly when it cannot be judged).
NOT_DUE exits 0 with the real reason and writes
nothing — learning is never fabricated.

Exit codes (aligned with scripts/daily_run.ps1 conventions):
  0 = cycle completed (DUE with new versions / DUE idempotent no-op /
      NOT_DUE — read the printed verdict)
  2 = usage refusal (bad arguments)
  5 = infrastructure failure (snapshot unusable, corrupt version
      register, backtest failure)

This runner never claims learning happened when it did not, and it does
not touch daily_run.ps1 / shadow accounts / budget (A-line ownership);
wiring it into the scheduled daily flow is the operator's step.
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
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from trading_lab.backtest.engine import BacktestError  # noqa: E402
from trading_lab.business.snapshot_source import (  # noqa: E402
    SnapshotSourceError,
)
from trading_lab.strategy_learning.daily_loop import (  # noqa: E402
    DEFAULT_MIN_GAP_DAYS,
    DEFAULT_STATE_DIR,
    VersionsStateError,
    run_daily_learning,
)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_INFRA = 5


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="R6 B-line daily learning trigger + rolling retrain")
    ap.add_argument("--snapshot-dir", required=True,
                    help="research-window snapshot (the namespace root "
                         "holding collection_manifest.json)")
    ap.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR),
                    help="learning state root (default "
                         r"C:\shutu\state\learning)")
    ap.add_argument("--versions-file", default=None,
                    help="version register path (default "
                         "<state-dir>/versions.json)")
    ap.add_argument("--versions-dir", default=None,
                    help="per-version JSON directory (default "
                         "<state-dir>/versions)")
    ap.add_argument("--today", default=None,
                    help="ISO date override for the trigger clock "
                         "(tests/replay); default the real current date")
    ap.add_argument("--min-gap-days", type=int, default=DEFAULT_MIN_GAP_DAYS)
    ap.add_argument("--repo-root", default=None,
                    help="repo root for the equal-basis contract (default "
                         "this checkout)")
    args = ap.parse_args(argv)

    if args.today:
        try:
            today = dt.date.fromisoformat(args.today)
        except ValueError:
            print(f"[learning-daily] USAGE: --today must be an ISO date, "
                  f"got {args.today!r}", file=sys.stderr)
            return EXIT_USAGE
    else:
        today = dt.date.today()   # the real clock, at the real entry

    versions_path = (Path(args.versions_file) if args.versions_file
                     else Path(args.state_dir) / "versions.json")
    versions_dir = (Path(args.versions_dir) if args.versions_dir
                    else Path(args.state_dir) / "versions")
    try:
        result = run_daily_learning(
            snapshot_dir=Path(args.snapshot_dir),
            versions_path=versions_path,
            versions_dir=versions_dir,
            today=today,
            min_gap_days=args.min_gap_days,
            repo_root=Path(args.repo_root) if args.repo_root else None,
        )
    except (VersionsStateError, SnapshotSourceError, BacktestError) as exc:
        print(f"[learning-daily] INFRA_FAILURE: {exc}", file=sys.stderr)
        return EXIT_INFRA

    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    print(f"[learning-daily] verdict={result['verdict']} "
          f"wrote={result['wrote_versions']} "
          f"versions_recorded={result['versions_recorded']}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
