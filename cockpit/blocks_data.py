"""Cockpit data blocks — hero / run status / schedule / accounts /
competition / learning / AI research.

Split out of generate.py (file-size discipline). Every builder takes the
resolved source map and returns rendered <section> HTML; all values come
verbatim from artifacts or from the declared derivations in metrics.py.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from discovery import mtime_iso, read_json, read_jsonl, read_text
from freshness import (INCOMPLETE_MISSING_SUMMARY, STATUS_NEWER_RUN_INCOMPLETE,
                       data_freshness_status,
                       missing_sessions as calc_missing_sessions,
                       parse_calendar_holidays, run_completion_status)
from metrics import (budget_totals, equity_series, max_drawdown_pct,
                     normalize_schtasks_date, parse_provider_activation,
                     return_pct, verdict_distribution_rows, weight_deltas)
from page import (block_html, chip, details_html, esc, kpi_card, kv_rows,
                  state_trio, table, ul)
from support import (NOT_STARTED, UNKNOWN, WAITING_DATA, TRIGGER_MIN_GAP_DAYS,
                     action_chip, asof_date, budget, evaluate_trigger_rule,
                     exists_path, learning_state, latest_train_end,
                     shadow_roster, slot, status_kind)

__all__ = [
    "build_hero", "build_run_status", "build_schedule", "build_accounts",
    "build_competition", "build_learning", "build_ai_research",
]

def _version_source_chips(versions: list) -> str:
    """Replay vs real-forward version counts (2026-12-04 repair: the
    register mixes historical-replay research versions with genuinely
    forward-learned ones — the headline count must not blur them)."""
    n_replay = sum(1 for v in versions if isinstance(v, dict)
                   and v.get("source") == "historical_replay")
    n_forward = sum(1 for v in versions if isinstance(v, dict)
                    and v.get("source") == "forward_daily")
    return (chip(f"历史回放 {n_replay}", "unk")
            + chip(f"真实前向 {n_forward}", "ok" if n_forward else "ns"))


def build_hero(src: dict) -> str:
    summary, st_sum = read_json(src["daily_summary"])
    record = (summary or {}).get("record") or {} if st_sum == "OK" else {}
    accounts, states, _ = shadow_roster(src)
    totals, _, _ = budget(src)
    reg, st_reg = learning_state(src)
    snap, st_snap = read_json(src["schedule_snapshot"])

    main_equity = record.get("equity")
    main_label = str(record.get("account_id") or UNKNOWN)
    versions = (reg or {}).get("versions") or []
    last_v = (reg or {}).get("last_version")
    last_idx = None
    if last_v:
        for i, v in enumerate(versions):
            if isinstance(v, dict) and v.get("version") == last_v:
                last_idx = i + 1
                break

    spent = (totals or {}).get("actual_cost")
    cap = (totals or {}).get("cap_usd")
    committed = (totals or {}).get("committed")
    max_calls = (totals or {}).get("max_calls")

    next_run = None
    snap_status = ""
    if st_snap == "OK" and isinstance(snap, dict):
        snap_status = str(snap.get("status") or "")
        # a Disabled task never fires: the stored NextRunTime is stale —
        # readiness-gate honesty (never present it as a pending firing)
        if snap_status != "Disabled":
            next_run = snap.get("next_run_iso") \
                or normalize_schtasks_date(snap.get("next_run_time")) \
                or snap.get("next_run_time")

    decision = str(record.get("decision_status") or "NONE")
    first_shadow = sorted(set(accounts) | set(states))[0] if (accounts or states) else None
    first_equity = None
    if first_shadow:
        m_first = _account_metrics(states.get(first_shadow))
        if m_first["points"]:
            first_equity = m_first["points"][-1]["equity"]   # 同源：持久账本最新点
        else:
            first_equity = (accounts.get(first_shadow) or {}).get("equity")
    kpis = [
        kpi_card(f"主账户净值 · {main_label}",
                 str(main_equity) if main_equity is not None else NOT_STARTED,
                 sub=(f"decision {decision} · 截面 {record.get('session_date') or '—'}"),
                 kind="unk",
                 note="MOCK_ACCOUNT_ONLY — 绝非真实资金" if main_equity is not None else ""),
        kpi_card("影子账户净值（最新状态）",
                 str(first_equity) if first_equity is not None else NOT_STARTED,
                 sub=first_shadow or "等待前向数据",
                 kind="ok" if first_equity is not None else "ns"),
        kpi_card("DeepSeek 已用费用",
                 f"${spent} / ${cap}" if spent and cap else UNKNOWN,
                 sub=f"剩余 ${ (totals or {}).get('remaining') }" if (totals or {}).get("remaining") else "",
                 kind="ok" if spent is not None else "unk"),
        kpi_card("DeepSeek 调用次数",
                 f"{committed} / {max_calls}" if committed is not None and max_calls else UNKNOWN,
                 sub="budget.sqlite3（mode=ro 账本实况）" if committed is not None else "",
                 kind="ok" if committed is not None else "unk"),
        kpi_card("学习版本",
                 f"V{last_idx} {last_v}" if last_v else NOT_STARTED,
                 sub=f"train_end {(reg or {}).get('last_train_end')}" if reg else "",
                 kind="ok" if last_v else "ns"),
        kpi_card("下次计划运行",
                 ("已禁用（不会触发）" if snap_status == "Disabled"
                  else next_run or UNKNOWN),
                 sub=("调度已停用——等待操作者重新启用审批"
                      if snap_status == "Disabled"
                      else "schtasks 快照（本地时区）" if next_run
                      else "快照缺失——见调度区"),
                 kind=("warn" if snap_status == "Disabled"
                       else "ok" if next_run else "unk")),
    ]
    body = '<div class="kpi-row">' + "".join(kpis) + "</div>"
    ev = [
        slot(src["daily_summary"], "runs/daily_*/summary.json（未发现运行目录）"),
        slot(src["shadow_accounts"], "runs/forward_run_*/daily_cycle/shadow/shadow_accounts.json（未发现）"),
        slot(src["budget_sqlite"], "state/llm/budget.sqlite3"),
        slot(src["provider_activation"], "secrets/provider_activation.yaml"),
        slot(src["learning_versions"], "state/learning/versions.json"),
        slot(src["schedule_snapshot"], "cockpit/schedule_snapshot.json（refresh.ps1 写入）"),
    ]
    ok = (st_sum == "OK" and accounts and totals is not None
          and st_reg == "OK" and next_run)
    return block_html("hero", "关键运营指标", "REAL" if ok else "PARTIAL", ev, body)


# ---------------------------------------------------------------------------
# Block: run status (three-state)
# ---------------------------------------------------------------------------


def build_run_status(src: dict) -> str:
    run_dir = src["daily_run_dir"]
    summary, st_sum = read_json(src["daily_summary"])
    acc_ev, st_acc = read_json(src["acceptance_evidence"])
    ev = [
        slot(src["daily_summary"], "runs/daily_*/summary.json 或 runs/forward_run_*/daily_cycle/summary.json（未发现）"),
        slot(src["acceptance_evidence"], "runs/forward_run_*/acceptance_evidence.json（未发现）"),
        slot(src["cycles_jsonl"], "runs/forward_run_*/daily_cycle/cycles.jsonl（未发现）"),
    ]
    if st_sum != "OK" or not isinstance(summary, dict):
        body = ("<p>" + chip(NOT_STARTED, "ns")
                + " 未发现任何 daily_* / forward_run_* 运行目录带 summary.json"
                "（目录轮转后本区永远跟随最新运行；缺失即如实标注）。"
                f"读取状态：{esc(st_sum)}。</p>")
        return block_html("run-status", "运行状态", NOT_STARTED, ev, body)

    record = summary.get("record") or {}
    action = str(summary.get("action") or record.get("action") or UNKNOWN)
    incomplete = src.get("newer_incomplete_runs") or []
    latest_discovered = src.get("latest_discovered_run")
    displayed_name = Path(run_dir).name if run_dir is not None else None
    # LATEST is now a JUDGEMENT, not a tautology (2026-12-04 repair): the
    # displayed run is the newest only when no newer run-shaped directory
    # exists without its summary yet — a fresher run that has not reported
    # means the displayed data is NOT the latest business data, and the
    # chip must say so (dim), with the six freshness fields spelling out
    # discovered-vs-complete-vs-displayed independently.
    latest = not incomplete
    exists = True  # summary read OK above
    success = action in ("EXECUTED", "COMPLETED", "NO_TRADE")

    # the acceptance chip states the REAL acceptance status — a PARTIAL
    # run must never wear the green COMPLETED chip (the page must not
    # contradict its own top alert)
    acc_status = str((acc_ev or {}).get("status") or "") \
        if st_acc == "OK" and isinstance(acc_ev, dict) else ""
    if acc_status == "COMPLETED":
        acc_chip = chip("流程完成（acceptance COMPLETED）", "ok")
    elif acc_status:
        acc_chip = chip(f"acceptance {acc_status}", "warn")
    else:
        acc_chip = ""

    body = state_trio(exists=exists, latest=latest, success=None if not success else True,
                      extra=action_chip(action) + acc_chip)
    if action == "PENDING":
        body += ("<p class='note'><b>PENDING 是合法业务状态</b>：决策已记录、"
                 "按规则等待下一个交易时段开盘执行（PENDING_NEXT_SESSION_OPEN），"
                 "既不标为成功也不标为失败。</p>")

    # -- freshness fields (independent, verbatim/derived) ----------------
    # latest_run_completion_status describes the LATEST DISCOVERED run:
    # the newest run-shaped directory either carries its summary (and IS
    # what's displayed) or has not reported (something fresher exists).
    displayed_is_discovered = (displayed_name is not None
                               and displayed_name == latest_discovered)
    completion = run_completion_status(bool(displayed_is_discovered))
    last_session_raw = (record.get("session_date")
                        or (summary.get("data_admission") or {})
                        .get("last_snapshot_session"))
    try:
        last_session = (dt.date.fromisoformat(str(last_session_raw))
                        if last_session_raw else None)
    except ValueError:
        last_session = None
    asof_day = None
    if last_session is None:
        asof_day = asof_date(summary if st_sum == "OK" else None)
        last_session = asof_day
    cal_text, _st_cal = read_text(src.get("calendar_config"))
    holidays = parse_calendar_holidays(cal_text)
    missing = calc_missing_sessions(last_session,
                                    dt.datetime.now(dt.timezone.utc).date(),
                                    holidays)
    fresh_status = data_freshness_status(
        displayed=displayed_name, latest_discovered=latest_discovered,
        missing=missing)

    body += kv_rows([
        ("displayed_run（本页显示）", f"<span class='mono'>{esc(displayed_name)}</span>"),
        ("latest_discovered_run（最新发现）", f"<span class='mono'>{esc(latest_discovered) if latest_discovered else NOT_STARTED}</span>"),
        ("latest_complete_run（最新完整）", f"<span class='mono'>{esc(displayed_name) if displayed_name else NOT_STARTED}</span>"),
        ("latest_run_completion_status", chip(completion, "ok" if completion == "COMPLETE" else "warn")),
        ("data_freshness_status", chip(fresh_status, "ok" if fresh_status == "CURRENT" else "warn")),
        ("missing_sessions", f"<span class='mono'>{esc(', '.join(str(m) for m in missing))}</span>"
         if missing else chip("NONE", "ok")),
        ("数据时间（summary mtime）", f"<span class='mono'>{esc(mtime_iso(src.get('daily_summary')) or UNKNOWN)}</span>"),
    ])
    if latest is False:
        body += ("<p class='note'>" + chip("非最新", "dim")
                 + " 存在更新的运行目录尚未产出 summary.json —— 本页显示的"
                 "数据<b>不是最新业务数据</b>（最新发现的目录可能仍在运行或"
                 "已中断；绝不把旧快照冒充为最新）。</p>")

    body += kv_rows([
        ("运行目录（最新发现）", f"<span class='mono'>{esc(Path(run_dir).name)}</span>"),
        ("cycle_id", f"<span class='mono'>{esc(record.get('cycle_id'))}</span>"),
        ("cycle_number / session", f"{esc(record.get('cycle_number'))} / {esc(record.get('session_date') or record.get('asof_date'))}"),
        ("asof_utc", summary.get("asof_utc")),
        ("decision_status", chip(str(record.get("decision_status") or "NONE"), status_kind(str(record.get("decision_status") or "NONE")))),
        ("info_status", str(record.get("info_status"))),
        ("pending_open", str(summary.get("pending_open"))),
        ("idempotent_replay", str(summary.get("idempotent_replay"))),
        ("workflow_version", summary.get("workflow_version")),
        ("chosen_strategy", str(record.get("chosen_strategy"))),
    ])

    reasons = record.get("reasons") or []
    if incomplete:
        body += (f"<p class='note'>{chip('NOTE', 'warn')} 发现更新的运行目录但尚无 summary.json"
                 f"（本页显示的是 {esc(Path(run_dir).name)}）: "
                 f"<span class='mono'>{esc(', '.join(incomplete))}</span></p>")

    details = ""
    if reasons:
        details += "<h3>阻断/等待原因（原文）</h3>" + ul([str(r) for r in reasons])
    if st_acc == "OK" and isinstance(acc_ev, dict):
        acc_rows = [[esc(k), esc(str(v))] for k, v in sorted(acc_ev.items())]
        details += "<h3>验收证据（acceptance_evidence.json 原文键值）</h3>" + \
            table(["字段", "值"], acc_rows)
    honesty = summary.get("honesty_labels") or {}
    if honesty:
        details += "<h3>诚实性标注（原文）</h3>" + table(
            ["label", "value"], [[esc(k), esc(str(v))] for k, v in sorted(honesty.items())])
    cyc, st_cyc = read_jsonl(src["cycles_jsonl"])
    if st_cyc == "OK" and cyc:
        details += f"<h3>cycles.jsonl（{len(cyc)} 条，原文）</h3>"
        details += details_html("展开逐周期原始记录",
                                "<pre class='mono'>" + esc(json.dumps(cyc, ensure_ascii=False, indent=1)) + "</pre>")
    if details:
        body += details_html("技术细节：原因原文 / 验收证据 / 诚实性标注 / 周期原始记录", details)
    label = "REAL"
    return block_html("run-status", "运行状态", label, ev, body)


# ---------------------------------------------------------------------------
# Block: scheduling
# ---------------------------------------------------------------------------


def build_schedule(src: dict) -> str:
    snap, st_snap = read_json(src["schedule_snapshot"])
    pkg, st_pkg = read_text(src["scheduling_package"])
    ev = [
        slot(src["schedule_snapshot"], "cockpit/schedule_snapshot.json（refresh.ps1 经 schtasks/Get-ScheduledTask 写入；缺失=未查询）"),
        slot(src["scheduling_package"], "state/AUTH-C_scheduling_package.md（未发现）"),
    ]
    body = ""
    installed = st_snap == "OK" and isinstance(snap, dict) and snap.get("task_name")
    disabled = installed and str(snap.get("status")) == "Disabled"
    next_run_raw = None
    if installed:
        # a Disabled task never fires: mark the stored NextRunTime inert
        # instead of presenting a stale instant as a pending firing
        next_run_raw = None if disabled else snap.get("next_run_time")
        next_iso = None if disabled else normalize_schtasks_date(next_run_raw)
        body += state_trio(exists=True, latest=None, success=None,
                           extra=chip(f"INSTALLED {snap.get('task_name')}", "ok")
                           + chip(f"状态 {snap.get('status')}", status_kind(str(snap.get('status')))))
        body += kv_rows([
            ("Next Run（schtasks 原值）",
             "N/A（已禁用——不会触发）" if disabled else esc(next_run_raw)),
            ("Next Run（ISO 复述）",
             "N/A（已禁用）" if disabled
             else (esc(next_iso) if next_iso else UNKNOWN)),
            ("任务状态", chip(str(snap.get("status")), status_kind(str(snap.get("status"))))),
            ("Last Run（最近触发）", esc(str(snap.get("last_run_time")) or "—")),
            ("Last Result（退出码，原值）", esc(str(snap.get("last_result")) or "—")),
            ("TaskToRun", f"<span class='mono'>{esc(snap.get('task_to_run'))}</span>"),
            ("查询时间（UTC）", f"<span class='mono'>{esc(snap.get('query_utc'))}</span>"),
            ("查询来源", str(snap.get("query_source"))),
        ])
        # declared exit-code vocabulary (run_production.ps1 §4 contract) —
        # always disclosed as a whole, so an unmapped verbatim value still
        # sits next to the contract it is judged against
        last_result_raw = str(snap.get("last_result") or "")
        result_map = {"0": "COMPLETED 或 NO_OP（目标在未来）",
                      "5": "BLOCKED", "6": "ABORTED", "7": "PARTIAL"}
        mapped = result_map.get(last_result_raw, "不在契约词表内（原值如实显示）")
        body += ("<p class='note'>Last Result 映射（声明式，源自 "
                 "run_production.ps1 退出码契约）：0=COMPLETED 或 NO_OP"
                 "（目标在未来）· 5=BLOCKED · 6=ABORTED · 7=PARTIAL；"
                 f"本次 <span class='mono'>{esc(last_result_raw or '—')}</span>"
                 f" → {esc(mapped)}。</p>")
        # snapshot provenance (truthful): the nightly chain regenerates the
        # PAGE but does NOT re-query the scheduler — this snapshot only
        # refreshes when someone runs cockpit/refresh.ps1; query_utc is
        # its actual query instant.
        body += ("<p class='note'>快照来源（如实）：本快照由"
                 " <span class='mono'>cockpit/refresh.ps1</span> 查询本机任务后写入"
                 "（query_utc 即查询时刻）；夜间生产链只重生成页面，"
                 "<b>不重查调度</b>——上表 Last Run/Result 以 query_utc 时点的"
                 "查询为准，可能晚于最新一次运行。</p>")
        # run identity + unattended-relevant settings (2026-12-04 repair):
        # verbatim scheduler metadata — the P0-4 verification facts. An
        # InteractiveToken principal means the task runs ONLY while the
        # registering user is logged on (locked is fine, logged-out is
        # not); StartWhenAvailable means sleep/reboot-missed windows fire
        # when the machine returns.
        identity_fields = [k for k in
                           ("principal_id", "logon_type", "run_level",
                            "start_when_available", "execution_time_limit",
                            "multiple_instances", "trigger_type",
                            "trigger_start") if k in snap]
        if identity_fields:
            labels = {"principal_id": "运行身份 SID", "logon_type": "登录类型",
                      "run_level": "运行级别",
                      "start_when_available": "错窗补跑 StartWhenAvailable",
                      "execution_time_limit": "执行时限",
                      "multiple_instances": "并发策略",
                      "trigger_type": "触发器类型",
                      "trigger_start": "触发器 StartBoundary"}
            body += "<h3>运行身份与无人值守相关设置（任务 XML 元数据）</h3>"
            body += kv_rows([
                (labels.get(k, k), f"<span class='mono'>{esc(str(snap.get(k)))}</span>")
                for k in identity_fields])
            # pwsh renders the CIM enum as "Interactive"; WinPS 5.1 as
            # "InteractiveToken" — same scheduler fact, edition-dependent
            # spelling. The unattended disclosure must not depend on which
            # edition wrote the snapshot.
            if str(snap.get("logon_type")) in ("InteractiveToken", "Interactive"):
                body += ("<p class='note'>InteractiveToken：任务仅在注册用户"
                         "处于登录状态时运行（锁定屏幕可、注销不可）——无人值守"
                         "需保持登录，注销夜的触发将不执行（如实披露）。</p>")
        body += ("<p class='note'>时区换算（摘自 AUTH-C 包，非本页推算）："
                 "06:30 EET(UTC+2 冬令时) = 04:30 UTC；夏令时切换由 Windows 系统时区机制处理。</p>")
    else:
        body += (f"<p>{chip(UNKNOWN, 'unk')} 调度快照缺失（{esc(st_snap)}）—"
                 " 运行 <span class='mono'>pwsh -File cockpit/refresh.ps1</span> 重新查询；"
                 "本页不虚构安装状态。</p>")

    details = ""
    if st_pkg == "OK" and pkg:
        # 事实段：逐段原文进入详情区（§2 安装命令 + §11 停用恢复 + 末尾补采说明）
        keep_keys = ("schtasks /Create", "schtasks /Change", "schtasks /Delete",
                     "补采与额度确认", "## 11", "## 12")
        lines = pkg.splitlines()
        picked: list[str] = []
        for i, ln in enumerate(lines):
            if any(k in ln for k in keep_keys):
                picked.extend(lines[i:i + 12])
        details += "<h3>AUTH-C 调度审批包（事实段原文摘录）</h3>"
        details += "<pre class='mono'>" + esc("\n".join(picked[:60])) + "</pre>"
        details += f"<p class='note'>完整文件: <span class='mono'>{esc(str(src['scheduling_package']))}</span></p>"
    if installed and isinstance(snap, dict):
        extra_fields = {k: v for k, v in sorted(snap.items())
                        if k not in ("task_name", "next_run_time", "status",
                                     "task_to_run", "query_utc", "query_source")}
        if extra_fields:
            details += "<h3>快照其余字段（原文）</h3>" + table(
                ["字段", "值"], [[esc(k), esc(str(v))] for k, v in extra_fields.items()])
    if details:
        body += details_html("技术细节：AUTH-C 包事实段 + 调度快照原始字段", details)
    label = "REAL" if installed else UNKNOWN
    return block_html("schedule", "调度（无人值守）", label, ev, body)


# ---------------------------------------------------------------------------
# Block: accounts (main + shadow roster, equity chart)
# ---------------------------------------------------------------------------


def _account_metrics(state_path) -> dict:
    st, status = read_json(state_path)
    out: dict = {"points": [], "mdd": None, "ret": None, "fills": 0,
                 "status": status, "state": st if isinstance(st, dict) else None,
                 "initial_cash": None}
    if status != "OK" or not isinstance(st, dict):
        return out
    points = equity_series(st)
    out["points"] = points
    out["mdd"] = max_drawdown_pct(points)
    out["initial_cash"] = (st.get("exec") or {}).get("initial_cash")
    out["ret"] = return_pct(points, out["initial_cash"])
    out["fills"] = len((st.get("exec") or {}).get("fill_log") or [])
    out["pending"] = len(st.get("pending") or [])
    out["halted"] = st.get("halted")
    return out


def build_accounts(src: dict, charts: dict | None = None) -> str:
    accounts, states, st_shadow = shadow_roster(src)
    summary, st_sum = read_json(src["daily_summary"])
    record = (summary or {}).get("record") or {} if st_sum == "OK" else {}
    ev = [
        slot(src["shadow_accounts"], "runs/forward_run_*/daily_cycle/shadow/shadow_accounts.json（未发现）"),
        "state/shadow/<account>/daily_state.json（每账户持久状态，存在几个列几个）",
        slot(src["daily_summary"], "runs/daily_*/summary.json（主账户）"),
    ]
    if st_shadow != "OK" and not states:
        body = (f"<p>{chip(NOT_STARTED, 'ns')} shadow_accounts.json 不存在且"
                " state/shadow/ 下无账户状态 — 多策略影子前向账户尚无真实产物。</p>")
        return block_html("accounts", "账户（主 + 影子）", NOT_STARTED, ev, body)

    asof = None
    if st_shadow == "OK" and isinstance(src.get("shadow_accounts"), Path):
        snap, _ = read_json(src["shadow_accounts"])
        asof = (snap or {}).get("asof_utc") if isinstance(snap, dict) else None

    roster = sorted(set(accounts) | set(states))
    rows = []
    curves = []
    for name in roster:
        snap_acct = accounts.get(name) or {}
        m = _account_metrics(states.get(name))
        # ONE source per row (review 2026-12-07 I-6): the persistent
        # book's latest completed point when it exists — action, equity
        # and session from the same stamp, so the return/mdd columns
        # (also state-derived) describe the same instant; the forward-run
        # snapshot is only the fallback when no persistent state exists.
        last_pt = m["points"][-1] if m["points"] else None
        last_cycle = (m["state"].get("completed_cycles") or [{}])[-1] \
            if m["state"] else {}
        if last_pt is not None:
            action = last_cycle.get("action") or snap_acct.get("action")
            equity = last_pt["equity"]
            session = last_pt["session"]
        else:
            action = snap_acct.get("action")
            if action is None and m["state"] is not None:
                last = (m["state"].get("completed_cycles") or [{}])[-1] \
                    if m["state"].get("completed_cycles") else None
                action = last.get("action") if last else None
            equity = snap_acct.get("equity")
            if equity is None and m["points"]:
                equity = m["points"][-1]["equity"]
            session = snap_acct.get("session") or (
                m["points"][-1]["session"] if m["points"] else None)
        rows.append([
            f"<span class='mono'>{esc(name)}</span>",
            action_chip(action) if action else chip(NOT_STARTED, "ns"),
            esc(session) if session else "—",
            esc(equity) if equity is not None else WAITING_DATA,
            esc(m["ret"]) + "%" if m["ret"] is not None else "—",
            esc(m["mdd"]) + "%" if m["mdd"] is not None else "—",
            str(m["fills"]),
            ("✓" if snap_acct.get("ledger_ok") else "✗") if snap_acct else "—",
        ])
        if m["points"]:
            curves.append({
                "account": name,
                "initial_cash": str(m["initial_cash"]),
                "points": [{"session": p["session"], "equity": p["equity"]}
                           for p in m["points"] if p["equity"] is not None],
            })
    if charts is not None:
        charts["shadow_equity"] = curves

    started = [r for r in roster if r in accounts or r in states]
    # mode boundary chips (2026-12-04 repair: MOCK / SHADOW / PAPER / LIVE
    # are distinct execution modes — the page names them explicitly; LIVE
    # is prohibited by the standing operator authorization, PAPER is not
    # deployed)
    body = ("<div class='chips'>"
            + chip("主账户 MOCK · FAKE_BROKER", "ns")
            + chip("影子账户 SHADOW", "unk")
            + chip("PAPER 未部署", "ns")
            + chip("LIVE 禁止 PROHIBITED", "warn")
            + "</div>"
            + "<p class='note'>执行模式边界（固定，贯穿所有账户）：本页一切"
              "净值/成交均为 MOCK（FakeBroker）或 SHADOW（前向影子）模式产物；"
              "无任何真实券商订单路径。</p>")
    # §6 (2026-12-07): ONE declared time cross-section — the main
    # account's numbers (equity / returns / positions / cash) are all
    # pinned to the latest cycle summary's own stamp, shown here; shadow
    # rows carry their own per-account session column (may legitimately
    # lag during catch-up) and are never mixed into the main stamp.
    cut = ((record.get("data") or {}).get("data_cut_utc") or {}) \
        if isinstance(record.get("data"), dict) else {}
    body += kv_rows([
        ("统一时间截面（主账户）",
         f"session {esc(str(record.get('session_date') or '—'))} · "
         f"决策 asof {esc(str(record.get('asof_utc') or '—'))} · "
         f"行情截位 {esc(str(cut.get('SPY') or cut.get('QQQ') or '—'))}"),
    ])
    body += ("<p class='note'>主账户的净值/收益/持仓/现金全部取自上述同一份"
             "运行 summary（单一时间截面，不混用文件 mtime）；影子账户每行以"
             "各自<b>持久账本的最新完成点</b>为唯一来源（action/净值/会话/收益"
             "同源同刻），前向快照仅在无持久状态时作回退，二者不混排。</p>")
    body += state_trio(exists=bool(accounts or states), latest=st_shadow == "OK",
                      success=None, extra=chip(f"快照 asof {asof}", "unk") if asof else "")
    body += kv_rows([
        ("主账户（日循环 MOCK）", f"<span class='mono'>{esc(str(record.get('account_id')))}</span>"
         f" · equity {esc(str(record.get('equity')))} · {action_chip(record.get('action'))}"),
        ("影子快照来源", f"<span class='mono'>{esc(Path(src['shadow_accounts']).parent.parent.parent.name if src['shadow_accounts'] else '—')}</span>"),
        ("账户数", f"{len(roster)}（快照 {len(accounts)} + 持久状态 {len(states)}，去重并集）"),
    ])
    body += table(["账户", "action", "session", "equity", "收益", "最大回撤",
                   "成交笔数", "ledger_ok"], rows, numeric_from=3)
    body += ("<div id='chart-equity' class='chart'>"
             "<div class='chart-note'>净值曲线（仅真实已完成周期点；需本地 echarts.min.js）</div></div>")
    body += ("<p class='note'>收益/最大回撤为<b>声明式推导</b>：由各账户"
             " completed_cycles 的真实净值序列计算（收益=最新净值/初始资金−1；"
             "回撤=峰谷最大跌幅；净值点不足 2 个时显示 —，绝不外推）。"
             f"当前有净值序列的账户 {len(curves)} 个；有快照或状态的账户 {len(started)} 个。</p>")

    details = ""
    for name in roster:
        m = _account_metrics(states.get(name))
        if m["state"] is None and name not in accounts:
            continue
        acct = accounts.get(name) or {}
        seg = kv_rows([
            ("快照 action / decision", f"{action_chip(acct.get('action'))} {esc(acct.get('decision_status'))}"),
            ("cash / equity", f"{esc(acct.get('cash'))} / {esc(acct.get('equity'))}"),
            ("positions", json.dumps(acct.get("positions") or {}, ensure_ascii=False, sort_keys=True)),
            ("已完成周期", str(len(m["points"]))),
            ("pending", str(m.get("pending", "—"))),
            ("halted", str(m.get("halted"))),
            ("净值序列", " → ".join(f"{p['session']}:{p['equity']}" for p in m["points"]) or "—"),
        ])
        reasons = acct.get("reasons") or []
        if reasons:
            seg += "<p class='note'>原因（原文）:</p>" + ul([str(r) for r in reasons])
        details += details_html(f"{name} 详情", seg)
    body += details_html("技术细节：每账户原始字段与净值序列", details)
    return block_html("accounts", "账户（主 + 影子）", "REAL", ev, body)


# ---------------------------------------------------------------------------
# Block: strategy competition (research window, labelled non-forward)
# ---------------------------------------------------------------------------


def build_competition(src: dict) -> str:
    rep, st = read_json(src["competition_report"])
    ev = [slot(src["competition_report"],
                "runs/*_competition_*/competition_report.json（未发现）")]
    if st != "OK" or not isinstance(rep, dict):
        body = f"<p>{WAITING_DATA}：competition_report 不可用（{esc(st)}）。</p>"
        return block_html("competition", "策略竞争排名（研究窗口）", UNKNOWN, ev, body)
    rank_rows = [
        [str(i), f"<span class='mono'>{esc(str(r.get('id')))}</span>", str(r.get("ret")),
         str(r.get("mdd")), str(r.get("sharpe")), str(r.get("turn")), str(r.get("util"))]
        for i, r in enumerate(rep.get("ranking") or [], start=1)
    ]
    body = state_trio(exists=True, latest=None, success=None,
                      extra=chip("研究窗口回放（非前向、非收益承诺）", "warn"))
    body += kv_rows([
        ("study_id", rep.get("study_id")),
        ("universe", json.dumps(rep.get("universe") or {}, ensure_ascii=False)),
    ])
    body += table(["rank", "strategy", "ret%", "mdd%", "sharpe", "turn", "util%"],
                  rank_rows, numeric_from=2)
    details = ""
    abl = rep.get("ablation") or {}
    if abl:
        details += "<h3>消融（routing 增量，原文）</h3>" + kv_rows([
            ("question", abl.get("question")),
            ("verdict", chip(str(abl.get("verdict")), "warn")),
            ("best_fixed", abl.get("best_fixed")),
            ("best_fixed_ret", str(abl.get("best_fixed_ret"))),
            ("candidate_ret", str(abl.get("candidate_ret"))),
            ("routing_increment_pp", str(abl.get("routing_increment_pp"))),
        ])
    wf = rep.get("walk_forward") or {}
    if wf:
        details += "<h3>Walk-forward</h3>" + kv_rows([
            ("trials", str(wf.get("trials"))),
            ("folds", str(len(wf.get("folds") or []))),
            ("fold params", " / ".join(sorted({str(f.get("params")) for f in wf.get("folds") or []}))),
        ])
    limits = rep.get("limitations") or []
    if limits:
        details += "<h3>局限性（原文）</h3>" + ul([str(x) for x in limits])
    if details:
        body += details_html("技术细节：消融 / walk-forward / 局限性原文", details)
    return block_html("competition", "策略竞争排名（研究窗口）", "REAL", ev, body)


# ---------------------------------------------------------------------------
# Block: learning (versions, trigger, degradation, weights chart)
# ---------------------------------------------------------------------------


def build_learning(src: dict, charts: dict | None = None) -> str:
    reg, st_reg = learning_state(src)
    deg, st_deg = read_json(src["degradation_daily"])
    summary, st_sum = read_json(src["daily_summary"])
    ev = [
        slot(src["learning_versions"], "state/learning/versions.json（未发现）"),
        slot(src["degradation_daily"], "state/learning/degradation_daily.json（未发现）"),
        "src/trading_lab/strategy_learning/trigger.py（preregistered 规则，只读引用）",
    ]
    body = ""
    versions = (reg or {}).get("versions") or []
    last_v = (reg or {}).get("last_version")
    last_idx = None
    prev_v = None
    prev_idx = None
    if last_v:
        for i, v in enumerate(versions):
            if isinstance(v, dict) and v.get("version") == last_v:
                last_idx = i + 1
                prev_idx = i
                break
    if prev_idx is not None and prev_idx > 0:
        pv = versions[prev_idx - 1]
        prev_v = pv if isinstance(pv, dict) else None
    last_rec = versions[prev_idx] if prev_idx is not None and versions and prev_idx < len(versions) else None

    if st_reg != "OK" or reg is None:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} 学习登记 versions.json 不存在（{esc(st_reg)}）—"
                 "日学习流程尚未产出真实登记。</p>")
        return block_html("learning", "持续学习", NOT_STARTED, ev, body)

    body = state_trio(exists=True, latest=True, success=None,
                      extra=chip(f"登记 {len(versions)} 个版本", "ok")
                      + _version_source_chips(versions))
    body += kv_rows([
        ("最新版本", f"<span>V{last_idx}</span> <span class='mono'>{esc(last_v)}</span>"
         f"（source {esc(str((last_rec or {}).get('source')))} · train_end {esc(str((last_rec or {}).get('train_end')))}"
         f" · data_cutoff {esc(str((last_rec or {}).get('data_cutoff')))} · applied_days {esc(str((last_rec or {}).get('applied_days')))}）"),
        ("登记 updated_at", f"<span class='mono'>{esc(str((reg or {}).get('updated_at')))}</span>"),
        ("learning_method / schema", f"{esc(str((reg or {}).get('learning_method')))} / {esc(str((reg or {}).get('schema')))}"),
    ])

    # V(prev) -> V(last) weight changes (all three move — real deltas)
    if last_rec is not None and prev_v is not None:
        deltas = weight_deltas(prev_v.get("weights"), last_rec.get("weights"))
        delta_rows = [[f"<span class='mono'>{esc(d['strategy'])}</span>",
                       esc(d["prev"]), esc(d["cur"]),
                       chip(("+" + d["delta"]) if d["delta"] and not d["delta"].startswith("-") else (d["delta"] or "—"),
                            "ok" if d["delta"] else "unk")]
                      for d in deltas]
        body += "<h3>权重演进（上一版本 → 最新版本，全部真实差值）</h3>"
        body += kv_rows([
            ("版本对", f"<span>V{prev_idx}</span> <span class='mono'>{esc((prev_v or {}).get('version'))}</span>"
             f" → V{last_idx} <span class='mono'>{esc(last_v)}</span>"),
        ])
        body += table(["strategy", "prev", "cur", "Δ"], delta_rows, numeric_from=1)

    # weight evolution over ALL real versions (chart payload, verbatim strings)
    if charts is not None and versions:
        series: dict[str, list] = {}
        stamps = []
        for v in versions:
            if not isinstance(v, dict):
                continue
            stamps.append(f"{v.get('train_end')}·{str(v.get('version'))[:6]}")
            for k, w in sorted((v.get("weights") or {}).items()):
                series.setdefault(k, []).append(w)
        charts["learning_weights"] = {"stamps": stamps, "series": series,
                                      "n_versions": len(stamps)}

    # trigger results: 12-01 real outcome (register update) + newest-asof rule re-check
    body += "<h3>学习触发（月度批次规则）</h3>"
    created_at = {}
    for v in versions:
        if isinstance(v, dict) and v.get("created_at"):
            created_at[str(v["created_at"])] = created_at.get(str(v["created_at"]), 0) + 1
    if created_at:
        newest_batch = max(created_at)
        body += ("<p>" + chip("最近一次触发：DUE → NEW_VERSIONS", "ok")
                 + f" 登记 {created_at[newest_batch]} 个版本 created_at="
                 f"<span class='mono'>{esc(newest_batch)}</span>"
                 "（登记即时更新即 DUE 路径的真实落盘证据；NOT_DUE 路径按设计不写任何状态）。</p>")
    last_end = latest_train_end(reg)
    asof = asof_date(summary if st_sum == "OK" else None)
    if asof is not None and last_end is not None:
        sim = evaluate_trigger_rule(asof, last_end)
        body += (f"<p class='note'>推演（规则复算，未落任何状态）：以最新运行 asof "
                 f"{esc(asof.isoformat())} 对最新 train_end {esc(last_end.isoformat())} 评估 → "
                 f"<b>{esc(sim['verdict'])}</b>（{esc(sim['reason'])}）。</p>")

    # degradation: verbatim (register field + daily file when present)
    body += "<h3>退化评估</h3>"
    last_deg = (reg or {}).get("degradation_last")
    if isinstance(last_deg, dict) and last_deg:
        status = str(last_deg.get("status"))
        details_kv = json.dumps(last_deg.get("details") or {}, ensure_ascii=False, sort_keys=True)
        body += kv_rows([
            ("评估版本", f"<span class='mono'>{esc(str(last_deg.get('version')))}</span>"),
            ("状态", chip(status, status_kind(status))),
            ("判定依据（原文）", esc("; ".join(str(r) for r in (last_deg.get("reasons") or [])))),
            ("applied_window", json.dumps(last_deg.get("applied_window"), ensure_ascii=False)),
            ("evaluated_at", f"<span class='mono'>{esc(str(last_deg.get('evaluated_at')))}</span>"),
        ])
        body += details_html("退化评估原始字段（details 原文）",
                             "<pre class='mono'>" + esc(details_kv) + "</pre>")
    else:
        body += (f"<p>{chip(UNKNOWN, 'unk')} 登记存在但无退化评估字段 — 不虚构状态。</p>")
    if st_deg == "OK" and isinstance(deg, dict):
        deg_status = str(deg.get("status"))
        body += ("<h3>degradation_daily.json（存在才显示）</h3>"
                 + kv_rows([
                     ("as_of / status", f"<span class='mono'>{esc(str(deg.get('as_of')))}</span> / {chip(deg_status, status_kind(deg_status))}"),
                     ("reason（原文）", esc(str(deg.get("reason")))),
                     ("entries", str(len(deg.get("entries") or []))),
                     ("updated_at", f"<span class='mono'>{esc(str(deg.get('updated_at')))}</span>"),
                 ]))

    note = ("<p class='note'>图表仅连接 versions.json 中的<b>真实版本点</b>"
            f"（{len(versions)} 个，含历史回放与前向日终版本）；样本窗口每版 applied_days 有限"
            "（详见各版本记录），不构成策略有效性证据，也不外推任何合成曲线。</p>")
    body += f"<h3>权重演进图（真实数据点）</h3><div id='chart-weights' class='chart'></div>{note}"

    details = ""
    if versions:
        # absolute version numbers (2026-12-04 repair: enumerate() over the
        # last-5 slice used to renumber them V1..V5)
        start_idx = max(0, len(versions) - 5)
        last_rows = []
        for i, v in enumerate(versions[-5:], start=start_idx):
            if not isinstance(v, dict):
                continue
            last_rows.append([f"V{i + 1}", esc(str(v.get("version"))),
                              esc(str(v.get("train_end"))),
                              esc(str(v.get("source"))),
                              esc(str(v.get("applied_days"))),
                              json.dumps(v.get("weights") or {},
                                         ensure_ascii=False, sort_keys=True)])
        details += "<h3>最近 5 个版本（原文字段）</h3>" + table(
            ["#", "version", "train_end", "source", "applied_days", "weights"], last_rows)
        details += details_html(f"全部 {len(versions)} 个版本的原始 JSON",
                                "<pre class='mono'>" + esc(json.dumps(versions, ensure_ascii=False, indent=1)) + "</pre>")
    if details:
        body += details_html("技术细节：版本登记原文", details)
    return block_html("learning", "持续学习", "REAL", ev, body)


# ---------------------------------------------------------------------------
# Block: AI research rounds (R7 C-line)
# ---------------------------------------------------------------------------


def build_ai_research(src: dict) -> str:
    reports = src.get("r7_ai_reports") or []
    hyp_rows, st_h = read_jsonl(src["r7_hypotheses"])
    exp_rows, st_e = read_jsonl(src["r7_experiments"])
    cycle, st_c = read_json(src["r7_cycle_report"])
    ev = [
        f"artifacts/evidence/r7/ai_cycle_*/ai_research_report.json（最新 {len(reports)} 轮，仓库检出内）"
        if reports else "artifacts/evidence/r7/ai_cycle_*/ai_research_report.json（未发现）",
        slot(src["r7_hypotheses"], "artifacts/evidence/r7/registry/hypotheses.jsonl（未发现）"),
        slot(src["r7_experiments"], "artifacts/evidence/r7/registry/experiments.jsonl（未发现）"),
    ]
    if not reports and st_h != "OK" and st_e != "OK":
        body = (f"<p>{chip(NOT_STARTED, 'ns')} 尚未运行任何 AI 研究轮次 —"
                " 本区不虚构假设或判定。</p>")
        return block_html("ai-research", "AI 自主研究（R7 C 线）", NOT_STARTED, ev, body)

    body = state_trio(exists=bool(reports), latest=bool(reports), success=None,
                      extra=chip("LLM_PARTICIPATION 逐轮原文", "unk"))
    for p in reports:
        d, st = read_json(p)
        if st != "OK" or not isinstance(d, dict):
            body += f"<p>{chip(UNKNOWN, 'unk')} 报告不可读（{esc(st)}）: <span class='mono'>{esc(str(p))}</span></p>"
            continue
        rnd = d.get("ai_round") or {}
        budget = d.get("llm_budget") or {}
        dist_rows = verdict_distribution_rows(d.get("verdict_distribution"))
        body += "<h3>" + esc(Path(p).parent.name) + "</h3>"
        body += kv_rows([
            ("LLM 参与", f"<span class='mono'>{esc(str(d.get('llm_participation'))[:80])}…</span>"),
            ("假设数 / 已登记", f"{len(d.get('hypotheses') or [])} / {esc(str(rnd.get('registered_this_round')))}"),
            ("结论标签", str(d.get("conclusion_label"))),
            ("LLM 费用 / 调用", f"${esc(str(budget.get('spent_usd')))} / {esc(str(budget.get('calls_made')))} 次"),
            ("授权剩余", f"${esc(str(budget.get('remaining_usd')))} / ${esc(str(budget.get('budget_usd')))}"),
            ("判定分布", " ".join(chip(f"{k} {v}", "ok" if k == "PASS" else ("warn" if k == "FAIL" else "ns"))
                              for k, v in dist_rows)),
            ("研究窗口", f"{esc(str((d.get('basis_contract') or {}).get('window_start')))} → "
             f"{esc(str((d.get('basis_contract') or {}).get('window_end')))}"),
        ])
        hyp_table = [[f"<span class='mono'>{esc(str(h.get('factor_name')))}</span>",
                      esc(str(h.get('statement'))[:110]) + "…",
                      "；".join(str(x) for x in (h.get("reasons") or [])) or "—"]
                     for h in (d.get("hypotheses") or []) if isinstance(h, dict)]
        if hyp_table:
            body += details_html(f"{Path(p).parent.name}：{len(hyp_table)} 条假设原文（factor / statement / 失败原因）",
                                 table(["factor", "statement（截断，原文见报告）", "原因"], hyp_table))
        if d.get("honesty_note"):
            body += f"<p class='note'>{esc(d['honesty_note'])}</p>"

    # registry lifecycle counts
    if st_h == "OK" and hyp_rows:
        latest: dict[str, dict] = {}
        for r in hyp_rows:
            hid = str(r.get("hypothesis_id") or "")
            if hid and (hid not in latest
                        or int(r.get("seq") or 0) >= int(latest[hid].get("seq") or 0)):
                latest[hid] = r
        reg_rows = [[f"<span class='mono'>{esc(str(r.get('factor_name')))}</span>",
                     esc(str(r.get("symbol"))), esc(str(r.get("status"))),
                     esc(str(r.get("verdict") or "—"))]
                    for r in latest.values()]
        body += f"<h3>登记簿（append-only，每假设取最新；共 {len(latest)} 个假设 / {len(exp_rows)} 条实验）</h3>"
        body += table(["factor", "symbol", "status", "verdict"], reg_rows)

    details = ""
    if st_c == "OK" and isinstance(cycle, dict):
        nri = cycle.get("next_research_inputs") or {}
        details += "<h3>最新确定性研究轮（cycle 报告）next_research_inputs 原文</h3>"
        details += "<pre class='mono'>" + esc(json.dumps(nri, ensure_ascii=False, indent=1)) + "</pre>"
    body += details_html("技术细节：登记簿计数与下一轮研究输入原文", details)
    return block_html("ai-research", "AI 自主研究（R7 C 线）", "REAL", ev, body)


# ---------------------------------------------------------------------------
# Block: DeepSeek (authorization + unified budget ledger)
# ---------------------------------------------------------------------------


