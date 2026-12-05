"""Cockpit ops blocks — DeepSeek / data quality / heartbeat / report index /
milestones / alerts.

Split out of generate.py (file-size discipline). Same contract as the data
blocks: verbatim artifact values, declared derivations only, honest
NOT_STARTED / UNKNOWN when data is missing.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from discovery import (auth_a_day_usage, mtime_iso, read_daily_requests_ro,
                       read_json, read_jsonl)
from metrics import parse_provider_activation
from page import (block_html, chip, details_html, esc, kv_rows, state_trio,
                  table, ul)
from support import (HEARTBEAT_STALE_HOURS, NOT_STARTED, REPORT_INDEX_CAP,
                     UNKNOWN, WAITING_DATA, budget, exists_path, heartbeat_verdict,
                     mtime_ts, slot, status_kind)

__all__ = [
    "build_deepseek", "build_data_quality", "build_heartbeat",
    "build_report_index", "build_milestones", "build_alerts",
]

def build_deepseek(src: dict) -> str:
    auth, st_auth = read_json(src["auth_states"])
    totals, rows, st_budget = budget(src)
    jsonl_rows, st_jsonl = read_jsonl(src["llm_calls_jsonl"])
    legacy_rows, st_legacy = read_jsonl(src["legacy_llm_jsonl"])
    ev = [
        slot(src["provider_activation"], "secrets/provider_activation.yaml（未发现）"),
        slot(src["budget_sqlite"], "state/llm/budget.sqlite3（统一账本，mode=ro）"),
        slot(src["auth_states"], "state/llm/auth_states.json"),
        slot(src["llm_calls_jsonl"], "state/llm/llm_calls.jsonl（历史镜像）"),
        slot(src["legacy_llm_jsonl"], "runs/cline-first-run-*/llm_calls.jsonl（未发现）"),
    ]
    body = ""
    yaml_auth = (totals or {}).get("auth") or {}
    if yaml_auth:
        cap = (totals or {}).get("cap_usd")
        calls = (totals or {}).get("max_calls")
        body += state_trio(exists=True, latest=None, success=None,
                           extra=chip(f"授权总额 ${cap}", "ok")
                           + chip(f"调用上限 {calls} 次", "ok")
                           + chip("月帽 DISABLED（配置在、未启用）", "ns"))
        body += kv_rows([
            ("authorization_ref", f"<span class='mono'>{esc(str(yaml_auth.get('authorization_ref')))}</span>"),
            ("model / endpoint", f"<span class='mono'>{esc(str(yaml_auth.get('model')))}</span> / <span class='mono'>{esc(str(yaml_auth.get('endpoint')))}</span>"),
            ("总额 / 上限", f"${esc(str(cap))} / {esc(str(calls))} 次（provider_activation.yaml 操作者批件原文）"),
            ("attested", f"{esc(str(yaml_auth.get('attested_by')))} @ {esc(str(yaml_auth.get('attested_at')))}"),
            ("剩余额度", f"${esc(str((totals or {}).get('remaining')))}"
             f"（账本实况支出 ${esc(str((totals or {}).get('actual_cost')))}）"),
            ("月度帽", "DISABLED（实现保留，激活需操作者另行决定）"),
        ])
        scope = yaml_auth.get("scope")
        if scope:
            body += f"<p class='note'>{esc(scope)}</p>"
    else:
        body += (f"<p>{chip(UNKNOWN, 'unk')} provider_activation.yaml 不可用 —"
                 " 授权额度不显示（不使用旧数值替代）。</p>")

    if st_budget == "OK":
        t = totals or {}
        body += "<h3>统一账本实况（budget.sqlite3，mode=ro）</h3>"
        body += kv_rows([
            ("行数（含迁移历史）", str(t.get("rows"))),
            ("COMMITTED 调用", str(t.get("committed"))),
            ("实际费用合计", f"${t.get('actual_cost')}"),
            ("tokens in / out", f"{t.get('tokens_in')} / {t.get('tokens_out')}"),
        ])
        note_first = rows[0][9] if rows and len(rows[0]) > 9 else None
        if note_first:
            body += f"<p class='note'>首行 note（原文）：{esc(note_first)}</p>"
    else:
        body += f"<p>{chip(UNKNOWN, 'unk')} budget.sqlite3 不可用（{esc(st_budget)}）。</p>"

    if st_auth == "OK" and isinstance(auth, dict):
        states = auth.get("states") or {}
        chips = " ".join(chip(f"{k}={v}", "ok" if v == "ENABLED" else "ns")
                         for k, v in sorted(states.items()))
        body += f"<h3>授权五状态</h3><div class='chips'>{chips}</div>"

    details = ""
    if rows:
        led_rows = [
            [str(r[0]), esc(str(r[1])), esc(str(r[3])), esc(str(r[4])),
             esc(str(r[6])), esc(str(r[7])), esc(str(r[8])),
             f"<span class='mono'>{esc(str(r[9]))[:70]}</span>"]
            for r in rows
        ]
        details += ("<h3>账本分行明细（每行一次真实调用/迁移，ts·model·state·实际费用·tokens·note）</h3>"
                    + table(["id", "ts_utc", "model", "state", "actual_usd", "tok_in", "tok_out", "note"],
                            led_rows))
    if st_auth == "OK" and isinstance(auth, dict):
        basis = auth.get("basis") or {}
        details += ("<h3>auth_states.json basis（原文，含早期 $2.00 表述——"
                    "以 provider_activation.yaml 操作者更正后的 $20.00 为准）</h3>"
                    + kv_rows([
                        ("active_authorization", basis.get("active_authorization")),
                        ("monthly_cap_usd", str(basis.get("monthly_cap_usd"))),
                        ("amendment", auth.get("amendment")),
                        ("scope", auth.get("scope")),
                    ]))
    if st_jsonl == "OK" and jsonl_rows:
        mir_rows = [[esc(str(r.get("ts_utc"))), esc(str(r.get("model"))),
                     f"<span class='mono'>{esc(str(r.get('prompt_sha256')))[:16]}…</span>",
                     esc(str(r.get("estimated_cost_usd"))), esc(str(r.get("latency_ms"))),
                     chip("cache_hit" if r.get("cache_hit") else "miss", "unk"),
                     esc(str(r.get("input_tokens"))), esc(str(r.get("output_tokens")))]
                    for r in jsonl_rows]
        details += ("<h3>llm_calls.jsonl 历史镜像（只读展示）</h3>"
                    + table(["ts", "model", "prompt_sha256", "est_cost", "latency_ms", "cache", "tok_in", "tok_out"],
                            mir_rows))
    if st_legacy == "OK" and legacy_rows:
        first = legacy_rows[0]
        details += kv_rows([
            ("历史真实调用（cline 首跑）", f"{esc(first.get('provider_id'))} / {esc(first.get('model'))}"),
            ("prompt_sha256", f"<span class='mono'>{esc(str(first.get('prompt_sha256')))}</span>"),
        ])
    if details:
        body += details_html("技术细节：账本分行明细 / basis 原文 / 调用镜像", details)
    label = "REAL" if (yaml_auth or st_budget == "OK") else UNKNOWN
    return block_html("deepseek", "DeepSeek 调用 / 费用 / 授权", label, ev, body)


# ---------------------------------------------------------------------------
# Block: data quality + AUTH-A counter
# ---------------------------------------------------------------------------


def build_data_quality(src: dict) -> str:
    manifest, st = read_json(src["collection_manifest"])
    ev = [
        slot(src["collection_manifest"], "data/merged/*/collection_manifest.json（未发现）"),
        slot(src["daily_requests_sqlite"], "state/market_data/daily_requests.sqlite3"),
    ]
    body = ""
    if st == "OK" and isinstance(manifest, dict):
        win = manifest.get("window") or {}
        adm = manifest.get("admission") or {}
        body += state_trio(exists=True, latest=None, success=None,
                           extra=chip(str(adm.get("status")), "warn"))
        body += kv_rows([
            ("最新合并目录", f"<span class='mono'>{esc(Path(src['merged_dir']).name)}</span>"),
            ("窗口", f"{esc(win.get('start'))} → {esc(win.get('end'))}"),
            ("license / PIT", f"{esc(str((manifest.get('license') or {}).get('status')))} / {esc(str((manifest.get('pit') or {}).get('level')))}"),
            ("transport", str((manifest.get("transport") or {}).get("label"))),
        ])
        # label semantics (2026-12-04 repair): the collector's operator-
        # attestation label and the run blockers' LICENSE_NOT_VERIFIED are
        # the SAME manifest's two layers — attestation ≠ verification, a
        # designed fail-closed distinction, never a contradiction.
        lic = str((manifest.get("license") or {}).get("status"))
        if lic and lic != "LICENSE_VERIFIED":
            body += (f"<p class='note'>标注语义（设计如此，fail-closed）：清单的 "
                     f"<span class='mono'>{esc(lic)}</span> 是<b>操作者声明</b>标签"
                     "（in-vocabulary，可解析）；业务面准入门把声明一律按 "
                     f"{chip('LICENSE_NOT_VERIFIED', 'warn')} 阻断——"
                     "声明 ≠ 本系统的验证。运行状态/告警区的阻断项与本区标签"
                     "来自同一清单的同一准入阶段，并非矛盾。</p>")
        details = ""
        sym_rows = [[esc(sym), str(info.get("row_count")),
                     f"<span class='mono'>{esc(str(info.get('bars_sha256')))[:16]}…</span>"]
                    for sym, info in sorted((manifest.get("symbols") or {}).items())]
        details += "<h3>符号行数与快照哈希</h3>" + table(["symbol", "row_count", "bars_sha256"], sym_rows)
        mrep, st_mrep = read_json(src["merge_report"])
        if st_mrep == "OK" and isinstance(mrep, dict):
            inp_rows = [[str(i.get("role")), f"<span class='mono'>{esc(str(i.get('path')))}</span>",
                         str(i.get("rows"))] for i in (mrep.get("inputs") or [])]
            details += "<h3>合并输入</h3>" + table(["role", "path", "rows"], inp_rows)
        body += details_html("技术细节：符号哈希 / 合并输入 / 准入字段原文", details)
    else:
        body += f"<p>{WAITING_DATA}：未发现合并视图（{esc(st)}）。</p>"

    body += "<h3>AUTH-A 每日 GET 计数（SQLite，mode=ro）</h3>"
    req_rows, st_req = read_daily_requests_ro(src["daily_requests_sqlite"])
    if st_req == "OK":
        usage = auth_a_day_usage(req_rows)
        usage_rows = [[g["ref"], g["trading_day"], str(g["reserved_rows"]),
                       str(g["completed_rows"]), str(g["used"])] for g in usage]
        body += table(["ref", "trading_day", "RESERVED", "COMPLETED", "计入 GET"],
                      usage_rows)
        body += ("<p class='note'>保守计数与账本 used() 一致：RESERVED 按全额请求计入，"
                 "COMPLETED 按实际花费计入。</p>")
    else:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} daily_requests.sqlite3 不存在"
                 f"（{esc(st_req)}）。</p>")
    return block_html("data-quality", "行情与数据质量", "REAL" if st == "OK" else UNKNOWN, ev, body)


# ---------------------------------------------------------------------------
# Blocks: heartbeat / report index / milestones / alerts
# ---------------------------------------------------------------------------


def build_heartbeat(src: dict) -> str:
    state, st_state = read_json(src["daily_state"])
    state_ts = mtime_ts(src["daily_state"])
    fwd_ts = mtime_ts(src["forward_evidence"])
    state_iso = mtime_iso(src["daily_state"])
    fwd_iso = mtime_iso(src["forward_evidence"])
    ev = [
        slot(src["daily_state"], "state/daily_r4/daily_state.json"),
        slot(src["forward_evidence"], "state/daily_r4/forward_evidence_*.json（未发现）"),
        "mtime 来源：文件系统元数据（UTC），由 discovery.mtime_iso 统一渲染",
    ]
    latest_ts = max((t for t in (state_ts, fwd_ts) if t is not None), default=None)
    verdict = heartbeat_verdict(latest_ts, dt.datetime.now(dt.timezone.utc).timestamp())
    if verdict == "STALE":
        last_iso = state_iso if (state_ts is not None and (fwd_ts is None or state_ts >= fwd_ts)) else fwd_iso
        chip_html = chip(f"STALE (last: {last_iso})", "warn")
    elif verdict == "FRESH":
        chip_html = chip("FRESH", "ok")
    else:
        chip_html = chip(NOT_STARTED, "ns")
    body = (f"<p>{chip_html} <span class='note'>规则（声明式）：最新更新距今 &gt;"
            f"{esc(HEARTBEAT_STALE_HOURS)}h 判 STALE；无任何数据显示 {NOT_STARTED}。</span></p>")
    if state_iso is not None and st_state == "OK" and isinstance(state, dict):
        body += kv_rows([
            ("daily_state.json mtime", state_iso),
            ("cycle_counter", str(state.get("cycle_counter"))),
            ("completed / blocked cycles",
             f"{len(state.get('completed_cycles') or [])} / {len(state.get('blocked_cycles') or [])}"),
            ("halted", str(state.get("halted"))),
        ])
    if fwd_iso is not None:
        body += kv_rows([("forward evidence（最新）",
                          f"<span class='mono'>{esc(Path(src['forward_evidence']).name)}</span>"),
                         ("mtime", fwd_iso)])
    return block_html("heartbeat", "心跳与最后更新",
                      "REAL" if latest_ts is not None else NOT_STARTED, ev, body)


def build_report_index(src: dict, html_dir: Path | None = None) -> str:
    index = src.get("report_html_index") or []
    ev = [f"runs/**/report.html, runs/**/research.html（共 {len(index)} 份，mtime 新者优先）"]
    if not index:
        body = (f"<p>{chip(NOT_STARTED, 'ns')} 未发现任何 report.html / research.html。</p>")
        return block_html("report-index", "历史报告索引", NOT_STARTED, ev, body)
    base = Path(html_dir) if html_dir is not None else Path(__file__).resolve().parent
    rows = []
    for p in index[:REPORT_INDEX_CAP]:
        p = Path(p)
        try:
            rel = os.path.relpath(p.resolve(), base.resolve())
        except ValueError:
            rel = p.as_uri()
        rows.append([p.parent.name, p.name, mtime_iso(p) or UNKNOWN,
                     f"<a href='{esc(rel)}'>{esc(p.parent.name)} / {esc(p.name)}</a>"])
    body = (f"<p>共发现 {len(index)} 份"
            + (f"（显示最新 {REPORT_INDEX_CAP} 份）" if len(index) > REPORT_INDEX_CAP else "")
            + "；链接为相对路径，本机可直接打开。</p>")
    body += table(["运行目录", "报告", "mtime", "打开"], rows)
    return block_html("report-index", "历史报告索引", "REAL", ev, body)


# Static milestone rows (项目进度); the 真实状态 column is probed live.
MILESTONE_ROWS: list[tuple[str, str, str]] = [
    ("行情采集（AUTH-A 门）", "DEV✓ 运行中", "manifest"),
    ("AUTH-A 每日 GET 计数", "DEV✓ 真实计数中", "autha"),
    ("验证合并（等基契约）", "DEV✓", "manifest"),
    ("交易日历（DST/半日/假日）", "DEV✓", "daily"),
    ("DeepSeek 信息抓取 + 预算事务", "DEV✓ 真实账本", "llm"),
    ("量化决策/风控/模拟执行", "DEV✓（回放）", "competition"),
    ("多策略影子账户", "DEV✓ 前向运行", "shadow"),
    ("跨日账户连续性", "持久状态跨日累积", "shadowstate"),
    ("统一业务日报", "本 Cockpit（只读聚合）", "self"),
    ("持续学习（反 vol 权重）", "登记在（前向真相）", "learningreg"),
    ("学习触发器接入日循环", "已挂载（fail-soft）", "learningreg"),
    ("策略退化检测", "退化状态机（登记字段）", "degradation"),
    ("Champion–Challenger", "待首次前向评估", "challenger"),
    ("C 线 AI 自主研究", "AI 轮次报告", "airesearch"),
    ("D 线 Cockpit 只读 UI", "本阶段交付", "self"),
    ("无人值守调度", "本机任务快照", "schedule"),
]


def build_milestones(src: dict) -> str:
    def probe_chip(key: str, present: str, absent: str = NOT_STARTED) -> str:
        ok = exists_path(src.get(key))
        return chip(present if ok else absent, "ok" if ok else "ns")

    shadow_states = src.get("shadow_state_dirs") or {}
    reg, st_reg = read_json(src["learning_versions"])
    has_deg = st_reg == "OK" and isinstance((reg or {}).get("degradation_last"), dict)
    probe = {
        "manifest": probe_chip("collection_manifest", "真实产物在"),
        "daily": probe_chip("daily_summary", "真实产物在"),
        "autha": probe_chip("daily_requests_sqlite", "真实账本在"),
        "llm": probe_chip("budget_sqlite", "真实账本在"),
        "competition": probe_chip("competition_report", "真实产物在"),
        "shadow": probe_chip("shadow_accounts", "真实产物在"),
        "shadowstate": chip(f"{len(shadow_states)} 个账户持久状态", "ok" if shadow_states else "ns"),
        "learningreg": probe_chip("learning_versions", "登记在"),
        "degradation": chip("degradation_last 在" if has_deg else NOT_STARTED, "warn" if has_deg else "ns"),
        "challenger": probe_chip("challenger_state", "竞争记录在"),
        "airesearch": chip(f"{len(src.get('r7_ai_reports') or [])} 轮 AI 报告", "ok" if src.get("r7_ai_reports") else "ns"),
        "schedule": probe_chip("schedule_snapshot", "快照在（查询本机任务）"),
        "self": chip("本文件（cockpit/index.html）", "ok"),
    }
    rows = [[name, cat, probe.get(ref, UNKNOWN)] for name, cat, ref in MILESTONE_ROWS]
    body = table(["里程碑 / 能力", "状态", "真实状态映射"], rows)
    details = ("<h3>当前边界（真实、贯穿所有行）</h3>" + ul([
        "数据准入未释放（ADMISSION_NOT_RELEASED / LICENSE_NOT_VERIFIED / PIT_ASSUMED_NOT_VERIFIED）",
        "Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED",
        "BROKER_BEHAVIOR=MOCK_ONLY；EXECUTION_BACKEND=FAKE_BROKER（诚实性标注原文见运行状态详情）",
    ]))
    ev = [
        "docs/plans/R5-R7_master_plan.md（静态表来源）",
        "真实状态列由各 source slot 实时探测（存在性检查）",
    ]
    body += details_html("技术细节：当前边界与约束原文", details)
    return block_html("milestones", "项目进度", "PARTIAL", ev, body)


def build_alerts(src: dict) -> str:
    summary, st_sum = read_json(src["daily_summary"])
    items: list[str] = []
    run_dir = src["daily_run_dir"]
    if st_sum == "OK" and isinstance(summary, dict):
        adm = summary.get("data_admission") or {}
        blockers = adm.get("admission_blockers") or []
        items.append(f"{chip('HIGH', 'warn')} 数据准入未释放 research_admitted="
                     f"{esc(adm.get('research_admitted'))}；blockers: {esc(', '.join(blockers))}")
        for r in (summary.get("record") or {}).get("reasons") or []:
            items.append(f"{chip('PENDING', 'warn')} {esc(r)}")
    elif run_dir is None:
        items.append(f"{chip(NOT_STARTED, 'ns')} 未发现任何带 summary.json 的运行目录")

    incomplete = src.get("newer_incomplete_runs") or []
    if incomplete:
        sel = Path(run_dir).name if run_dir else "（无）"
        items.append(f"{chip('NOTE', 'warn')} 发现更新的运行目录但尚无 summary.json"
                     f"（本页显示的是 {esc(sel)}）: {esc(', '.join(incomplete))}")

    req_rows, st_req = read_daily_requests_ro(src["daily_requests_sqlite"])
    if st_req == "OK":
        usage = auth_a_day_usage(req_rows)
        items.append(f"{chip('OK', 'ok')} AUTH-A 日计数账本在：{len(req_rows)} 行 / "
                     f"{len(usage)} 个交易日")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} AUTH-A 日计数账本不存在")

    totals, _, st_budget = budget(src)
    if st_budget == "OK":
        t = totals or {}
        items.append(f"{chip('OK', 'ok')} DeepSeek 统一账本：{t.get('committed')} 次调用 / "
                     f"${t.get('actual_cost')}（授权 ${t.get('cap_usd')} / {t.get('max_calls')} 次）")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} DeepSeek 预算账本不存在")

    if not exists_path(src["challenger_state"]):
        items.append(f"{chip(NOT_STARTED, 'ns')} challenger.json 不存在"
                     "（Champion–Challenger 尚未产出前向判定）")
    if not exists_path(src["first_forward_evidence"]):
        items.append(f"{chip('INFO', 'ok')} first_forward 验收证据不存在"
                     "（该槽位仅首跑流程使用；前向由 forward_run_* 承接）")
    honesty = (summary or {}).get("honesty_labels", {}) if st_sum == "OK" else {}
    for key in ("BROKER_BEHAVIOR", "EXECUTION_BACKEND", "performance", "data"):
        if key in honesty:
            items.append(f"{chip('NOTE', 'ok')} {esc(key)}: {esc(honesty[key])}")
    body = "<ul class='alerts'>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"
    ev = [
        slot(src["daily_summary"], "runs/daily_*/summary.json（未发现运行目录）"),
        slot(src["daily_requests_sqlite"], "state/market_data/daily_requests.sqlite3"),
        slot(src["budget_sqlite"], "state/llm/budget.sqlite3"),
    ]
    return block_html("alerts", "异常与告警", "REAL" if st_sum == "OK" else UNKNOWN, ev, body)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

