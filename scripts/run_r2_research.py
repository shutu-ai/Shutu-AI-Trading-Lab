#!/usr/bin/env python3
"""R2 restricted real-history research runner (REAL-OPERATION R2, A-line).

Executes the PRE-REGISTERED rules in configs/r2_research_prereg.yaml
exactly once over the local real IEX snapshot — no new downloads, no
post-hoc parameter iteration. Outputs research_report.json +
research.html into --output-dir.

Universe: SPY+QQQ common continuous window 2020-07-27..2026-11-27 (the
A1 reconciliation finding). Strategies: B0 cash / B1 50-50 buy&hold /
B2 MA-cross (formal grid, WF-selected) / candidate = the R1 replay's
continuous account (metrics extracted from its summary — never re-run
here). Cost stress x2/x3. Descriptive regime buckets (look-ahead
tertiles, disclosed). NO total-return / verified-alpha claims (raw
prices, PIT ASSUMED).
"""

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
from trading_lab.backtest.engine import CostModel, DEFAULT_COST  # noqa: E402
from trading_lab.backtest.arms import MA_GRID  # noqa: E402
from trading_lab.business.research import (  # noqa: E402
    RESEARCH_VERSION, SIZING_BUFFER, CurveRecorder, curve_metrics,
    regime_buckets, run_buy_hold, run_ma_cross_full, stressed_cost,
)
from trading_lab.business.snapshot_source import load_historical_snapshot  # noqa: E402

WINDOW_START = dt.datetime(2020, 7, 27, 0, 0, tzinfo=dt.timezone.utc)
WINDOW_END = dt.datetime(2026, 11, 27, 23, 59, tzinfo=dt.timezone.utc)
FOLDS = [
    ("F1", dt.datetime(2022, 7, 25, 21, 0, tzinfo=dt.timezone.utc),
     dt.datetime(2023, 7, 25, 21, 0, tzinfo=dt.timezone.utc)),
    ("F2", dt.datetime(2023, 7, 25, 21, 0, tzinfo=dt.timezone.utc),
     dt.datetime(2024, 7, 24, 21, 0, tzinfo=dt.timezone.utc)),
    ("F3", dt.datetime(2024, 7, 24, 21, 0, tzinfo=dt.timezone.utc),
     dt.datetime(2025, 7, 24, 21, 0, tzinfo=dt.timezone.utc)),
]
FINAL_OOS_START = dt.datetime(2025, 7, 25, 21, 0, tzinfo=dt.timezone.utc)
INITIAL_CASH = Decimal("100000")

_EXIT_OK = 0


def slice_bars(bars, start, end):
    out = {}
    for sym, series in bars.items():
        out[sym] = [b for b in series
                    if start <= b.ts_event_utc <= end]
    return out


def sessions_in(bars, start, end):
    return len({b.ts_event_utc for series in bars.values()
                for b in series if start <= b.ts_event_utc <= end})


def run_b1(bars, cost):
    eng = ResearchEngine(bars=bars, initial_cash=INITIAL_CASH,
                         seed=0, dataset_hash="r2-b1", code_hash="r2")
    eng.cost = cost
    rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=("SPY", "QQQ"), record=rec)
    m = curve_metrics(rec.stamps, initial_cash=INITIAL_CASH, eng=eng,
                      sessions=sessions_in(bars, WINDOW_START, WINDOW_END))
    m["stamps_skipped_pre_availability"] = rec.skipper.skipped
    return eng, rec, m


