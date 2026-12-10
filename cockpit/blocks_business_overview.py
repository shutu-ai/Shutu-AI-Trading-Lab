"""Cockpit investor-overview block (R11 F2/F3 统一投资者驾驶舱) — the
seven investor questions answered from REAL artifacts at the top of the
existing cockpit page.

Same contract as every other cockpit block: verbatim artifact values,
declared derivations only, honest 数据缺失 / NOT_STARTED when a source is
missing — never placeholders, never a second dashboard. This block is a
READ-ONLY aggregate over slots that other blocks already render in
detail; section 7 links to those detail blocks (same-page anchors) and
to the R10 market-intelligence page (relative link, computed against the
output directory like the report index does).

The seven questions (F3):
  1. 系统在运行吗？   — R10 runtime heartbeat (phase / stream / health /
                        last tick + declared staleness rule) + the ops
                        chain's newest acceptance evidence.
  2. 市场什么状态？   — R10 fused view (view_latest.json market_read
                        verbatim + assessment/connection chips).
  3. 现在用哪些策略？ — daily chain decision (chosen_strategy) + the
                        shadow-book roster + the learning register's
                        latest inverse-vol weights.
  4. 今天交易了吗？   — daily chain action + reasons verbatim (PENDING
                        is a legal state, never success or failure).
  5. 赚钱了吗？       — per shadow book: latest equity/session verbatim
                        + cumulative return / max drawdown as the SAME
                        declared derivations the accounts block uses
                        (equity series over initial cash).
  6. AI 在学习吗？    — R6 learning register last change (updated_at /
                        last_version / degradation status) + R10
                        analysis freshness (last_analysis_at verbatim).
  7. 想看细节去哪？   — links: R10 intel page + the existing detail
                        blocks on this page.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

from discovery import mtime_iso, read_json
from metrics import equity_series, max_drawdown_pct, return_pct
from page import block_html, chip, details_html, esc, kv_rows, state_trio, \
    table, ul
from support import (NOT_STARTED, UNKNOWN, WAITING_DATA, action_chip,
                     heartbeat_verdict, learning_state, mtime_ts,
                     shadow_roster, slot, status_kind)

__all__ = ["build_business_overview"]

_QUESTION_IDS = ("q1-running", "q2-market", "q3-strategies", "q4-traded",
                 "q5-money", "q6-learning", "q7-links")

_MISSING = "数据缺失"


def _missing(reason: str) -> str:
    """An honest missing cell: the marker plus WHY it is missing."""
    return f"{chip(_MISSING, 'ns')} <span class='note'>{esc(reason)}</span>"


def _status_chip_ok(value: str | None, *, good: tuple[str, ...],
                    neutral: bool = False) -> str:
    if value is None:
        return chip(_MISSING, "ns")
    if neutral:
        return chip(value, "unk")
    return chip(value, "ok" if value in good else "warn")


def _html_anchor(anchor: str, label: str) -> str:
    return f"<a href='#{esc(anchor)}'>{esc(label)}</a>"


def _rel_link(target: Path, html_dir) -> str:
    base = Path(html_dir) if html_dir is not None \
        else Path(__file__).resolve().parent
    try:
        rel = os.path.relpath(Path(target).resolve(), base.resolve())
    except ValueError:  # different drive on Windows — fall back to the URI
        return Path(target).as_uri()
    return rel


# ---------------------------------------------------------------------------
# Q1 系统在运行吗？ — R10 heartbeat + ops chain newest acceptance
# ---------------------------------------------------------------------------


def _q1_running(src: dict) -> str:
    hb, st_hb = read_json(src.get("r10_heartbeat"))
    hb_ts = mtime_ts(src.get("r10_heartbeat"))
    verdict = heartbeat_verdict(hb_ts, dt.datetime.now(dt.timezone.utc).timestamp())
    verdict_chip = {"FRESH": chip("FRESH", "ok"),
                    "STALE": chip("STALE", "warn"),
                    NOT_STARTED: chip(NOT_STARTED, "ns")}[verdict]
    body = ("<p>" + verdict_chip
            + " <span class='note'>规则（声明式）：R10 heartbeat.json "
              "最新更新距今 &gt;48h 判 STALE；无文件判 NOT_STARTED。</span></p>")
    if st_hb == "OK" and isinstance(hb, dict):
        modules = hb.get("modules") or {}
        diag = modules.get("stream_diagnostics") or {}
        health = (diag.get("health") or {}).get("label")
        body += kv_rows([
            ("R10 运行时 phase", _status_chip_ok(
                str(hb.get("phase")) if hb.get("phase") is not None else None,
                good=(), neutral=True)),
            ("R10 最近心跳 tick", esc(str(hb.get("last_tick_utc")))),
            ("实时行情通道", _status_chip_ok(
                str(modules.get("stream")) if modules.get("stream") else None,
                good=("CONNECTED",))),
            ("实时数据健康", _status_chip_ok(
                str(health) if health else None,
                good=("HEALTHY", "EXPECTED_QUIET"))),
        ])
    else:
        body += _missing(
            "artifacts/r10_state/runtime/heartbeat.json 未发现"
            "（R10 运行时未在本检出运行，或其状态根不在本检出内）")
    acc, st_acc = read_json(src.get("acceptance_evidence"))
    if st_acc == "OK" and isinstance(acc, dict):
        status = str(acc.get("status") or UNKNOWN)
        run_dir = acc.get("run_dir")
        body += kv_rows([
            ("运行链最近验收", chip(status, "ok" if status == "COMPLETED"
                              else "warn")
             + f" · 目标会话 {esc(str(acc.get('target_session') or '—'))}"
             + f" · 目录 <span class='mono'>{esc(Path(run_dir).name if run_dir else '—')}</span>"),
            ("验收证据 mtime", esc(mtime_iso(src.get("acceptance_evidence"))
                                 or UNKNOWN)),
        ])
    else:
        body += _missing("未发现任何验收证据（runs/**/acceptance_evidence.json）"
                         "——夜间运行链尚无真实运行记录")
    return body


# ---------------------------------------------------------------------------
# Q2 市场什么状态？ — R10 fused view market_read
# ---------------------------------------------------------------------------


def _q2_market(src: dict) -> str:
    view, st_view = read_json(src.get("r10_view_latest"))
    if st_view != "OK" or not isinstance(view, dict):
        return _missing(
            "artifacts/r10_state/runtime/view_latest.json 未发现"
            "（R10 融合视图尚未生成）——不展示任何替代性市场判断")
    body = state_trio(exists=True, latest=None, success=None,
                      extra=chip(f"assessment {view.get('assessment_status')}",
                                 "ok" if view.get("assessment_status") == "PRESENT"
                                 else "warn")
                      + chip(f"实时连接 {view.get('connection')}",
                             "ok" if view.get("connection") == "CONNECTED"
                             else "warn"))
    read_text = str(view.get("market_read") or "").strip()
    if read_text:
        body += f"<p class='read'>{esc(read_text)}</p>"
    else:
        body += _missing("view_latest.json 存在但 market_read 为空——"
                         "本轮综合研判未产出文本（不虚构）")
    body += kv_rows([
        ("视图生成时刻", esc(str(view.get("generated_at")))),
        ("来源状态", " ".join(
            chip(f"{sid} {status}", "ok" if status == "REAL_TIME_OK" else "unk")
            for sid, status in sorted((view.get("source_status") or {}).items()))
         or _MISSING),
    ])
    return body


# ---------------------------------------------------------------------------
# Q3 现在用哪些策略？ — daily chain decision + shadow roster + weights
# ---------------------------------------------------------------------------


def _q3_strategies(src: dict) -> str:
    summary, st_sum = read_json(src["daily_summary"])
    record = (summary or {}).get("record") or {} if st_sum == "OK" else {}
    chosen = record.get("chosen_strategy")
    if st_sum != "OK":
        body = _missing("未发现任何运行 summary——日循环决策策略未知")
    elif not chosen:
        body = _missing("summary 未携带 chosen_strategy——不虚构策略名")
    else:
        decision = str(record.get("decision_status") or "NONE")
        body = kv_rows([
            ("日循环决策策略",
             f"<span class='mono'>{esc(str(chosen))}</span> "
             + chip(decision, status_kind(decision))),
        ])
    accounts, states, _st = shadow_roster(src)
    roster = sorted(set(accounts) | set(states))
    body += "<h3>影子账户组合（前向运行中的书）</h3>"
    body += ("<div class='chips'>"
             + ("".join(chip(name, "unk") for name in roster)
                if roster else chip("NOT_STARTED", "ns"))
             + "</div>")
    reg, st_reg = learning_state(src)
    body += "<h3>学习登记最新权重（R6 反 vol，versions.json 原文）</h3>"
    if st_reg != "OK" or reg is None:
        body += _missing("state/learning/versions.json 未发现——学习登记为空")
        return body
    versions = reg.get("versions") or []
    last_v = reg.get("last_version")
    last_rec = None
    for v in versions:
        if isinstance(v, dict) and v.get("version") == last_v:
            last_rec = v
            break
    weights = (last_rec or {}).get("weights") if last_rec else None
    if last_rec is None or not weights:
        body += _missing("登记存在但无 last_version 权重记录——不虚构权重")
    else:
        rows = [[f"<span class='mono'>{esc(k)}</span>", esc(str(w))]
                for k, w in sorted(weights.items())]
        body += table(["策略", "权重（原文）"], rows)
        body += (f"<p class='note'>版本 <span class='mono'>{esc(str(last_v))}</span>"
                 f" · train_end {esc(str(last_rec.get('train_end')))}"
                 f" · 登记更新 {esc(str(reg.get('updated_at')))}"
                 "（权重属登记内的策略名；与影子账户书名的对应关系见持续学习区块）</p>")
    return body


# ---------------------------------------------------------------------------
# Q4 今天交易了吗？为什么？ — daily action + reasons verbatim
# ---------------------------------------------------------------------------


def _q4_traded(src: dict) -> str:
    summary, st_sum = read_json(src["daily_summary"])
    if st_sum != "OK" or not isinstance(summary, dict):
        return _missing("未发现任何运行 summary（runs/daily_*/summary.json 或 "
                        "runs/production/daily_cycle_*/summary.json）——"
                        "最近一次日循环不可知")
    record = summary.get("record") or {}
    action = str(summary.get("action") or record.get("action") or UNKNOWN)
    body = kv_rows([
        ("最近日循环 action", action_chip(action)
         + f" · 会话 {esc(str(record.get('session_date') or '—'))}"
         + f" · asof {esc(str(summary.get('asof_utc') or '—'))}"),
        ("pending_open", esc(str(summary.get("pending_open")))),
    ])
    if action == "PENDING":
        body += ("<p class='note'><b>PENDING 是合法业务状态</b>：决策已记录，"
                 "等待后续交易时段开盘执行——既非成功也非失败。</p>")
    reasons = record.get("reasons") or []
    body += "<h3>为什么（原因原文）</h3>"
    body += ul([str(r) for r in reasons]) if reasons \
        else f"<p>{chip(_MISSING, 'ns')} summary 未携带 reasons 字段。</p>"
    adm = summary.get("data_admission") or {}
    if adm:
        body += ("<p class='note'>数据准入：research_admitted="
                 f"{esc(str(adm.get('research_admitted')))}；blockers: "
                 f"{esc(', '.join(str(b) for b in adm.get('admission_blockers') or []))}"
                 "（原文，不自行解除）。</p>")
    return body


# ---------------------------------------------------------------------------
# Q5 赚钱了吗？ — per shadow book, declared derivations
# ---------------------------------------------------------------------------


def _q5_money(src: dict) -> str:
    _accounts, states, st_shadow = shadow_roster(src)
    ev_note = ("state/shadow/<account>/daily_state.json（每账户持久账本）")
    if not states:
        return _missing(f"{ev_note} 未发现任何账户状态——前向影子组合尚无真实净值历史")
    rows = []
    for name in sorted(states):
        st, status = read_json(states.get(name))
        if status != "OK" or not isinstance(st, dict):
            rows.append([f"<span class='mono'>{esc(name)}</span>",
                         chip(_MISSING, "ns"),
                         esc(str(states.get(name))), "—", "—", "—"])
            continue
        points = equity_series(st)
        initial = (st.get("exec") or {}).get("initial_cash")
        ret = return_pct(points, initial)
        mdd = max_drawdown_pct(points)
        last_pt = points[-1] if points else None
        rows.append([
            f"<span class='mono'>{esc(name)}</span>",
            action_chip(last_pt["action"]) if last_pt else chip("NOT_STARTED", "ns"),
            esc(last_pt["session"]) if last_pt else "—",
            esc(last_pt["equity"]) if last_pt and last_pt["equity"] is not None else WAITING_DATA,
            (esc(ret) + "%") if ret is not None else "—",
            (esc(mdd) + "%") if mdd is not None else "—",
        ])
    body = table(["影子账户", "最近 action", "会话", "最新净值", "累计收益", "最大回撤"],
                 rows, numeric_from=3)
    body += ("<p class='note'>累计收益/最大回撤为<b>声明式推导</b>（与账户区块同口径）："
             "由各账户 completed_cycles 的真实净值序列计算"
             "（收益=最新净值/初始资金−1；回撤=峰谷最大跌幅；点数不足显示 —，绝不外推）。"
             "全部为 MOCK/SHADOW 模式产物，无任何真实资金。</p>")
    return body


# ---------------------------------------------------------------------------
# Q6 AI 在学习吗？ — R6 register last change + R10 analysis freshness
# ---------------------------------------------------------------------------


def _q6_learning(src: dict) -> str:
    reg, st_reg = learning_state(src)
    body = ""
    if st_reg == "OK" and isinstance(reg, dict):
        versions = reg.get("versions") or []
        deg = reg.get("degradation_last") or {}
        deg_status = str(deg.get("status")) if isinstance(deg, dict) else ""
        body += kv_rows([
            ("学习登记最近变化", f"<span class='mono'>{esc(str(reg.get('last_version')))}</span>"
             f" · 登记更新 {esc(str(reg.get('updated_at')))}"
             + " " + chip(f"退化评估 {deg_status}", status_kind(deg_status))
             if deg_status else ""),
            ("登记版本数", str(len(versions))),
        ])
        if isinstance(deg, dict) and deg.get("reasons"):
            body += ("<p class='note'>最近退化判定（原文）："
                     + esc("; ".join(str(r) for r in deg.get("reasons") or []))
                     + "</p>")
    else:
        body += _missing("state/learning/versions.json 未发现——"
                         "学习登记尚无真实版本")
    hb, st_hb = read_json(src.get("r10_heartbeat"))
    analysis = (hb or {}).get("modules", {}).get("analysis") \
        if st_hb == "OK" and isinstance(hb, dict) else None
    body += "<h3>R10 分析引擎新鲜度</h3>"
    if analysis:
        body += kv_rows([
            ("最近综合分析", esc(str(analysis.get("last_analysis_at")))
             + " " + chip(str(analysis.get("provenance")),
                          "ok" if analysis.get("provenance") == "REAL" else "unk")),
        ])
    else:
        body += _missing("heartbeat.json 未发现——R10 分析引擎新鲜度不可知")
    return body


# ---------------------------------------------------------------------------
# Q7 想看细节去哪？ — detail-page links
# ---------------------------------------------------------------------------

_ANCHORS = (
    ("run-status", "运行状态（最新日循环明细）"),
    ("accounts", "账户（主 + 影子净值曲线）"),
    ("learning", "持续学习（版本与权重演进）"),
    ("ai-research", "AI 自主研究（R7 轮次报告）"),
    ("heartbeat", "心跳与最后更新"),
    ("ops-quality", "生产运行质量（按时率/补跑/异常）"),
    ("alerts", "异常与告警"),
    ("data-quality", "行情与数据质量"),
)


def _q7_links(src: dict, html_dir) -> str:
    intel = src.get("r10_intel_html")
    if intel is not None and Path(intel).exists():
        rel = _rel_link(Path(intel), html_dir)
        body = (f"<p>{chip('R10 市场智能详情', 'ok')} "
                f"<a href='{esc(rel)}'>{esc(Path(intel).name)}</a>"
                "（综合研判 / 实时健康 / 宏观 / 基本面 / 来源轮询全量明细）</p>")
    else:
        body = _missing(
            "artifacts/r10_state/runtime/market_intel_real.html 未发现"
            "（R10 运行时页面尚未生成）——上表其余链接不受影响")
    body += "<h3>本页详情区块</h3>" + ul(
        [_html_anchor(a, label) for a, label in _ANCHORS])
    return body


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def build_business_overview(src: dict, html_dir=None) -> str:
    """The seven investor questions, one <h3> each, top of the page."""
    st_view = read_json(src.get("r10_view_latest"))[1]
    st_hb = read_json(src.get("r10_heartbeat"))[1]
    st_sum = read_json(src["daily_summary"])[1]
    ev = [
        slot(src.get("r10_heartbeat"), "artifacts/r10_state/runtime/heartbeat.json（未发现）"),
        slot(src.get("r10_view_latest"), "artifacts/r10_state/runtime/view_latest.json（未发现）"),
        slot(src.get("r10_assessment"), "artifacts/r10_state/runtime/assessment_latest.json（未发现）"),
        slot(src["daily_summary"], "runs/**/summary.json（未发现）"),
        slot(src["acceptance_evidence"], "runs/**/acceptance_evidence.json（未发现）"),
        slot(src["learning_versions"], "state/learning/versions.json（未发现）"),
        slot(src["shadow_accounts"], "runs/**/shadow/shadow_accounts.json（未发现）"),
        "state/shadow/<account>/daily_state.json（影子持久账本）",
    ]
    sections = [
        ("1. 系统在运行吗？", _q1_running(src)),
        ("2. 市场什么状态？", _q2_market(src)),
        ("3. 现在用哪些策略？", _q3_strategies(src)),
        ("4. 今天交易了吗？为什么？", _q4_traded(src)),
        ("5. 赚钱了吗？", _q5_money(src)),
        ("6. AI 在学习吗？", _q6_learning(src)),
        ("7. 想看细节去哪？", _q7_links(src, html_dir)),
    ]
    body = ""
    for i, (question, answer) in enumerate(sections):
        body += f"<h3 id='{esc(_QUESTION_IDS[i])}'>{esc(question)}</h3>{answer}"
    r10_ok = st_view == "OK" or st_hb == "OK"
    if st_sum == "OK" and r10_ok:
        label = "REAL"
    elif st_sum == "OK" or r10_ok:
        label = "PARTIAL"
    else:
        label = NOT_STARTED
    trio = state_trio(exists=(st_sum == "OK" or r10_ok), latest=None,
                      success=None)
    body = trio + body
    body += details_html(
        "技术细节：本区块与各详情区块的数据同源对照",
        "<p class='note'>本区块为只读聚合：第 1/2/6 问读 R10 运行时真实记录，"
        "第 3/4/5 问读日循环与影子账本真实产物；每项数值均来自上述证据路径，"
        "缺失即标注 数据缺失 与原因，绝不使用占位指标。</p>")
    return block_html("business-overview", "统一投资者总览（7 问）", label, ev, body)
