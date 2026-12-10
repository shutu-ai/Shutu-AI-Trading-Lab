"""Print the full-session coverage totals (post-verification readout).

Usage: python scripts/print_coverage_totals.py --path <coverage_full_session_*.json>
(default: <repo>/artifacts/r10_state/stream/coverage_full_session_<today>.json
is NOT guessed — pass the file explicitly; see --date for the common case)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", default="",
                        help="coverage_full_session_<date>.json path "
                             "(recommended)")
    parser.add_argument("--date", default="",
                        help="session date YYYY-MM-DD — resolved under "
                             "<repo>/artifacts/r10_state/stream/ "
                             "(used when --path is absent)")
    args = parser.parse_args()
    if args.path:
        path = Path(args.path)
    elif args.date:
        path = (REPO_ROOT / "artifacts" / "r10_state" / "stream"
                / f"coverage_full_session_{args.date}.json")
    else:
        parser.error("pass --path <file> or --date YYYY-MM-DD")
    if not path.exists():
        print(json.dumps({"error": "COVERAGE_FILE_NOT_FOUND",
                          "path": str(path)}))
        return 2
    with path.open(encoding="utf-8") as fh:
        doc = json.load(fh)
    syms = doc["symbols"]
    if not syms:
        print(json.dumps({"error": "NO_SYMBOLS_IN_DOC", "path": str(path)}))
        return 2
    print("symbol | realtime | backfill | merged | missing | missed | "
          "vendor_absent")
    tot = dict(rt=0, bf=0, mg=0, ms=0, mi=0, va=0)
    for s, v in sorted(syms.items()):
        vc = (doc.get("vendor_cross_check") or {}).get(s, {})
        mi = vc.get("missed", "-")
        va = vc.get("vendor_absent", "-")
        print(f"{s} | {v['realtime_minutes']} | {v['backfill_minutes']} | "
              f"{v['merged_minutes']} | {v['missing_minutes']} | {mi} | {va}")
        tot["rt"] += v["realtime_minutes"]
        tot["bf"] += v["backfill_minutes"]
        tot["mg"] += v["merged_minutes"]
        tot["ms"] += v["missing_minutes"]
        if isinstance(mi, int):
            tot["mi"] += mi
        if isinstance(va, int):
            tot["va"] += va
    print(f"TOTAL | {tot['rt']} | {tot['bf']} | {tot['mg']} | {tot['ms']} | "
          f"{tot['mi']} | {tot['va']}")
    exp = doc["expected_minutes_per_symbol"] * len(syms)
    print("expected total:", exp)
    # zero denominators print INCONCLUSIVE, never a fake 100% (AGENTS.md §7)
    if exp <= 0:
        print("coverage overall: INCONCLUSIVE (zero expected minutes)")
    else:
        print("merged coverage overall:", round(tot["mg"] / exp, 4))
        print("realtime coverage overall:", round(tot["rt"] / exp, 4))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
