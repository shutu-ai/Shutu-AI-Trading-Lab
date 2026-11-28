#!/usr/bin/env python3
"""Merge collected historical_research namespaces into one verified view
(REAL-OPERATION-FIRST-RUN-20261128-R1 B线). The ONLY command driving the
merge entry (``trading_lab.business.merge_session``). Fully offline:
it joins ALREADY-COLLECTED snapshots (hash-checked via the existing
loader) — no network, no credentials, no authorization gate; the merge
never upgrades evidence and the downstream loader recomputes admission
truth over the merged facts.

Usage::

    python scripts/merge_market_data.py \
        --base  <PRIVATE_RUN_ROOT>/historical_research \
        --update <PRIVATE_RUN_ROOT>/updates/2026-01-01_2026-11-27 \
        --output-dir <PRIVATE_RUN_ROOT>/merged/<stamp> \
        [--calendar-config configs/current_calendar.yaml]

Pass ``--update`` once per incremental namespace, oldest first. The
output directory must be CLEAN (missing or empty) — merging into an
existing snapshot refuses; per-run fresh directories are the audit
trail. ``merge-report.json`` lands inside the merged namespace and
travels with it (session dedup counts, conflicts (always empty on
success), per-symbol gap disclosure against the calendar supply, and
full input provenance with manifest digests).

Exit codes: 0 merged; 1 unexpected failure; 2 usage/target refusal;
3 input invalid (missing/tampered/unloadable snapshot); 4 inputs
disagree (symbols/transport/license/pit/admission); 5 session-row
merge conflict (nothing written).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from trading_lab.business.merge_session import (  # noqa: E402
    MergeRefused,
    run_merge,
)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE_REFUSED = 2
EXIT_INPUT_INVALID = 3
EXIT_INPUTS_DISAGREE = 4
EXIT_MERGE_CONFLICT = 5

_REASON_EXIT = {
    "MERGE_TARGET_NOT_CLEAN": EXIT_USAGE_REFUSED,
    "INPUT_INVALID": EXIT_INPUT_INVALID,
    "CROSS_TRANSPORT_MERGE_REFUSED": EXIT_INPUTS_DISAGREE,
    "SYMBOL_SET_MISMATCH": EXIT_INPUTS_DISAGREE,
    "LICENSE_EVIDENCE_CLASS_MISMATCH": EXIT_INPUTS_DISAGREE,
    "PIT_LEVEL_MISMATCH": EXIT_INPUTS_DISAGREE,
    "ADMISSION_STATUS_MISMATCH": EXIT_INPUTS_DISAGREE,
    "MERGE_CONFLICT": EXIT_MERGE_CONFLICT,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="merge_market_data",
        description=(
            "Merge a historical base namespace with incremental update "
            "namespaces into one verified historical_research view "
            "(offline; per-symbol session dedup; conflicts refuse; gaps "
            "disclosed). The output never upgrades evidence — admission "
            "truth is recomputed by the standard loader."))
    parser.add_argument(
        "--base", required=True, metavar="DIR",
        help="historical base namespace (collection_manifest.json root)")
    parser.add_argument(
        "--update", action="append", default=[], metavar="DIR",
        help="incremental update namespace (repeatable, oldest first)")
    parser.add_argument(
        "--output-dir", required=True, metavar="DIR",
        help="CLEAN output root (missing or empty; per-run fresh dir)")
    parser.add_argument(
        "--calendar-config", default=None, metavar="PATH",
        help="operator current-calendar YAML for gap disclosure "
             "(default: none — gaps not assessed)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    updates = [Path(p) for p in args.update]
    try:
        outcome = run_merge(
            base=Path(args.base), updates=updates,
            output_dir=Path(args.output_dir),
            calendar_config=(Path(args.calendar_config)
                             if args.calendar_config else None))
    except MergeRefused as exc:
        print(f"REFUSED: {exc.reason}: {exc.detail}", file=sys.stderr)
        return _REASON_EXIT.get(exc.reason, EXIT_FAILURE)
    report = outcome.report
    print(f"[merge] merged -> {outcome.output_dir}")
    print(f"  window    : {report['window']['start']} .. "
          f"{report['window']['end']}")
    for symbol, stats in report["per_symbol"].items():
        print(f"  {symbol:4s}    : rows={stats['rows']} "
              f"dedup={stats['dedup_sessions']} "
              f"span={stats['session_span'][0]}..{stats['session_span'][1]} "
              f"missing={stats['missing_sessions_within_calendar_coverage']}")
    missing_total = sum(
        len(stats["missing_sessions_within_calendar_coverage"])
        for stats in report["per_symbol"].values())
    print(f"  report    : {outcome.report_path} "
          f"(disclosed missing sessions: {missing_total})")
    print("  honesty   : merge never upgrades evidence — admission truth "
          "is recomputed by the standard loader over the merged facts")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