def run_b2(bars, cost, short, long_n, metric_start=None):
    eng = ResearchEngine(bars=bars, initial_cash=INITIAL_CASH,
                         seed=0, dataset_hash="r2-b2", code_hash="r2")
    eng.cost = cost
    rec = CurveRecorder(eng)
    run_ma_cross_full(eng, symbol="SPY", short_n=short, long_n=long_n,
                      record=rec)
    stamps = rec.stamps
    if metric_start is not None:
        stamps = [s for s in stamps if s[0] >= metric_start]
    m = curve_metrics(stamps, initial_cash=INITIAL_CASH, eng=eng,
                      sessions=len(stamps))
    m["stamps_skipped_pre_availability"] = rec.skipper.skipped
    return eng, rec, m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--candidate-summary", default=None,
                    help="R1 replay summary.json for the candidate arm")
    ap.add_argument("--output-dir", required=True)
    args = ap.parse_args(argv)

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    bundle = load_historical_snapshot(Path(args.snapshot_dir))
    full_bars = slice_bars(dict(bundle.bars), WINDOW_START, WINDOW_END)
    sessions_total = sessions_in(full_bars, WINDOW_START, WINDOW_END)
    print(f"[research] universe sessions: {sessions_total} "
          f"({WINDOW_START.date()}..{WINDOW_END.date()})")

    report: dict[str, object] = {
        "study_id": "r2-restricted-research-20261128",
        "research_version": RESEARCH_VERSION,
        "prereg": "configs/r2_research_prereg.yaml (committed before run)",
        "universe": {"symbols": ["SPY", "QQQ"], "sessions": sessions_total,
                     "start": WINDOW_START.date().isoformat(),
                     "end": WINDOW_END.date().isoformat()},
        "limitations": [
            "raw prices, no corporate actions: no total-return, no "
            "verified-alpha claims",
            "PIT ASSUMED (next-open availability model)",
            "EXPLORATORY basis (license ATTESTED, not VERIFIED)",
            "regime tertiles are descriptive full-sample buckets (look-ahead "
            "by construction, never a tradable rule)",
        ],
    }

    # ---- B0 cash (trivial) ----
    report["B0_cash"] = {
        "total_return_pct": "0.00", "cagr_pct": "0.00",
        "max_drawdown_pct": "0.00", "sharpe": None, "fees_usd": "0.00",
        "turnover_pct": "0.00", "utilization_pct": "0.00",
    }

    # ---- B1 full window + cost stress ----
    arms_b1: dict[str, object] = {}
    for factor in (1, 2, 3):
        cost = DEFAULT_COST if factor == 1 else stressed_cost(DEFAULT_COST, factor)
        eng, rec, m = run_b1(full_bars, cost)
        # starve-guard: a 50/50 buy&hold that failed to open BOTH legs is a
        # sizing defect, not a strategy result — record it in the arm block
        legs_open = sum(1 for q in eng.account.positions.values() if q > 0)
        m["legs_open"] = str(legs_open)
        m["starved"] = legs_open < 2
        key = "x1" if factor == 1 else f"x{factor}"
        arms_b1[key] = m
        if factor == 1:
            arms_b1["x1"]["regimes"] = regime_buckets(rec.stamps,
                [(b.ts_event_utc, b.close) for b in full_bars["SPY"]])
    report["B1_buy_hold"] = arms_b1

    # ---- B2 full window + cost stress ----
    arms_b2: dict[str, object] = {}
    for factor in (1, 2, 3):
        cost = DEFAULT_COST if factor == 1 else stressed_cost(DEFAULT_COST, factor)
        eng, rec, m = run_b2(full_bars, cost, 2, 6)
        key = "x1" if factor == 1 else f"x{factor}"
        arms_b2[key] = m
    report["B2_ma_cross_full_window"] = arms_b2

    # ---- B2 walk-forward (params selected on train Sharpe only) ----
    folds_out = []
    trials_total = 0
    oos_selected: list[tuple[int, int]] = []
    for fold_id, train_end, test_end in FOLDS:
        train_bars = slice_bars(bundle.bars, WINDOW_START, train_end)
        best, best_sharpe, best_m = None, None, None
        for short, long_n in MA_GRID:
            trials_total += 1
            _eng, _rec, m = run_b2(train_bars, DEFAULT_COST, short, long_n)
            sharpe = float(m["sharpe"]) if m["sharpe"] is not None else float("-inf")
            if best_sharpe is None or sharpe > best_sharpe:
                best, best_sharpe, best_m = (short, long_n), sharpe, m
        test_bars = slice_bars(bundle.bars, WINDOW_START, test_end)
        _eng, _rec, test_m = run_b2(test_bars, DEFAULT_COST, best[0], best[1])
        folds_out.append({
            "fold": fold_id,
            "train_end": train_end.date().isoformat(),
            "test_end": test_end.date().isoformat(),
            "selected_params": f"MA({best[0]},{best[1]})",
            "train_sharpe": best_m["sharpe"],
            "test_metrics": {k: test_m[k] for k in
                             ("total_return_pct", "cagr_pct",
                              "max_drawdown_pct", "sharpe", "fees_usd",
                              "turnover_pct", "utilization_pct")},
        })
        oos_selected.append(best)
    oos_bars = slice_bars(bundle.bars, WINDOW_START, WINDOW_END)
    from collections import Counter
    final_params, _ = Counter(oos_selected).most_common(1)[0]
    _eng, rec_oos, oos_full = run_b2(oos_bars, DEFAULT_COST,
                                     final_params[0], final_params[1])
    oos_stamps = [s for s in rec_oos.stamps if s[0] >= FINAL_OOS_START]
    eng_oos_metrics = curve_metrics(oos_stamps, initial_cash=INITIAL_CASH,
                                    eng=_eng, sessions=len(oos_stamps))
    report["B2_walk_forward"] = {
        "folds": folds_out,
        "trials_used": trials_total,
        "selected_by_fold": [f["selected_params"] for f in folds_out],
        "param_stability": "STABLE" if len(set(oos_selected)) == 1
                           else "DRIFTED",
        "final_oos": {"start": FINAL_OOS_START.date().isoformat(),
                      "params": f"MA({final_params[0]},{final_params[1]})",
                      **{k: eng_oos_metrics[k] for k in
                         ("total_return_pct", "max_drawdown_pct", "sharpe")}},
    }

    # ---- candidate (from the R1 replay summary; never re-run) ----
    if args.candidate_summary and Path(args.candidate_summary).exists():
        s = json.loads(Path(args.candidate_summary).read_text(encoding="utf-8"))
        cr = s["backtest"]["candidate_replay"]
        cont = s["mock_execution"]["continuous"]
        report["candidate_adaptive"] = {
            "basis": "R1 real replay (1595 sessions incl. 1 pre-gap SPY bar; "
                     "candidate runs SPY+QQQ router)",
            "net_return_pct": cr["net_return_pct"],
            "max_drawdown_pct": cr["max_drawdown_pct"],
            "fees_usd": cr["fees"],
            "fills": cr["fills"],
            "turnover_notional_usd": cr["turnover_notional"],
            "initial_cash": cr["initial_cash"],
            "final_equity": cr["final_equity"],
            "sample_gate": cr["sample_gate"],
            "continuous_account": {
                "cycles": cont["cycles"], "fills": cont["ledger"]["fills"],
                "conservation_ok": cont["ledger"]["ok"],
                "positions": cont["ledger"]["positions"],
            },
            "note": cr["note"],
        }

    # ---- incremental-value verdicts (preregistered questions) ----
    verdicts = []
    try:
        cand = float(report["candidate_adaptive"]["net_return_pct"])
        b1 = float(arms_b1["x1"]["total_return_pct"])
        b2 = float(arms_b2["x1"]["total_return_pct"])
        verdicts.append(
            f"candidate vs B1: {cand - b1:+.2f}pp, vs B2: {cand - b2:+.2f}pp "
            "(same initial cash; candidate basis 1595 sessions vs 1594 — "
            "directional only, demo-protocol engine, not alpha)")
    except KeyError:
        verdicts.append("candidate summary unavailable — comparative verdict "
                        "not produced")
    verdicts.append(
        "B2 WF param stability: " + report["B2_walk_forward"]["param_stability"])
    report["incremental_value_verdicts"] = verdicts

    (out / "research_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    html = _render_html(report)
    (out / "research.html").write_text(html, encoding="utf-8")
    print(f"[research] report -> {out / 'research.html'}")
    for key in ("B1_buy_hold", "B2_ma_cross_full_window"):
        m = report[key]["x1"]
        print(f"  {key}: ret={m['total_return_pct']}% mdd={m['max_drawdown_pct']}% "
              f"sharpe={m['sharpe']} util={m['utilization_pct']}%")
    wf = report["B2_walk_forward"]
    print(f"  B2 WF: {wf['param_stability']} {wf['selected_by_fold']} | "
          f"final OOS ret={wf['final_oos']['total_return_pct']}%")
    for v in verdicts:
        print(f"  verdict: {v}")
    return _EXIT_OK


_CSS = ("body{font-family:system-ui,sans-serif;margin:24px;background:#fafafa;"
        "color:#1a1a1a}table{border-collapse:collapse;margin:12px 0;background:"
        "#fff}th,td{border:1px solid #ccc;padding:6px 10px;font-size:14px;text-"
        "align:left}th{background:#eee}h1{font-size:22px}h2{font-size:17px;"
        "margin-top:22px}.warn{background:#fff3cd;border:1px solid #e0c36a;"
        "padding:10px 14px;border-radius:6px;font-size:13px}code{background:"
        "#eee;padding:1px 4px;border-radius:3px;font-size:13px}")


def _table(rows: list[list[str]], header: list[str]) -> str:
    th = "".join(f"<th>{h}</th>" for h in header)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                  for row in rows)
    return f"<table><tr>{th}</tr>{trs}</table>"


