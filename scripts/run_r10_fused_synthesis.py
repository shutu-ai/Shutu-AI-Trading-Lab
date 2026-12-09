"""One-shot fused market synthesis on the REAL DeepSeek path
(2026-12-09 ruling §6 — the headline §8 report's analysis core).

    .venv/Scripts/python.exe scripts/run_r10_fused_synthesis.py \
        --state-root artifacts/r10_state

Loads the real event store + persisted bars, batches the latest ≤8
LLM-licensed events (field-level scope manifest governs), runs the
unified synthesis on the ONE shared global budget ledger, and writes
``runtime/assessment_latest.json``. Every call is booked; a refusal is
recorded and nothing is fabricated.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.r10_runtime.fused_synthesis import (  # noqa: E402
    load_bar_store, run_fused_synthesis)
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default="artifacts/r10_state")
    parser.add_argument("--activation",
                        default="configs/provider_activation_r10.yaml")
    parser.add_argument("--max-events", type=int, default=8)
    args = parser.parse_args()

    state_root = DevStateRoot.bind(args.state_root)
    root = state_root.path if hasattr(state_root, "path") \
        else Path(args.state_root)

    bar_store, legacy_skipped = load_bar_store(root)
    now = dt.datetime.now(dt.timezone.utc)
    print(f"bars replayed: {len(bar_store.load_all())} admissible, "
          f"{legacy_skipped} legacy rows skipped (audit-only)",
          file=sys.stderr)
    assessment = run_fused_synthesis(
        state_root=root, now=now, activation_path=args.activation,
        max_events=args.max_events)
    print(json.dumps({
        "assessment_id": assessment.assessment_id,
        "locked_at": str(assessment.locked_at),
        "sources_cited": list(assessment.sources_cited),
        "market_read": assessment.market_read,
        "asset_impacts": [
            {"asset": i.asset, "direction": i.direction,
             "confidence": i.confidence}
            for i in assessment.asset_impacts],
        "unknowns": list(assessment.unknowns),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
