"""R4 C2/C3: continuous-learning causal replay over REAL strategy
return streams. Runs the three library strategies once on the research
window, derives each one's contemporaneous daily log-return stream, and
replays the preregistered inverse-vol weight learner causally
(monthly, strictly-trailing). Outputs the C3 evidence bundle."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from trading_lab.business.research_execution import ResearchEngine  # noqa: E402
from trading_lab.backtest.engine import DEFAULT_COST  # noqa: E402
from trading_lab.business.basis_contract import build_basis_contract  # noqa: E402
from trading_lab.business.research import (  # noqa: E402
    CurveRecorder, run_buy_hold, run_long_trend, run_vol_target,
)
from trading_lab.business.snapshot_source import load_historical_snapshot  # noqa: E402
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    replay_causal_learning,
)

W0 = dt.datetime(2020, 7, 27, 0, 0, tzinfo=dt.timezone.utc)
W1 = dt.datetime(2026, 11, 27, 23, 59, tzinfo=dt.timezone.utc)


def curve_daily_returns(stamps) -> list[tuple[dt.date, float]]:
    out: list[tuple[dt.date, float]] = []
    for (ts0, e0, *_), (ts1, e1, *_) in zip(stamps, stamps[1:]):
        if e0 > 0 and e1 > 0 and (ts1.date() - ts0.date()).days <= 31:
            out.append((ts1.date(), math.log(float(e1) / float(e0))))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--output-dir", required=True)
    args = ap.parse_args(argv)
    out = Path(args.output_dir); out.mkdir(parents=True, exist_ok=True)

    bundle = load_historical_snapshot(Path(args.snapshot_dir))
    bars = {s: [b for b in v if W0 <= b.ts_event_utc <= W1]
            for s, v in dict(bundle.bars).items()}
    spy_closes = [(b.ts_event_utc, b.close) for b in bars["SPY"]]
    contract = build_basis_contract(
        snapshot_dir=Path(args.snapshot_dir), repo=REPO_ROOT,
        window_start=W0.date(), window_end=W1.date(),
        initial_cash=Decimal("100000"))

    streams: dict[str, list[tuple[dt.date, float]]] = {}
    for name, driver in (
            ("B1_buy_hold_50_50",
             lambda eng, rec: run_buy_hold(
                 eng, symbols=("SPY", "QQQ"), record=rec)),
            ("long_trend_200",
             lambda eng, rec: run_long_trend(
                 eng, symbol="SPY", ma_n=200, record=rec)),
            ("vol_target_10",
             lambda eng, rec: run_vol_target(
                 eng, symbol="SPY", record=rec, spy_closes=spy_closes))):
        eng = ResearchEngine(bars=bars, initial_cash=Decimal("100000"),
                             seed=0, dataset_hash=contract["dataset_hash"],
                             code_hash=contract["code_sha"])
        eng.cost = DEFAULT_COST
        rec = CurveRecorder(eng)
        driver(eng, rec)
        streams[name] = curve_daily_returns(rec.stamps)
        print(f"[learning] {name}: {len(streams[name])} daily returns")

    result = replay_causal_learning(
        daily_returns=streams,
        baseline_weights={n: 1.0 / len(streams) for n in streams})
    result["basis_contract_sha256"] = contract["sessions_sha256"]
    result["learning_status"] = (
        "LEARNING_REPLAY_VERIFIED"
        if result["version_count"] >= 2 and result["parameter_diffs"]
        else "LEARNING_NOT_STARTED")
    (out / "learning_replay.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    print(f"[learning] versions={result['version_count']} "
          f"learned={result['learned_blend_total_return_pct']}% "
          f"baseline={result['baseline_total_return_pct']}%")
    print(f"[learning] verdict: {result['verdict']}")
    print(f"[learning] status: {result['learning_status']}")
    print(f"[learning] report -> {out / 'learning_replay.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
