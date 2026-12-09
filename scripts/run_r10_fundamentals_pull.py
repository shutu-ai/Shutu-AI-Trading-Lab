"""One-shot ten-company fundamentals pull (2026-12-09 ruling §3).

Usage (worktree venv):
    .venv/Scripts/python.exe scripts/run_r10_fundamentals_pull.py \
        --state-root artifacts/r10_state

One gated companyfacts GET per pool company (SEC fair-access UA, ~1 s
spacing), multi-period extraction + fiscal YoY, written under
``<state-root>/fundamentals/``. The pool is the research observation
pool ONLY — it never widens the trading pool.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.info_gateway.fundamentals_pull import run_pull  # noqa: E402
from apps.info_gateway.real_http import HttpGate  # noqa: E402
from apps.info_gateway.source_authorization import (  # noqa: E402
    parse_source_authorization,
)
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default="artifacts/r10_state")
    parser.add_argument("--spacing-s", type=float, default=1.0)
    args = parser.parse_args()

    state_root = DevStateRoot.bind(args.state_root)
    root = state_root.path if hasattr(state_root, "path") \
        else Path(args.state_root)
    auth_path = root / "auth" / "sources" / "edgar_xbrl.json"
    if not auth_path.exists():
        print(f"BLOCKED_ENV: no edgar_xbrl authorization record at "
              f"{auth_path}", file=sys.stderr)
        return 2
    authorization = parse_source_authorization(
        json.loads(auth_path.read_text(encoding="utf-8")))
    pool_path = root / "sources" / "cik_map.json"
    if not pool_path.exists():
        print(f"BLOCKED_ENV: no CIK pool at {pool_path}", file=sys.stderr)
        return 2
    pool = json.loads(pool_path.read_text(encoding="utf-8")).get("pool") or {}
    if not pool:
        print("BLOCKED_ENV: empty CIK pool", file=sys.stderr)
        return 2

    gate = HttpGate({"data.sec.gov": ("/api/xbrl/",)})
    result = run_pull(
        pool=pool, authorization=authorization, gate=gate,
        out_dir=root / "fundamentals",
        clock=lambda: __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc),
        sleep=time.sleep, spacing_s=args.spacing_s)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
