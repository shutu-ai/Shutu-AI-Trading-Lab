#!/usr/bin/env python3
"""R7 C线 Phase 3 — AI 自主研究闭环运行器（一条命令）.

读登记历史 → AI 提 N 个假设（≤6，经既有 DeepSeek 网关）→ 逐个等基
独立 WF 实验（validate/basis_contract 只读复用）→ append-only 登记
→ 报告 JSON+HTML（含 LLM 调用次数/费用——经网关账本自动记账）。

硬边界（先声明后执行）：
- AI 只经现有 DeepSeek 网关（``CostedDeepSeekClient`` + SQLite 预算
  事务 + 调用硬上限 + 按 usage 记账；输入侧 ``sanitize_prompt``
  DATA-FENCE；输出侧严格解析 fail-closed）——除注入的 client 外
  不新增任何 LLM 通道；
- AI 假设必须落在受控研究 DSL 内（``research_agent.dsl``，闭集词
  表 + 有界参数）；DSL 外输出在解析侧拒绝（如实登记拒绝原因），
  绝不解释执行任何 AI 生成的代码；
- 独立验证层（``validate.py`` / ``basis_contract``）只读复用，未
  被假设生成侧修改；
- 登记预算上限：每轮 ≤ 6 个 AI 假设（``--cap`` 不得放宽）；
- 研究失败（客户端错误、全拒、INCONCLUSIVE）是合法结果，如实进
  报告；一切判定 HIST-EXP-UNVERIFIED。

用法：
  # 真实运行（需操作者已签批的 provider_activation；真实 LLM 调用
  # 属既有授权范围 1000 次/$20，经网关计费）：
  python scripts/run_r7_ai_cycle.py \
      --snapshot-dir <research_window 命名空间根> \
      --output-dir artifacts/evidence/r7/ai_cycle_<date> \
      --activation configs/provider_activation.yaml

  # 离线演练（不调 LLM，只产出 prompt 预览 + 历史快照，供授权核对）：
  python scripts/run_r7_ai_cycle.py --snapshot-dir ... --output-dir ... \
      --dry-run
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT / "src", REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from apps.llm_gateway.deepseek_client import (  # noqa: E402
    ActivationRefused,
    CostedDeepSeekClient,
    load_activation,
)
from trading_lab.research_agent.dsl import (  # noqa: E402
    AI_PREREG_VERSION,
    FINAL_OOS_START,
    INITIAL_CASH,
    RESEARCH_WINDOW_END,
    RESEARCH_WINDOW_START,
    STRESS_FACTORS,
    WF_FOLDS,
    DslHypothesis,
    compile_hypothesis,
    dsl_hypothesis_id,
    run_dsl_experiment,
)
from trading_lab.research_agent.experiment_registry import (  # noqa: E402
    ARCHIVED,
    VALIDATED,
    ExperimentRecord,
    ExperimentRegistry,
    HypothesisLedger,
    HypothesisRecord,
)
from trading_lab.research_agent.hypothesis_gen import (  # noqa: E402
    AI_HYPOTHESIS_CAP_PER_ROUND,
    SUPERSESSION_REGISTER_FILENAME,
    GenerationOutcome,
    HypothesisGenerator,
    load_research_history,
    register_dsl_hypotheses,
    scrub_text,
)
from trading_lab.research_agent.validate import (  # noqa: E402
    BASELINE_LABEL,
    CONCLUSION_LABEL,
    FULL_WINDOW_LABEL,
    ExperimentOutcome,
)

STUDY_ID = "r7-c-line-ai-research-cycle"

_LLM_PARTICIPATION = (
    "STRUCTURED_DSL — 假设由 LLM 经既有 DeepSeek 网关提出："
    "CostedDeepSeekClient（SQLite 预算事务 reserve→confirm + 调用硬上限"
    " + 按 usage 记账）+ sanitize_prompt DATA-FENCE（输入侧）+ 受控研究"
    " DSL 严格解析（输出侧，fail-closed：越界/不可解析逐条拒绝，绝不解释"
    "执行）；无任何 AI 生成的代码被执行"
)


def _open_registries(registry_dir: Path) -> tuple[HypothesisLedger,
                                                  ExperimentRegistry]:
    registry_dir.mkdir(parents=True, exist_ok=True)
    return (HypothesisLedger(registry_dir / "hypotheses.jsonl"),
            ExperimentRegistry(registry_dir / "experiments.jsonl"))


def _wire_client(activation_path: str | None,
                 output_dir: Path) -> tuple[CostedDeepSeekClient,
                                            Mapping[str, object]]:
    """Real-gateway path: activation → attested client（预算/调用上限
    全部来自签批文件；R5 §2 修复：预算 SQLite 与调用日志固定在全局
    私有状态路径 C:\\shutu\\state\\llm\\，与市场信息分析共享同一实际
    有效授权额度——每轮研究不再各自持有隔离账本）。"""
    if not activation_path:
        raise ValueError(
            "no LLM client: offline runs must inject a client "
            "(run_ai_cycle(client=...)); real runs require --activation "
            "pointing at an attested provider_activation document")
    activation = load_activation(Path(activation_path))   # fail-closed
    output_dir.mkdir(parents=True, exist_ok=True)
    global_state = Path(r"C:\shutu\state\llm")
    global_state.mkdir(parents=True, exist_ok=True)
    client = CostedDeepSeekClient(
        activation,
        call_log_path=global_state / "llm_calls.jsonl",
        budget_db_path=global_state / "budget.sqlite3")
    auth_block: dict[str, object] = {
        "authorization_ref": activation.authorization_ref,
        "attested_by": activation.attested_by,
        "attested_at": activation.attested_at,
        "scope": activation.scope,
        "budget_usd": str(activation.budget_usd),
        "max_calls": activation.max_calls,
        "model": activation.model,
        "endpoint": activation.endpoint,
        "monthly_cap_usd": (str(activation.monthly_cap_usd)
                            if activation.monthly_cap_usd is not None
                            else None),
    }
    return client, auth_block


def _budget_snapshot(client: Any) -> dict[str, Any]:
    """LLM 费用/调用数快照（权威来源是网关的 SQLite 账本；不暴露
    任何凭据材料）。"""
    fields: dict[str, Any] = {}
    for name in ("calls_made", "spent_usd", "budget_usd", "remaining_usd"):
        value = getattr(client, name, None)
        fields[name] = str(value) if value is not None else None
    log = getattr(client, "call_log_path", None)
    fields["call_log_path"] = str(log) if log is not None else None
    return fields


def _run_one_experiment(hyp: DslHypothesis, *, snapshot_dir: Path,
                        repo_root: Path, output_dir: Path,
                        provenance: Mapping[str, str],
                        window_start, window_end, folds, final_oos_start,
                        stress_factors, initial_cash: Decimal,
                        ) -> tuple[ExperimentOutcome, bool]:
    """One independent experiment; 实验异常是合法研究失败——降级为
    INCONCLUSIVE 并落错误证据（绝不吞掉、绝不改判 PASS）。"""
    try:
        outcome = run_dsl_experiment(
            hyp, snapshot_dir=snapshot_dir, repo_root=repo_root,
            output_dir=output_dir, provenance=dict(provenance),
            window_start=window_start, window_end=window_end, folds=folds,
            final_oos_start=final_oos_start, stress_factors=stress_factors,
            initial_cash=initial_cash)
        return outcome, False
    except Exception as exc:                        # noqa: BLE001
        hid = dsl_hypothesis_id(hyp)
        reason = scrub_text(
            f"EXPERIMENT_ERROR:{type(exc).__name__}: {exc}", 240)
        evidence_dir = Path(output_dir) / "evidence"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        evidence_path = evidence_dir / f"{hid}.json"
        evidence_path.write_text(json.dumps({
            "conclusion_label": CONCLUSION_LABEL,
            "hypothesis_id": hid,
            "origin": "AI_GENERATED_DSL",
            "verdict": "INCONCLUSIVE",
            "reasons": [reason],
            "honesty_note": "实验执行失败如实登记为 INCONCLUSIVE（研究"
                            "失败是合法结果）；无任何判定输入产生",
        }, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8")
        outcome = ExperimentOutcome(
            hypothesis_id=hid,
            factor_name=compile_hypothesis(hyp).factor_name,
            symbol=hyp.symbol,
            statement=compile_hypothesis(hyp).statement,
            verdict="INCONCLUSIVE", reasons=(reason,), contract={},
            verdict_inputs={}, oos_pooled={}, oos_segments=(),
            full_window_development={}, baseline_b1_full_window=None,
            evidence_path=str(evidence_path))
        return outcome, True


def run_ai_cycle(
    *, snapshot_dir: Path, output_dir: Path, registry_dir: Path,
    repo_root: Path = REPO_ROOT,
    client: Any | None = None, activation_path: str | None = None,
    symbols: Sequence[str] = ("SPY", "QQQ"),
    cap: int = AI_HYPOTHESIS_CAP_PER_ROUND,
    generator_version: str = "deepseek:dsl:v1",
    window_start=RESEARCH_WINDOW_START, window_end=RESEARCH_WINDOW_END,
    folds=WF_FOLDS, final_oos_start=FINAL_OOS_START,
    stress_factors: Sequence[int] = STRESS_FACTORS,
    initial_cash: Decimal = INITIAL_CASH,
) -> dict[str, Any]:
    """One AI research round: history → hypotheses (≤ cap) → independent
    equal-basis WF experiments → append-only registration → report."""
    if cap < 0 or cap > AI_HYPOTHESIS_CAP_PER_ROUND:
        raise ValueError(
            f"cap must be within the registered budget [0, "
            f"{AI_HYPOTHESIS_CAP_PER_ROUND}], got {cap} — the per-round "
            "AI hypothesis budget is never widened at run time")
    universe = frozenset(symbols)
    ledger, exp_registry = _open_registries(Path(registry_dir))

    # -- 登记历史（verify-before-read：篡改的登记簿拒绝服务）-----------
    # Cash V2 supersession（2026-12-13 指令 §3）与登记簿同目录：
    # 存在即注入（下一轮读取修复结果与公平基准），篡改整体拒绝
    history = load_research_history(
        experiments=exp_registry, hypotheses=ledger,
        supersession_path=Path(registry_dir) / SUPERSESSION_REGISTER_FILENAME)

    # -- AI 假设生成（经既有网关防线；注入 client 或签批 activation）---
    if client is None:
        client, auth_block = _wire_client(activation_path,
                                          Path(output_dir))
    else:
        auth_block = {
            "note": "injected client (offline/test path) — no activation "
                    "document involved on this run",
        }
    generator = HypothesisGenerator(client, version=generator_version)
    if cap > 0:
        generation = generator.generate(history, universe=sorted(universe),
                                        cap=cap)
    else:                       # cap=0: an explicitly zero-budget round
        generation = GenerationOutcome(
            status="UNKNOWN", accepted=(), attempts=(), call_attempts=0)

    # -- 登记去重（同规则再提议 = 同 id = 拒绝，如实披露）--------------
    registered_ids = set(ledger.latest_by_id())
    fresh: list[DslHypothesis] = []
    already: list[dict[str, str]] = []
    for hyp in generation.accepted:
        hid = dsl_hypothesis_id(hyp)
        if hid in registered_ids:
            already.append({"hypothesis_id": hid,
                            "factor_name": compile_hypothesis(hyp)
                            .factor_name,
                            "reason": "ALREADY_REGISTERED"})
        else:
            fresh.append(hyp)
    register_dsl_hypotheses(ledger, fresh)

    # -- 逐个独立实验 + 双账本登记（判定 append-only）------------------
    outcomes: list[ExperimentOutcome] = []
    degraded: list[dict[str, str]] = []
    for hyp in fresh:
        provenance = {
            "generator": generator_version,
            "gateway": "apps.llm_gateway.CostedDeepSeekClient",
            "prereg": AI_PREREG_VERSION,
            "hypothesis_name": hyp.hypothesis_name,
        }
        outcome, was_degraded = _run_one_experiment(
            hyp, snapshot_dir=Path(snapshot_dir), repo_root=Path(repo_root),
            output_dir=Path(output_dir), provenance=provenance,
            window_start=window_start, window_end=window_end, folds=folds,
            final_oos_start=final_oos_start, stress_factors=stress_factors,
            initial_cash=initial_cash)
        experiment = exp_registry.append(ExperimentRecord(
            hypothesis_id=outcome.hypothesis_id,
            factor_name=outcome.factor_name,
            verdict=outcome.verdict,
            evidence_path=outcome.evidence_path,
            note=f"{hyp.symbol}: {outcome.statement}"))
        status = VALIDATED if outcome.verdict == "PASS" else ARCHIVED
        ledger.append(HypothesisRecord(
            hypothesis_id=outcome.hypothesis_id,
            factor_name=outcome.factor_name, symbol=hyp.symbol,
            statement=outcome.statement, status=status,
            verdict=outcome.verdict, reasons=tuple(outcome.reasons),
            experiment_seq=experiment.seq,
            evidence_path=outcome.evidence_path,
            note=scrub_text(hyp.rationale, 400)))
        outcomes.append(outcome)
        if was_degraded:
            degraded.append({"hypothesis_id": outcome.hypothesis_id,
                             "reason": outcome.reasons[0] if
                             outcome.reasons else "EXPERIMENT_ERROR"})

    report = _build_report(
        generation=generation, fresh=fresh, already=already,
        degraded=degraded, outcomes=outcomes, cap=cap,
        auth_block=auth_block, budget=_budget_snapshot(client),
        universe=sorted(universe),
        window=(window_start, window_end), folds=folds,
        final_oos_start=final_oos_start, stress_factors=stress_factors)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "ai_research_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    (output_dir / "ai_research.html").write_text(
        _render_html(report), encoding="utf-8")
    _print_summary(report)
    return report


# ---------------------------------------------------------------------------
# 报告（JSON + HTML；AI 派生文本一律净化 + HTML 转义）
# ---------------------------------------------------------------------------

def _build_report(*, generation: GenerationOutcome, fresh, already,
                  degraded, outcomes, cap, auth_block, budget, universe,
                  window, folds, final_oos_start, stress_factors,
                  ) -> dict[str, Any]:
    distribution = {"PASS": 0, "FAIL": 0, "INCONCLUSIVE": 0}
    for o in outcomes:
        distribution[o.verdict] += 1
    archived = [o for o in outcomes if o.verdict in ("FAIL",
                                                     "INCONCLUSIVE")]
    falsified = [{"hypothesis_id": o.hypothesis_id,
                  "factor_name": o.factor_name, "symbol": o.symbol,
                  "verdict": o.verdict, "reasons": list(o.reasons)}
                 for o in archived]
    refused = [{"attempt": a.attempt, "status": a.status,
                "reason": a.reason, "hypothesis_id": a.hypothesis_id}
               for a in generation.attempts if a.status != "ACCEPTED"]
    return {
        "study_id": STUDY_ID,
        "study_prereg": AI_PREREG_VERSION,
        "conclusion_label": CONCLUSION_LABEL,
        "honesty_note": "历史实验 ≠ 策略有效性（UNVERIFIED，直至前向窗口）"
                        "；登记簿 PASS ≠ 盈利证据；AI 假设 ≠ 人工预注册假"
                        "设的结论等级——同一判据、同一等基契约",
        "llm_participation": _LLM_PARTICIPATION,
        "ai_round": {
            "cap_per_round": cap,
            "generation_status": generation.status,
            "accepted": len(generation.accepted),
            "registered_this_round": len(fresh),
            "already_registered_skipped": already,
            "call_attempts": generation.call_attempts,
            "refused": refused,
            "experiments_degraded_to_inconclusive": degraded,
            "parse_discipline": "fail-closed：键集不匹配/越界参数/词表外值"
                                "/重复 id 逐条拒绝并披露原因；绝不解释执行"
                                "任何模型输出",
        },
        "llm_budget": budget,
        "authorization": dict(auth_block),
        "universe": {"symbols": list(universe),
                     "window_start": window[0].isoformat(),
                     "window_end": window[1].isoformat()},
        "walk_forward": {"folds": [
            {"id": f[0], "train_end": f[1].isoformat(),
             "test_end": f[2].isoformat()} for f in folds],
            "final_oos_start": final_oos_start.isoformat(),
            "scoring": "R3 分段方法（与 Phase 2 同一预注册判据，未修改）"},
        "cost_stress_factors": list(stress_factors),
        "basis_contract": dict(outcomes[0].contract) if outcomes else None,
        "equal_basis_note": "所有 arm 消费同一 research-window 快照并披露"
                            "同一契约；dataset_hash 不匹配即拒绝出结论",
        "hypotheses": [_hypothesis_summary(o) for o in outcomes],
        "verdict_distribution": distribution,
        "archived_count": len(archived),
        "next_research_inputs": {
            "falsified": falsified,
            "promotion_note": "PASS（HIST-EXP）的下一站是影子账户前向观察"
                              "（FWD-RUN），需另行授权——本轮无任何晋升",
        },
        "limitations": [
            "raw prices, no corporate actions: no total-return/alpha claims",
            "PIT ASSUMED (next-open availability)",
            "EXPLORATORY basis; Holdout SEALED",
            f"全窗口结果仅标注 {FULL_WINDOW_LABEL}，不参与判定",
            "AI 假设 ∈ 受控研究 DSL；DSL 参数有界、一次运行无参数搜索",
            "独立验证层（validate.py/basis_contract）未被假设生成侧修改",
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
            "note": (o.full_window_development.get("note", "")
                     if o.full_window_development else ""),
            "candidate": {k: dict(v) for k, v
                          in (o.full_window_development or {})
                          .get("candidate", {}).items()},
            BASELINE_LABEL: {
                k: dict(v) for k, v
                in (o.full_window_development or {})
                .get(BASELINE_LABEL, {}).items()},
        },
        "evidence_path": o.evidence_path,
    }


def _print_summary(report: Mapping[str, Any]) -> None:
    ai = report["ai_round"]
    budget = report["llm_budget"]
    print(f"[r7-ai] study {report['study_id']} prereg="
          f"{report['study_prereg']} generation={ai['generation_status']}")
    print(f"[r7-ai] accepted={ai['accepted']}/{ai['cap_per_round']}"
          f" registered={ai['registered_this_round']}"
          f" call_attempts={ai['call_attempts']}"
          f" ledger_calls={budget.get('calls_made')}"
          f" ledger_spent=${budget.get('spent_usd')}")
    for r in ai["refused"]:
        print(f"  refused attempt {r['attempt']}: {r['reason']}")
    for h in report["hypotheses"]:
        pooled = h["oos_pooled"]
        print(f"  {h['factor_name']:32s} {h['symbol']}: "
              f"{h['verdict']:13s} sharpe_x1="
              f"{pooled.get('x1', {}).get('sharpe')} ret_x3="
              f"{pooled.get('x3', {}).get('return')}")
        if h["reasons"]:
            print(f"    reasons: {'; '.join(h['reasons'])}")
    print(f"[r7-ai] verdicts: {report['verdict_distribution']}"
          f" archived={report['archived_count']}")
    print(f"[r7-ai] ALL CONCLUSIONS {report['conclusion_label']} — "
          "历史实验 ≠ 策略有效性")


# ---------------------------------------------------------------------------
# HTML（R2/R3 报告风格；AI 派生文本一律 html.escape）
# ---------------------------------------------------------------------------

_CSS = ("body{font-family:system-ui,sans-serif;margin:24px;background:#fafafa;"
        "color:#1a1a1a}table{border-collapse:collapse;margin:12px 0;background:"
        "#fff}th,td{border:1px solid #ccc;padding:6px 10px;font-size:14px;text-"
        "align:left}th{background:#eee}h1{font-size:22px}h2{font-size:17px;"
        "margin-top:22px}.warn{background:#fff3cd;border:1px solid #e0c36a;"
        "padding:10px 14px;border-radius:6px;font-size:13px}code{background:"
        "#eee;padding:1px 4px;border-radius:3px;font-size:13px}"
        ".pass{color:#0a7d32}.fail{color:#b3261e}.inc{color:#8a6d00}"
        ".ref{color:#b3261e;font-size:13px}")


def _esc(value: object) -> str:
    return html.escape(str(value))


def _table(rows: list[list[str]], header: list[str]) -> str:
    th = "".join(f"<th>{h}</th>" for h in header)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                  for row in rows)
    return f"<table><tr>{th}</tr>{trs}</table>"


def _verdict_cell(verdict: str) -> str:
    cls = {"PASS": "pass", "FAIL": "fail"}.get(verdict, "inc")
    return f"<span class='{cls}'>{_esc(verdict)}</span>"


def _render_html(r: Mapping[str, Any]) -> str:
    ai = r["ai_round"]
    budget = r["llm_budget"]
    auth = r["authorization"]
    rows = []
    for h in r["hypotheses"]:
        x1, x3 = h["oos_pooled"].get("x1", {}), h["oos_pooled"].get("x3", {})
        rows.append([
            _esc(h["factor_name"]), _esc(h["symbol"]),
            f"<code>{_esc(h['hypothesis_id'][:12])}…</code>",
            _verdict_cell(h["verdict"]),
            str(x1.get("sharpe")), str(x3.get("return")),
            _esc("; ".join(h["reasons"])) or "—"])
    refused_rows = [
        [str(ref["attempt"]), _esc(ref["status"]), _esc(ref["reason"])]
        for ref in ai["refused"]] or [["—", "—", "无拒绝（全部接受）"]]
    auth_items = "".join(
        f"<li><code>{_esc(k)}</code>: {_esc(v)}</li>"
        for k, v in sorted(auth.items()) if v is not None)
    budget_items = "".join(
        f"<li><code>{_esc(k)}</code>: {_esc(v)}</li>"
        for k, v in sorted(budget.items()) if v is not None)
    parts = [
        "<h1>R7 C线 AI 自主研究闭环报告（Phase 3）</h1>",
        "<div class='warn'><b>诚实边界</b>：" + _esc(r["honesty_note"])
        + "。</div>",
        "<div class='warn'><b>LLM 参与</b>：" + _esc(r["llm_participation"])
        + "。</div>",
        f"<p>研究窗口：<code>{_esc(r['universe']['window_start'])} .. "
        f"{_esc(r['universe']['window_end'])}</code>；预注册："
        f"<code>{_esc(r['study_prereg'])}</code>；结论标签："
        f"<code>{_esc(r['conclusion_label'])}</code>；AI 假设预算：本轮 "
        f"{ai['registered_this_round']}/{ai['cap_per_round']}"
        f"（接受 {ai['accepted']}，调用尝试 {ai['call_attempts']}）</p>",
        "<h2>AI 轮次核算（每名额独立 fail-closed）</h2>",
        _table(refused_rows, ["名额", "状态", "原因（截断+净化）"]),
        "<h2>LLM 预算与授权核对（网关账本权威）</h2>",
        f"<ul>{budget_items}</ul><ul>{auth_items}</ul>",
        "<h2>AI 假设判定（等基独立 WF，判据=Phase 2 预注册，未修改）</h2>",
        _table(rows, ["DSL 因子名", "符号", "hypothesis_id", "verdict",
                      "OOS Sharpe(x1)", "OOS 收益(x3)", "reasons"]),
        f"<p>判定分布：{_esc(r['verdict_distribution'])}；归档 "
        f"{r['archived_count']}（append-only，附 reasons）。</p>",
        "<h2>下一轮研究输入（next_research_inputs）</h2>",
        "<ul><li><b>被证伪方向</b>：<ul>"
        + ("".join(
            f"<li>{_esc(f['factor_name'])} @ {_esc(f['symbol'])} — "
            f"{_esc(f['verdict'])}: {_esc('; '.join(f['reasons']))}</li>"
            for f in r["next_research_inputs"]["falsified"])
           or "<li>本轮无新增被证伪方向</li>")
        + "</ul></li><li>"
        + _esc(r["next_research_inputs"]["promotion_note"]) + "</li></ul>",
        "<h2>局限（先声明）</h2>",
        "<ul>" + "".join(f"<li>{_esc(l)}</li>" for l in r["limitations"])
        + "</ul>",
        "<footer>R7 C线 Phase 3 · HIST-EXP · EXPLORATORY · 不读取 sealed "
        "Holdout · 不宣称总回报/已验证 Alpha · 判定 append-only 可审计 · "
        "AI 输出永不成为可执行代码</footer>",
    ]
    return ("<!doctype html><meta charset='utf-8'><title>R7 C线 AI 研究"
            "闭环报告</title><style>" + _CSS + "</style>" + "".join(parts))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _dry_run(*, snapshot_dir: Path, output_dir: Path, registry_dir: Path,
             repo_root: Path, symbols: Sequence[str],
             ) -> int:
    """授权核对预览：只读历史 + 产出首轮 prompt 预览，不调 LLM、
    不花预算、不登记、不实验。"""
    ledger, exp_registry = _open_registries(registry_dir)
    history = load_research_history(
        experiments=exp_registry, hypotheses=ledger,
        supersession_path=registry_dir / SUPERSESSION_REGISTER_FILENAME)
    from trading_lab.research_agent.hypothesis_gen import (
        build_generation_prompt,
    )
    prompt = build_generation_prompt(history, universe=sorted(set(symbols)))
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "prompt_preview.json").write_text(
        json.dumps(prompt, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    (output_dir / "history_snapshot.json").write_text(
        json.dumps(history, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    print(f"[r7-ai] DRY_RUN — prompt_preview.json / history_snapshot.json "
          f"written to {output_dir}; no LLM call, no spend, no registration")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="R7 C线 AI research cycle — history → AI hypotheses "
                    "(<=6, via the DeepSeek gateway) → equal-basis WF "
                    "experiments → append-only registry → JSON+HTML report")
    ap.add_argument("--snapshot-dir", required=True,
                    help="research-window snapshot namespace root (equal "
                         "basis; real collected data)")
    ap.add_argument("--output-dir", required=True,
                    help="cycle output dir (report JSON+HTML + evidence/ "
                         "+ llm_calls.jsonl)")
    ap.add_argument("--registry-dir",
                    default=str(REPO_ROOT / "artifacts/evidence/r7/registry"),
                    help="append-only registry dir (hypotheses.jsonl + "
                         "experiments.jsonl)")
    ap.add_argument("--activation", default=None,
                    help="attested provider_activation YAML (required for "
                         "real LLM calls; budget + call cap come from it)")
    ap.add_argument("--symbols", default="SPY,QQQ",
                    help="universe symbols (DSL symbol allowlist)")
    ap.add_argument("--cap", type=int, default=AI_HYPOTHESIS_CAP_PER_ROUND,
                    help="per-round AI hypothesis budget (never above "
                         f"{AI_HYPOTHESIS_CAP_PER_ROUND})")
    ap.add_argument("--dry-run", action="store_true",
                    help="no LLM call: write prompt preview + history "
                         "snapshot for authorization review, then exit")
    args = ap.parse_args(argv)
    symbols = tuple(s.strip().upper()
                    for s in args.symbols.split(",") if s.strip())
    if args.dry_run:
        return _dry_run(snapshot_dir=Path(args.snapshot_dir),
                        output_dir=Path(args.output_dir),
                        registry_dir=Path(args.registry_dir),
                        repo_root=REPO_ROOT, symbols=symbols)
    try:
        run_ai_cycle(snapshot_dir=Path(args.snapshot_dir),
                     output_dir=Path(args.output_dir),
                     registry_dir=Path(args.registry_dir),
                     activation_path=args.activation, symbols=symbols,
                     cap=args.cap)
    except ActivationRefused as exc:
        print(f"[r7-ai] REFUSED: activation invalid — nothing sent: {exc}")
        return 2
    except (RuntimeError, ValueError) as exc:
        print(f"[r7-ai] REFUSED: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