def _render_html(r: dict) -> str:
    parts = [
        "<h1>R2 受限真实历史研究报告</h1>",
        "<div class='warn'><b>诚实边界</b>：" + "；".join(r["limitations"]) +
        "</div>",
        f"<p>研究窗口：<code>{r['universe']['start']} .. {r['universe']['end']}</code>"
        f"（{r['universe']['sessions']} 个共同连续 session）；预注册："
        f"<code>{r['prereg']}</code></p>",
        "<h2>策略比较（x1 成本，初始本金 $100,000）</h2>",
        _table([
            ["B0 现金", r["B0_cash"]["total_return_pct"], "0.00", "—", "0.00"],
            ["B1 50/50 买入持有", r["B1_buy_hold"]["x1"]["total_return_pct"],
             r["B1_buy_hold"]["x1"]["max_drawdown_pct"],
             r["B1_buy_hold"]["x1"]["sharpe"],
             r["B1_buy_hold"]["x1"]["utilization_pct"]],
            ["B2 MA(2,6) 全仓", r["B2_ma_cross_full_window"]["x1"]["total_return_pct"],
             r["B2_ma_cross_full_window"]["x1"]["max_drawdown_pct"],
             r["B2_ma_cross_full_window"]["x1"]["sharpe"],
             r["B2_ma_cross_full_window"]["x1"]["utilization_pct"]],
            ["Candidate 自适应（R1 回放口径）",
             r.get("candidate_adaptive", {}).get("net_return_pct", "—"),
             r.get("candidate_adaptive", {}).get("max_drawdown_pct", "—"),
             "—", "—"],
        ], ["策略", "净收益%", "最大回撤%", "Sharpe", "资金利用率%"]),
        "<h2>成本压力（B1 / B2）</h2>",
        _table([
            [f, r["B1_buy_hold"][k]["total_return_pct"],
             r["B2_ma_cross_full_window"][k]["total_return_pct"],
             r["B1_buy_hold"][k]["fees_usd"],
             r["B2_ma_cross_full_window"][k]["fees_usd"]]
            for f, k in (("x1", "x1"), ("x2", "x2"), ("x3", "x3"))
        ], ["成本倍数", "B1 收益%", "B2 收益%", "B1 费用$", "B2 费用$"]),
        "<h2>Walk-Forward（B2，网格仅在 train 段选参）</h2>",
        _table([
            [f["fold"], f["train_end"], f["test_end"], f["selected_params"],
             f["train_sharpe"], f["test_metrics"]["total_return_pct"],
             f["test_metrics"]["max_drawdown_pct"], f["test_metrics"]["sharpe"]]
            for f in r["B2_walk_forward"]["folds"]
        ], ["折", "train 末", "test 末", "选参", "train Sharpe",
            "test 收益%", "test 回撤%", "test Sharpe"]),
        f"<p>参数稳定性：<b>{r['B2_walk_forward']['param_stability']}</b> "
        f"（{r['B2_walk_forward']['selected_by_fold']}）；最终 OOS "
        f"（{r['B2_walk_forward']['final_oos']['start']} 起，"
        f"{r['B2_walk_forward']['final_oos']['params']}）：收益 "
        f"{r['B2_walk_forward']['final_oos']['total_return_pct']}%，回撤 "
        f"{r['B2_walk_forward']['final_oos']['max_drawdown_pct']}%，Sharpe "
        f"{r['B2_walk_forward']['final_oos']['sharpe']}；试验总次数 "
        f"{r['B2_walk_forward']['trials_used']}</p>",
        "<h2>B1 分波动状态绩效（描述性，全样本三分位）</h2>",
        _table([
            [b, d["sessions"], d["period_return_pct"], d["ann_vol_sharpe"],
             d["max_drawdown_pct"]]
            for b, d in sorted(r["B1_buy_hold"]["x1"]["regimes"].items())
            if not b.startswith("_")
        ], ["状态", "sessions", "段收益%", "Sharpe", "回撤%"]),
        "<h2>增量价值判定（预注册问题）</h2>",
        "<ul>" + "".join(f"<li>{v}</li>" for v in
                         r["incremental_value_verdicts"]) + "</ul>",
        "<footer>受限研究 · EXPLORATORY · 不读取 sealed Holdout · "
        "不宣称总回报/已验证 Alpha</footer>",
    ]
    return ("<!doctype html><meta charset='utf-8'><title>R2 受限真实历史研究"
            "</title><style>" + _CSS + "</style>" + "".join(parts))


if __name__ == "__main__":
    sys.exit(main())
