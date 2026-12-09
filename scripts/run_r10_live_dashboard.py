"""Render the §8 real-state dashboard from the R10 state root.

    .venv/Scripts/python.exe scripts/run_r10_live_dashboard.py \
        --state-root artifacts/r10_state --interval-s 30

Writes ``<state-root>/runtime/market_intel_real.html``. Default renders
once; ``--interval-s N`` keeps re-rendering (the file the user opens
refreshes as the state advances). No network, no daemon framework.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.r10_runtime.dashboard import build_dashboard, collect_dashboard_data  # noqa: E402
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402


def render_once(state_root: DevStateRoot) -> Path:
    data = collect_dashboard_data(state_root)
    html = build_dashboard(data)
    out = state_root.resolve("runtime/market_intel_real.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".html.tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(out)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default="artifacts/r10_state")
    parser.add_argument("--interval-s", type=float, default=0.0,
                        help="0 = render once; N = re-render every N s")
    args = parser.parse_args()
    state_root = DevStateRoot.bind(args.state_root)
    while True:
        out = render_once(state_root)
        print(f"rendered {out}", file=sys.stderr)
        if args.interval_s <= 0:
            return 0
        time.sleep(args.interval_s)


if __name__ == "__main__":
    raise SystemExit(main())
