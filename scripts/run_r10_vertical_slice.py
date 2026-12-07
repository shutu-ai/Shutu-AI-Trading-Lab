"""Entry: run the R10 OFFLINE_SIMULATION vertical slice.

State confinement (P0-C) is enforced HERE, at the entry: the state root
binds through DevStateRoot — an env var pointing at a production root,
a path outside the dev tree, traversal or junction redirection refuses
the run before any write. Default root: <repo>/artifacts/r10_state
(DEV state — never C:\\shutu).

The whole chain is OFFLINE SIMULATION: synthetic SPY/QQQ minute bars, a
simulated Fed event, a deterministic stand-in LLM and an isolated
simulated budget. No real market data, no real LLM calls, no forward
effectiveness claims.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))          # repo root: the `apps` package
sys.path.insert(0, str(REPO_ROOT / "cockpit"))   # cockpit: FLAT module dir

from apps.market_gateway.sim_stream import ScriptedEventStream
from blocks_market_intel import render_market_intel_page
from trading_lab.data.dev_root import DevRootError, DevStateRoot
from trading_lab.intel.slice_pipeline import run_vertical_slice

BANNER = "=" * 72
SIM_NOTICE = (
    "OFFLINE_SIMULATION — synthetic bars + simulated events + sim-LLM + "
    "isolated sim budget. Not real market data; not real LLM calls; no "
    "forward-effectiveness claim.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", choices=("default", "full-window"), default="default",
        help="full-window: the §4 acceptance fixture whose analyzed event "
             "aftermath horizon COMPLETES in-data (final results), plus a "
             "late event that stays PENDING")
    args = parser.parse_args()
    # this script prints UTF-8 text (em-dashes, CJK labels); on locale
    # consoles (GBK etc.) a piped default encoding would mangle or die —
    # pin the streams (cp1252's lack of CJK is why reconfigure errors are
    # tolerated: gbk/cp936 covers CJK, plain cp1252 does not)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    try:
        root = DevStateRoot.bind()
    except DevRootError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(BANNER)
    print(SIM_NOTICE)
    print(BANNER)
    slice_stream = (ScriptedEventStream.full_aftermath_window()
                    if args.scenario == "full-window" else None)
    if slice_stream is not None:
        # per-scenario state root (review finding 3): the two fixtures
        # reuse event ids with DIFFERENT content — sharing the default
        # run's store would silently swallow them as DUPLICATEs of stale
        # lines (wrong availability times). Same containment rules apply.
        root = DevStateRoot.bind(root.root / "full_window")
    result = run_vertical_slice(root=root, stream=slice_stream,
                                dashboard_renderer=render_market_intel_page)
    print(f"state root        : {root.root}")
    print(f"events ingested   : {result.events_ingested} "
          f"(store-refused: {result.events_refused})")
    print(f"analyses          : {len(result.analyses)}")
    for analysis in result.analyses:
        print(f"  - {analysis.analysis_id} [{analysis.category.value}] "
              f"direction={analysis.impact_direction.value} "
              f"confidence={analysis.confidence}")
    print(f"transmission refusals: {len(result.refusals)}")
    for refusal in result.refusals:
        print(f"  - {refusal.event_id}: {refusal.refusal_kind} "
              f"reasons={list(refusal.verdict.reasons)}")
    print(f"corroborations    : {len(result.corroborations)}")
    for corroboration in result.corroborations:
        print(f"  - {corroboration.event_id}: {corroboration.agreement.value} "
              f"({corroboration.note})")
    print(f"aftermaths        : {len(result.aftermaths)}")
    for aftermath in result.aftermaths:
        print(f"  - {aftermath.event_id} [{aftermath.asset}]: "
              f"{aftermath.status.value} "
              f"move_so_far={aftermath.move_so_far_bps} "
              f"final={aftermath.final_move_bps}")
    print(f"sim budget occupied: ${result.budget_occupied_usd}")
    print(f"evidence records  : {len(result.evidence)}")
    for receipt in result.evidence:
        print(f"  - {receipt.evidence_id} [{receipt.kind}]")
    if result.dashboard_path:
        print(f"dashboard         : {result.dashboard_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
