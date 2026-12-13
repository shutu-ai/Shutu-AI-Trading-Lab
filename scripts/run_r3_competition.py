#!/usr/bin/env python3
"""R3 fair strategy competition runner (prereg: configs/r3_prereg.yaml).

Equal-basis rule: the candidate metric comes from the REPLAY on the SAME
research-window namespace (never from R1). WF scores segments
independently (period-start base, segment fees/turnover/DD). Regime
attribution uses contiguous daily returns. One run per candidate; no
post-hoc tuning. NO total-return / verified-alpha claims (raw prices,
PIT ASSUMED)."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from trading_lab.business.research_execution import ResearchEngine  # noqa: E402
from trading_lab.backtest.engine import DEFAULT_COST  # noqa: E402
from trading_lab.business.research import (  # noqa: E402
    CurveRecorder, curve_metrics, regime_buckets, run_buy_hold,
    run_core_satellite, run_long_trend, run_vol_target,
    run_weighted_buy_hold, stressed_cost,
)
from trading_lab.business.snapshot_source import load_historical_snapshot  # noqa: E402

W0 = dt.datetime(2020, 7, 27, 0, 0, tzinfo=dt.timezone.utc)
W1 = dt.datetime(2026, 11, 27, 23, 59, tzinfo=dt.timezone.utc)
INITIAL = Decimal("100000")


def bars_between(bars, start, end):
    return {s: [b for b in v if start <= b.ts_event_utc <= end]
            for s, v in bars.items()}


def _mk(bars, cost, ds_hash="r4-basis", code_sha="r4-basis",
        initial: Decimal | None = None):
    eng = ResearchEngine(bars=bars, initial_cash=initial or INITIAL,
                         seed=0, dataset_hash=ds_hash, code_hash=code_sha)
    eng.cost = cost
    return eng


def _metrics(rec, eng, sessions=None):
    return curve_metrics(rec.stamps, initial_cash=INITIAL, eng=eng,
                         sessions=sessions)


def run_all(bars, spy_closes, cost, ds_hash, code_sha):
    out: dict[str, object] = {}
    # B0 cash: trivial constant curve
    out["B0_cash"] = {"total_return_pct": "0.00", "cagr_pct": "0.00",
                      "max_drawdown_pct": "0.00", "sharpe": None,
                      "turnover_pct": "0.00", "fees_usd": "0.00",
                      "utilization_pct": "0.00"}
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=("SPY", "QQQ"), record=rec)
    m = _metrics(rec, eng, len(rec.stamps)); m["legs_open"] = str(
        sum(1 for q in eng.account.positions.values() if q > 0))
    out["B1_buy_hold_50_50"] = m
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_core_satellite(eng, core_weights={"SPY": Decimal("0.5"),
                                          "QQQ": Decimal("0.5")},
                       core_fraction=Decimal("0.6"),
                       satellite_symbol="SPY", record=rec,
                       spy_closes=spy_closes)
    out["core_satellite_60_40"] = _metrics(rec, eng, len(rec.stamps))
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_core_satellite(eng, core_weights={"SPY": Decimal("0.5"),
                                          "QQQ": Decimal("0.5")},
                       core_fraction=Decimal("0.7"),
                       satellite_symbol="SPY", record=rec,
                       spy_closes=spy_closes)
    out["core_satellite_70_30"] = _metrics(rec, eng, len(rec.stamps))
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_long_trend(eng, symbol="SPY", ma_n=200, record=rec)
    out["long_trend_200"] = _metrics(rec, eng, len(rec.stamps))
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_vol_target(eng, symbol="SPY", record=rec, spy_closes=spy_closes)
    out["vol_target_10"] = _metrics(rec, eng, len(rec.stamps))
    eng = _mk(bars, cost, ds_hash, code_sha); rec = CurveRecorder(eng)
    from trading_lab.business.research import run_ma_cross_full
    run_ma_cross_full(eng, symbol="SPY", short_n=2, long_n=6, record=rec)
    out["B2_ma_cross_2_6"] = _metrics(rec, eng, len(rec.stamps))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True,
                    help="research-window namespace (equal basis)")
    ap.add_argument("--candidate-summary", required=True,
                    help="summary.json of the replay run on the SAME window")
    ap.add_argument("--output-dir", required=True)
    args = ap.parse_args(argv)
    out = Path(args.output_dir); out.mkdir(parents=True, exist_ok=True)

    bundle = load_historical_snapshot(Path(args.snapshot_dir))
    bars = bars_between(dict(bundle.bars), W0, W1)
    spy_closes = [(b.ts_event_utc, b.close) for b in bars["SPY"]]
    sessions = len({b.ts_event_utc for v in bars.values() for b in v})
    print(f"[r3] equal-basis window: {sessions} sessions")

    # R4 T1.4: the Experiment Basis Contract, computed from real artifacts
    from trading_lab.business.basis_contract import (
        BasisMismatch, assert_equal_basis, build_basis_contract,
    )
    contract = build_basis_contract(
        snapshot_dir=Path(args.snapshot_dir), repo=REPO_ROOT,
        window_start=W0.date(), window_end=W1.date(),
        initial_cash=INITIAL)
    ds_hash, code_sha = contract["dataset_hash"], contract["code_sha"]

    report: dict[str, object] = {
        "study_id": "r4-fair-competition-20261129",
        "universe": {"sessions": sessions,
                     "start": W0.date().isoformat(),
                     "end": W1.date().isoformat()},
        "basis_contract": contract,
        "equal_basis_note": (
            "candidate re-run on the same research-window namespace, same "
            "initial cash, same cost model, same next-open execution; R1 "
            "numbers are NOT comparable and are not quoted"),
        "limitations": [
            "raw prices, no corporate actions: no total-return/alpha claims",
            "PIT ASSUMED (next-open availability)",
            "EXPLORATORY basis (license ATTESTED); Holdout SEALED — all "
            "windows here are development evidence, never renamed holdout",
            "regime tertiles are descriptive full-sample buckets",
        ],
    }

    # full-window runs at x1/x2/x3
    for factor, key in ((1, "x1"), (2, "x2"), (3, "x3")):
        cost = DEFAULT_COST if factor == 1 else stressed_cost(DEFAULT_COST, factor)
        report[f"full_window_{key}"] = run_all(bars, spy_closes, cost,
                                               ds_hash, code_sha)

    # regime attribution (contiguous daily returns, R3 fix) for B1 x1
    eng = _mk(bars, DEFAULT_COST, ds_hash, code_sha); rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=("SPY", "QQQ"), record=rec)
    report["B1_regimes_contiguous"] = regime_buckets(rec.stamps, spy_closes)

    # walk-forward (B2 family, 12-trial budget, segment scoring)
    folds_cfg = [
        ("F1", dt.datetime(2022, 7, 25, tzinfo=dt.timezone.utc),
         dt.datetime(2023, 7, 25, tzinfo=dt.timezone.utc)),
        ("F2", dt.datetime(2023, 7, 25, tzinfo=dt.timezone.utc),
         dt.datetime(2024, 7, 24, tzinfo=dt.timezone.utc)),
        ("F3", dt.datetime(2024, 7, 24, tzinfo=dt.timezone.utc),
         dt.datetime(2025, 7, 24, tzinfo=dt.timezone.utc)),
    ]
    from trading_lab.backtest.arms import MA_GRID
    from trading_lab.business.research import run_ma_cross_full
    folds_out, trials = [], 0
    for fid, train_end, test_end in folds_cfg:
        train = bars_between(dict(bundle.bars), W0, train_end)
        best, best_sh, best_m = None, None, None
        for short, long_n in MA_GRID:
            trials += 1
            eng = _mk(train, DEFAULT_COST, ds_hash, code_sha)
            rec = CurveRecorder(eng)
            run_ma_cross_full(eng, symbol="SPY", short_n=short,
                              long_n=long_n, record=rec)
            m = _metrics(rec, eng, len(rec.stamps))
            sh = float(m["sharpe"]) if m["sharpe"] is not None else float("-inf")
            if best_sh is None or sh > best_sh:
                best, best_sh, best_m = (short, long_n), sh, m
        test = bars_between(dict(bundle.bars), W0, test_end)
        eng = _mk(test, DEFAULT_COST, ds_hash, code_sha); rec = CurveRecorder(eng)
        run_ma_cross_full(eng, symbol="SPY", short_n=best[0], long_n=best[1],
                          record=rec)
        seg = [s for s in rec.stamps if s[0] >= train_end]
        m = curve_metrics(seg, initial_cash=INITIAL, eng=eng,
                          sessions=len(seg))
        folds_out.append({"fold": fid, "params": f"MA({best[0]},{best[1]})",
                          "train_sharpe": best_m["sharpe"],
                          "test": {k: m[k] for k in
                                   ("period_start_equity", "total_return_pct",
                                    "max_drawdown_pct", "sharpe",
                                    "turnover_pct", "fees_usd")}})
    report["walk_forward"] = {"folds": folds_out, "trials": trials}

    # candidate (equal-basis replay summary) — R4 T1.4: the replay must
    # carry the SAME dataset hash as the contract or no verdict is made;
    # R4 T1.5: candidate metrics are RECOMPUTED through the unified
    # curve_metrics entry from its continuous cycle curve and reconciled
    # against the replay's own accounting.
    s = json.loads(Path(args.candidate_summary).read_text(encoding="utf-8"))
    cand_ds = str(s.get("identity", {}).get("dataset_hash", ""))
    if cand_ds != contract["dataset_hash"]:
        raise BasisMismatch(
            f"candidate replay dataset_hash {cand_ds!r} != contract "
            f"{contract['dataset_hash']!r} — NOT equal basis; no verdict")
    cr = s["backtest"]["candidate_replay"]
    cont = s["mock_execution"]["continuous"]
    cycles_path = Path(args.candidate_summary).parent / "continuous_cycles.jsonl"
    unified: dict[str, object] = {}
    recon_delta = None
    if cycles_path.is_file():
        curve = []
        for line in cycles_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            cyc = json.loads(line)
            curve.append((dt.datetime.fromisoformat(cyc["asof_utc"]),
                          Decimal(str(cyc["equity"])), Decimal(str(cyc["cash"])),
                          Decimal("0"), Decimal("0")))
        unified = curve_metrics(curve, initial_cash=INITIAL, eng=None,
                                sessions=len(curve))
        try:
            recon_delta = str((Decimal(unified["total_return_pct"])
                               - Decimal(cr["net_return_pct"]))
                              .quantize(Decimal("0.01")))
        except Exception:
            recon_delta = None
    report["candidate_adaptive_equal_basis"] = {
        "basis": f"replay on the SAME {sessions}-session research window",
        "net_return_pct": cr["net_return_pct"],
        "max_drawdown_pct": cr["max_drawdown_pct"],
        "fees_usd": cr["fees"], "fills": cr["fills"],
        "initial_cash": cr["initial_cash"],
        "final_equity": cr["final_equity"],
        "conservation_ok": cr["conservation_ok"],
        "unified_metrics_recompute": unified,
        "recon_return_delta_pp": recon_delta,
        "continuous_account": {"cycles": cont["cycles"],
                               "fills": cont["ledger"]["fills"],
                               "conservation_ok": cont["ledger"]["ok"]},
    }
    assert_equal_basis({
        "contract": contract,
        "candidate": {**contract, "dataset_hash": cand_ds},
    })

    # ranking + ablation (OOS-basis Sharpe proxy = full-window Sharpe at
    # x1 for fixed rules; candidate has no WF Sharpe — ranked by return
    # with the caveat stated)
    rows = []
    for cid, m in report["full_window_x1"].items():
        rows.append({"id": cid, "ret": m["total_return_pct"],
                     "mdd": m["max_drawdown_pct"],
                     "sharpe": m["sharpe"], "util": m["utilization_pct"],
                     "turn": m["turnover_pct"]})
    cand_ret = report["candidate_adaptive_equal_basis"]["net_return_pct"]
    rows.append({"id": "candidate_adaptive", "ret": cand_ret,
                 "mdd": report["candidate_adaptive_equal_basis"]["max_drawdown_pct"],
                 "sharpe": None, "util": None, "turn": None})
    rows.sort(key=lambda r: float(r["sharpe"]) if r["sharpe"] is not None
              else float("-inf"), reverse=True)
    report["ranking"] = rows
    best_fixed = max((r for r in rows if r["id"] != "candidate_adaptive"),
                     key=lambda r: float(r["ret"]))
    report["ablation"] = {
        "question": "does regime-id + routing add increment over the best "
                    "fixed component?",
        "candidate_ret": cand_ret,
        "best_fixed": best_fixed["id"], "best_fixed_ret": best_fixed["ret"],
        "routing_increment_pp": str(Decimal(cand_ret) - Decimal(best_fixed["ret"])),
        "verdict": ("POSITIVE increment" if float(cand_ret) > float(best_fixed["ret"])
                    else "NO increment — routing underperforms the best fixed rule"),
    }

    # R4 A4: small-capital example scenarios (clearly labeled EXAMPLES,
    # not the user's actual money): whole-share constraints, fee drag and
    # utilization at $10,000 and $1,000 vs the $100,000 research basis.
    small: dict[str, object] = {}
    for capital in (Decimal("10000"), Decimal("1000")):
        eng = _mk(bars, DEFAULT_COST, ds_hash, code_sha, initial=capital)
        rec = CurveRecorder(eng)
        run_buy_hold(eng, symbols=("SPY", "QQQ"), record=rec)
        m1 = curve_metrics(rec.stamps, initial_cash=capital, eng=eng,
                           sessions=len(rec.stamps))
        eng = _mk(bars, DEFAULT_COST, ds_hash, code_sha, initial=capital)
        rec = CurveRecorder(eng)
        run_core_satellite(eng, core_weights={"SPY": Decimal("0.5"),
                                              "QQQ": Decimal("0.5")},
                           core_fraction=Decimal("0.6"),
                           satellite_symbol="SPY", record=rec,
                           spy_closes=spy_closes)
        m2 = curve_metrics(rec.stamps, initial_cash=capital, eng=eng,
                           sessions=len(rec.stamps))
        small[str(capital)] = {"B1_buy_hold_50_50": {
                                   "ret": m1["total_return_pct"],
                                   "fees": m1["fees_usd"],
                                   "util": m1["utilization_pct"]},
                               "core_satellite_60_40": {
                                   "ret": m2["total_return_pct"],
                                   "fees": m2["fees_usd"],
                                   "util": m2["utilization_pct"]}}
    report["small_capital_examples"] = {
        "note": "EXAMPLE scenarios only — not the user's actual capital, "
                "not a decided live size; whole-share rounding at small "
                "capital inflates fee drag and breaks utilization",
        "scenarios": small}

    (out / "competition_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    print(f"[r3] report -> {out / 'competition_report.json'}")
    for r in rows:
        print(f"  {r['id']:24s} ret={r['ret']:>9s}% mdd={r['mdd']:>7s}% "
              f"sharpe={r['sharpe']}")
    print(f"  ablation: {report['ablation']['verdict']} "
          f"({report['ablation']['routing_increment_pp']}pp)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
