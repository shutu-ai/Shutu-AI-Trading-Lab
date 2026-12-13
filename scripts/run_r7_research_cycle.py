#!/usr/bin/env python3
"""R7 C线闭环运行器（一条命令：枚举假设 → 逐个等基实验 → append-only
登记 → 研究报告 JSON+HTML）。

预注册：``configs/r7_prereg.yaml``（commit 先于运行）。复用：
- research_agent.hypothesis   确定性假设枚举 + HYPOTHESIZED 登记
- research_agent.validate     basis_contract + research 驱动器独立 WF
- research_agent.experiment_registry   判定登记簿 + 假设生命周期账本

诚实性（先声明后执行）：
- 本轮 LLM 参与：NONE——假设全部来自预注册模板（LLM 通道是 Phase 3，
  经 DeepSeek 网关四道防线，另行审批）。
- 一切判定 HIST-EXP-UNVERIFIED：历史实验 ≠ 策略有效性；PASS 不构成
  盈利证据，晋升（影子前向观察）是后续阶段且需另行授权。
- 全窗口结果仅以 FULL_WINDOW_DEVELOPMENT 标注，不参与判定。
- 试验数上限预注册（默认 12/轮），超出如实披露 deferred。

用法：
  python scripts/run_r7_research_cycle.py \
      --snapshot-dir <research_window 命名空间根> \
      --output-dir artifacts/evidence/r7/cycle_<date> \
      [--registry-dir artifacts/evidence/r7/registry]
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from trading_lab.research_agent.experiment_registry import (  # noqa: E402
    ARCHIVED,
    VALIDATED,
    ExperimentRecord,
    ExperimentRegistry,
    HypothesisLedger,
    HypothesisRecord,
)
from trading_lab.research_agent.hypothesis import (  # noqa: E402
    MAX_TRIALS_PER_ROUND,
    STUDY_PREREG,
    enumerate_unverified,
    register_hypotheses,
)
from trading_lab.research_agent.validate import (  # noqa: E402
    BASELINE_LABEL,
    CONCLUSION_LABEL,
    FINAL_OOS_START,
    FULL_WINDOW_LABEL,
    INITIAL_CASH,
    RESEARCH_WINDOW_END,
    RESEARCH_WINDOW_START,
    STRESS_FACTORS,
    WF_FOLDS,
    ExperimentOutcome,
    run_hypothesis_experiment,
)

STUDY_ID = "r7-c-line-research-cycle"


def run_cycle(
    *, snapshot_dir: Path, output_dir: Path, registry_dir: Path,
    repo_root: Path = REPO_ROOT,
    symbols: Sequence[str] = ("SPY", "QQQ"),
    factors: Sequence[str] | None = None,
    trial_cap: int = MAX_TRIALS_PER_ROUND,
    window_start=RESEARCH_WINDOW_START, window_end=RESEARCH_WINDOW_END,
    folds=WF_FOLDS, final_oos_start=FINAL_OOS_START,
    stress_factors: Sequence[int] = STRESS_FACTORS,
    initial_cash: Decimal = INITIAL_CASH,
) -> dict[str, Any]:
    """One research loop round: enumerate → register → validate →
    archive → report. Appends only; a second round skips every already
    registered combination (any status)."""
    snapshot_dir, output_dir = Path(snapshot_dir), Path(output_dir)
    registry_dir = Path(registry_dir)
    registry_dir.mkdir(parents=True, exist_ok=True)
    ledger = HypothesisLedger(registry_dir / "hypotheses.jsonl")
    exp_registry = ExperimentRegistry(registry_dir / "experiments.jsonl")

    specs, deferred = enumerate_unverified(
        symbols=symbols, ledger=ledger, factor_names=factors,
        trial_cap=trial_cap)
    registered = register_hypotheses(ledger, specs)
    # still-unregistered combos AFTER registration = the honest deferred
    # identities (deterministic re-derivation, disclosed in the report)
    leftover, _ = enumerate_unverified(symbols=symbols, ledger=ledger,
                                       factor_names=factors,
                                       trial_cap=10 ** 9)

    outcomes: list[ExperimentOutcome] = []
    for spec in specs:
        outcome = run_hypothesis_experiment(
            spec, snapshot_dir=snapshot_dir, repo_root=Path(repo_root),
            output_dir=output_dir, window_start=window_start,
            window_end=window_end, folds=folds,
            final_oos_start=final_oos_start,
            stress_factors=stress_factors, initial_cash=initial_cash)
        experiment = exp_registry.append(ExperimentRecord(
            hypothesis_id=spec.hypothesis_id,
            factor_name=spec.factor_name,
            verdict=outcome.verdict,
            evidence_path=outcome.evidence_path,
            note=f"{spec.symbol}: {spec.statement}"))
        ledger.append(_lifecycle_record(spec, outcome,
                                        experiment.seq,
                                        outcome.evidence_path))
        outcomes.append(outcome)

    report = _build_report(
        specs=specs, deferred_count=deferred, leftover=leftover,
        outcomes=outcomes,
        window=(window_start, window_end), folds=folds,
        final_oos_start=final_oos_start,
        stress_factors=stress_factors, trial_cap=trial_cap)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "research_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    (output_dir / "research.html").write_text(
        _render_html(report), encoding="utf-8")
    _print_summary(report)
    return report


def _lifecycle_record(spec, outcome: ExperimentOutcome, experiment_seq: int,
                      evidence_path: str) -> HypothesisRecord:
    status = VALIDATED if outcome.verdict == "PASS" else ARCHIVED
    return HypothesisRecord(
        hypothesis_id=spec.hypothesis_id, factor_name=spec.factor_name,
        symbol=spec.symbol, statement=spec.statement, status=status,
        verdict=outcome.verdict, reasons=tuple(outcome.reasons),
        experiment_seq=experiment_seq, evidence_path=evidence_path)


def _build_report(*, specs, deferred_count, leftover, outcomes, window,
                  folds, final_oos_start, stress_factors,
                  trial_cap) -> dict[str, Any]:
    distribution = {"PASS": 0, "FAIL": 0, "INCONCLUSIVE": 0}
    for o in outcomes:
        distribution[o.verdict] += 1
    archived = [o for o in outcomes if o.verdict in ("FAIL", "INCONCLUSIVE")]
    falsified = [{"hypothesis_id": o.hypothesis_id,
                  "factor_name": o.factor_name, "symbol": o.symbol,
                  "verdict": o.verdict, "reasons": list(o.reasons)}
                 for o in archived]
    open_combinations = [
        {"factor_name": s.factor_name, "symbol": s.symbol,
         "hypothesis_id": s.hypothesis_id} for s in leftover]
    # 审查修复（2026-12-13）：prereg 标签来自本轮 specs 的真实值——
    # 家族级 prereg（v1/v2 混合轮）不得被硬编码常量错标
    prereg_labels = sorted({s.study_prereg for s in specs})
    prereg_label = (prereg_labels[0] if len(prereg_labels) == 1
                    else ("mixed:" + "+".join(prereg_labels))
                    if prereg_labels else STUDY_PREREG)
    return {
        "study_id": STUDY_ID,
        "study_prereg": prereg_label,
        "conclusion_label": CONCLUSION_LABEL,
        "honesty_note": "历史实验 ≠ 策略有效性（UNVERIFIED，直至前向窗口）"
                        "；登记簿 PASS ≠ 盈利证据",
        "llm_participation": "NONE — 本轮假设全部来自预注册模板；LLM 通道"
                             "（DeepSeek 网关）是 Phase 3，另行审批",
        "trial_budget": {"cap_per_round": trial_cap,
                         "registered_this_round": len(specs),
                         "deferred": deferred_count},
        "universe": {"symbols": sorted({s.symbol for s in specs}) or None,
                     "window_start": window[0].isoformat(),
                     "window_end": window[1].isoformat()},
        "walk_forward": {"folds": [
            {"id": f[0], "train_end": f[1].isoformat(),
             "test_end": f[2].isoformat()} for f in folds],
            "final_oos_start": final_oos_start.isoformat(),
            "scoring": "R3 分段方法：段首净值为基，段内费用/换手/回撤，"
                       "预热不计入；固定规则无参数搜索"},
        "cost_stress_factors": list(stress_factors),
        "basis_contract": dict(outcomes[0].contract) if outcomes else None,
        "equal_basis_note": "所有 arm 消费同一 research-window 快照并披露"
                            "同一契约；dataset_hash 不匹配即拒绝出结论",
        "hypotheses": [_hypothesis_summary(o) for o in outcomes],
        "verdict_distribution": distribution,
        "archived_count": len(archived),
        "next_research_inputs": {
            "falsified": falsified,
            "open_combinations": open_combinations,
            "promotion_note": "PASS（HIST-EXP）的下一站是影子账户前向观察"
                              "（FWD-RUN），需另行授权——本轮无任何晋升",
        },
        "limitations": [
            "raw prices, no corporate actions: no total-return/alpha claims",
            "PIT ASSUMED (next-open availability)",
            "EXPLORATORY basis; Holdout SEALED",
            f"全窗口结果仅标注 {FULL_WINDOW_LABEL}，不参与判定",
        ],
    }


def _hypothesis_summary(o: ExperimentOutcome) -> dict[str, Any]:
    return {
        "hypothesis_id": o.hypothesis_id,
        "factor_name": o.factor_name,
        "symbol": o.symbol,
        "statement": o.statement,
        "verdict": o.verdict,
        "reasons": list(o.reasons),
        "oos_pooled": {k: dict(v) for k, v in o.oos_pooled.items()},
        "oos_segments": [
            {"label": s.label, "start": s.start, "end": s.end,
             "stamps": s.stamps,
             "metrics": dict(s.metrics) if s.metrics else None}
            for s in o.oos_segments],
        FULL_WINDOW_LABEL: {
            "note": o.full_window_development["note"],
            "candidate": {k: dict(v) for k, v
                          in o.full_window_development["candidate"].items()},
            BASELINE_LABEL: {
                k: dict(v) for k, v
                in o.full_window_development[BASELINE_LABEL].items()},
        },
        "evidence_path": o.evidence_path,
    }


def _print_summary(report: Mapping[str, Any]) -> None:
    print(f"[r7] study {report['study_id']} prereg={report['study_prereg']}")
    print(f"[r7] registered={report['trial_budget']['registered_this_round']}"
          f" deferred={report['trial_budget']['deferred']}"
          f" (cap={report['trial_budget']['cap_per_round']}/round)")
    for h in report["hypotheses"]:
        pooled = h["oos_pooled"]
        print(f"  {h['factor_name']:24s} {h['symbol']}: {h['verdict']:13s}"
              f" sharpe_x1={pooled.get('x1', {}).get('sharpe')}"
              f" ret_x3={pooled.get('x3', {}).get('return')}")
        if h["reasons"]:
            print(f"    reasons: {'; '.join(h['reasons'])}")
    print(f"[r7] verdicts: {report['verdict_distribution']}"
          f" archived={report['archived_count']}")
    print(f"[r7] ALL CONCLUSIONS {report['conclusion_label']} — "
          "历史实验 ≠ 策略有效性")


# ---------------------------------------------------------------------------
# HTML（R2/R3 报告风格：单文件、表格 + 诚实边界警示框）
# ---------------------------------------------------------------------------

_CSS = ("body{font-family:system-ui,sans-serif;margin:24px;background:#fafafa;"
        "color:#1a1a1a}table{border-collapse:collapse;margin:12px 0;background:"
        "#fff}th,td{border:1px solid #ccc;padding:6px 10px;font-size:14px;text-"
        "align:left}th{background:#eee}h1{font-size:22px}h2{font-size:17px;"
        "margin-top:22px}.warn{background:#fff3cd;border:1px solid #e0c36a;"
        "padding:10px 14px;border-radius:6px;font-size:13px}code{background:"
        "#eee;padding:1px 4px;border-radius:3px;font-size:13px}"
        ".pass{color:#0a7d32}.fail{color:#b3261e}.inc{color:#8a6d00}")


def _table(rows: list[list[str]], header: list[str]) -> str:
    th = "".join(f"<th>{h}</th>" for h in header)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                  for row in rows)
    return f"<table><tr>{th}</tr>{trs}</table>"


def _verdict_cell(verdict: str) -> str:
    cls = {"PASS": "pass", "FAIL": "fail"}.get(verdict, "inc")
    return f"<span class='{cls}'>{verdict}</span>"


def _render_html(r: Mapping[str, Any]) -> str:
    budget = r["trial_budget"]
    rows = []
    for h in r["hypotheses"]:
        x1, x3 = h["oos_pooled"].get("x1", {}), h["oos_pooled"].get("x3", {})
        rows.append([
            h["factor_name"], h["symbol"],
            f"<code>{h['hypothesis_id'][:12]}…</code>",
            _verdict_cell(h["verdict"]),
            str(x1.get("sharpe")), str(x1.get("returns_count")),
            str(x3.get("return")), str(x3.get("returns_count")),
            "; ".join(h["reasons"]) or "—"])
    fw_rows = []
    for h in r["hypotheses"]:
        cand = h[FULL_WINDOW_LABEL]["candidate"]
        fw_rows.append([h["factor_name"], h["symbol"]]
                       + [str(cand.get(k, {}).get("total_return_pct"))
                          for k in ("x1", "x2", "x3")])
    parts = [
        "<h1>R7 C线 自主研究闭环报告</h1>",
        "<div class='warn'><b>诚实边界</b>：" + r["honesty_note"]
        + "；LLM 参与：" + r["llm_participation"] + "。</div>",
        f"<p>研究窗口：<code>{r['universe']['window_start']} .. "
        f"{r['universe']['window_end']}</code>；预注册："
        f"<code>{r['study_prereg']}</code>；结论标签："
        f"<code>{r['conclusion_label']}</code>；试验预算：本轮登记 "
        f"{budget['registered_this_round']}/{budget['cap_per_round']}，"
        f"deferred {budget['deferred']}</p>",
        "<h2>假设判定（等基独立 WF，判据=预注册）</h2>",
        _table(rows, ["因子", "符号", "hypothesis_id", "verdict",
                      "OOS Sharpe(x1)", "n_rets(x1)", "OOS 收益(x3)",
                      "n_rets(x3)", "reasons"]),
        f"<p>判定分布：{r['verdict_distribution']}；归档 "
        f"{r['archived_count']}（append-only，附 reasons）。</p>",
        "<h2>全窗口开发内结果（FULL_WINDOW_DEVELOPMENT — 非 OOS，"
        "不参与判定）</h2>",
        _table(fw_rows, ["因子", "符号", "全窗口收益% x1", "x2", "x3"]),
        "<h2>下一轮研究输入（next_research_inputs）</h2>",
        "<ul><li><b>被证伪方向</b>：<ul>"
        + "".join(f"<li>{f['factor_name']} @ {f['symbol']} — "
                  f"{f['verdict']}: {'; '.join(f['reasons'])}</li>"
                  for f in r["next_research_inputs"]["falsified"])
        + "</ul></li><li><b>未测组合（deferred）</b>："
        + str(len(r["next_research_inputs"]["open_combinations"]))
        + " 个（下一轮确定性重枚举）</li><li>"
        + r["next_research_inputs"]["promotion_note"] + "</li></ul>",
        "<h2>局限（先声明）</h2>",
        "<ul>" + "".join(f"<li>{l}</li>" for l in r["limitations"])
        + "</ul>",
        "<footer>R7 C线 · HIST-EXP · EXPLORATORY · 不读取 sealed Holdout ·"
        " 不宣称总回报/已验证 Alpha · 判定 append-only 可审计</footer>",
    ]
    return ("<!doctype html><meta charset='utf-8'><title>R7 C线 研究闭环"
            "报告</title><style>" + _CSS + "</style>" + "".join(parts))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="R7 C线 research loop — one command: enumerate "
                    "hypotheses, validate on equal basis, register, report")
    ap.add_argument("--snapshot-dir", required=True,
                    help="research-window snapshot namespace root (equal "
                         "basis; real collected data)")
    ap.add_argument("--output-dir", required=True,
                    help="cycle output dir (report JSON+HTML + evidence/)")
    ap.add_argument("--registry-dir",
                    default=str(REPO_ROOT / "artifacts/evidence/r7/registry"),
                    help="append-only registry dir (hypotheses.jsonl + "
                         "experiments.jsonl)")
    ap.add_argument("--symbols", default="SPY,QQQ",
                    help="universe symbols for enumeration")
    ap.add_argument("--factors", default=None,
                    help="comma-separated factor names (default: all "
                         "preregistered)")
    ap.add_argument("--trial-cap", type=int, default=MAX_TRIALS_PER_ROUND,
                    help="preregistered per-round trial cap")
    args = ap.parse_args(argv)
    factors = args.factors.split(",") if args.factors else None
    run_cycle(snapshot_dir=Path(args.snapshot_dir),
              output_dir=Path(args.output_dir),
              registry_dir=Path(args.registry_dir),
              symbols=tuple(s.strip().upper()
                            for s in args.symbols.split(",") if s.strip()),
              factors=factors, trial_cap=args.trial_cap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
