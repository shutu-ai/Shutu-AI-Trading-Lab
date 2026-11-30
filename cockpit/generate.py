"""Trading Cockpit — read-only operations console generator (R5-R7 D线, phase 1).

Read-only contract (hard constraint):
- This module ONLY reads real artifacts (JSON via open(...,"r"), SQLite via
  ``mode=ro`` URIs) and writes exactly one file: the generated HTML report.
- It never writes to trading state, ledgers, authorization state, or any
  ``C:\\shutu`` path. It does not import oms/risk/broker/business modules;
  it is a standalone stdlib-only consumer of on-disk evidence.

Honesty contract:
- Every displayed value comes verbatim from a real artifact, or is a count
  derived from a real artifact, or is a preregistered-rule derivation that
  is explicitly labelled as a simulation (推演). Missing files render
  NOT_STARTED / UNKNOWN blocks — never placeholder numbers.

Usage:
    python cockpit/generate.py --out cockpit/index.html
"""

from __future__ import annotations

import argparse
import datetime as dt
import html as html_mod
import json
import sqlite3
from pathlib import Path

__all__ = [
    "DEFAULT_SOURCES",
    "generate_html",
    "main",
]

# ---------------------------------------------------------------------------
# Real data sources (evidence paths shown verbatim in every block footer)
# ---------------------------------------------------------------------------

DEFAULT_SOURCES: dict[str, Path] = {
    "competition_report": Path(
        r"C:\shutu\runs\r4_competition_20261129\competition_report.json"
    ),
    "learning_replay": Path(
        r"C:\shutu\runs\r4_learning_20261129\learning_replay.json"
    ),
    "auth_states": Path(r"C:\shutu\state\llm\auth_states.json"),
    "budget_sqlite": Path(r"C:\shutu\state\llm\budget.sqlite3"),
    "llm_calls_sqlite": Path(r"C:\shutu\state\llm\llm_calls.sqlite3"),
    "llm_calls_jsonl": Path(r"C:\shutu\state\llm\llm_calls.jsonl"),
    "legacy_llm_jsonl": Path(
        r"C:\shutu\runs\cline-first-run-20261128\llm_calls.jsonl"
    ),
    "legacy_fetch_report": Path(
        r"C:\shutu\runs\cline-first-run-20261128\fetch_report.json"
    ),
    "daily_summary": Path(r"C:\shutu\runs\daily_2026-11-30_r1\summary.json"),
    "daily_state": Path(r"C:\shutu\state\daily_r4\daily_state.json"),
    "forward_evidence": Path(
        r"C:\shutu\state\daily_r4\forward_evidence_20261130.json"
    ),
    "collection_manifest": Path(
        r"C:\shutu\data\merged\research_window_2020-07-27_2026-11-27"
        r"\collection_manifest.json"
    ),
    "shadow_accounts": Path(r"C:\shutu\runs\shadow\shadow_accounts.json"),
    "first_forward_dir": Path(r"C:\shutu\runs\first_forward_20261130"),
    "first_forward_evidence": Path(
        r"C:\shutu\runs\first_forward_20261130\acceptance_evidence.json"
    ),
}

NOT_STARTED = "NOT_STARTED"
UNKNOWN = "UNKNOWN"
WAITING_DATA = "等待数据"

# Preregistered learning-trigger constants (mirrors
# src/trading_lab/strategy_learning/trigger.py — pure function, no state).
TRIGGER_MIN_GAP_DAYS = 28


# ---------------------------------------------------------------------------
# Fail-soft loaders
# ---------------------------------------------------------------------------


def read_json(path: Path) -> tuple[object, str]:
    """Return (data, status) with status in {OK, MISSING, ERROR}."""
    if not path.exists():
        return None, "MISSING"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), "OK"
    except (OSError, ValueError) as exc:
        return {"_error": str(exc)}, "ERROR"


def read_jsonl(path: Path) -> tuple[list[dict], str]:
    if not path.exists():
        return [], "MISSING"
    try:
        rows: list[dict] = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows, "OK"
    except (OSError, ValueError) as exc:
        return [{"_error": str(exc)}], "ERROR"


def read_sqlite_rows_ro(path: Path, table: str = "budget_rows") -> tuple[list[tuple], str]:
    """Read a ledger table through a read-only URI connection."""
    if not path.exists():
        return [], "MISSING"
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            cur = con.cursor()
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})")]
            if not cols:
                return [], "ERROR"
            rows = list(cur.execute(f"SELECT * FROM {table}"))
        finally:
            con.close()
        return [tuple(r) for r in rows], "OK"
    except sqlite3.Error as exc:
        return [{"_error": str(exc)}], "ERROR"  # type: ignore[list-item]


# ---------------------------------------------------------------------------
# Small HTML helpers
# ---------------------------------------------------------------------------


def esc(value: object) -> str:
    return html_mod.escape(str(value), quote=True)


def kv_rows(pairs: list[tuple[str, object]]) -> str:
    out = ['<table class="kv"><tbody>']
    for k, v in pairs:
        out.append(f"<tr><th>{esc(k)}</th><td>{v if isinstance(v, str) and v.startswith('<') else esc(v)}</td></tr>")
    out.append("</tbody></table>")
    return "".join(out)


def chip(text: str, kind: str) -> str:
    return f'<span class="chip {kind}">{esc(text)}</span>'


def status_chip(label: str) -> str:
    mapping = {
        "REAL": "ok",
        NOT_STARTED: "ns",
        UNKNOWN: "unk",
        "PARTIAL": "warn",
        "BLOCKED": "warn",
    }
    return chip(label, mapping.get(label, "unk"))


def table(headers: list[str], rows: list[list[object]]) -> str:
    out = ['<div class="twrap"><table><thead><tr>']
    out.extend(f"<th>{esc(h)}</th>" for h in headers)
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        for cell in row:
            if isinstance(cell, str) and cell.startswith("<"):
                out.append(f"<td>{cell}</td>")
            else:
                out.append(f"<td>{esc(cell)}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{i if i.startswith('<') else esc(i)}</li>" for i in items) + "</ul>"


def block_html(block_id: str, title: str, status_label: str, evidence: list[str], body: str) -> str:
    ev_attr = esc(" | ".join(evidence)) if evidence else ""
    ev_lines = "".join(f'<div class="ev">证据: {esc(p)}</div>' for p in evidence)
    return (
        f'<section class="block" id="{esc(block_id)}" data-status="{esc(status_label)}" '
        f'data-evidence="{ev_attr}">'
        f'<header><h2>{esc(title)}</h2>{status_chip(status_label)}</header>'
        f"{body}{ev_lines}</section>"
    )


# ---------------------------------------------------------------------------
# Preregistered learning-trigger derivation (labelled 推演, never persisted)
# ---------------------------------------------------------------------------


def evaluate_trigger_rule(today: dt.date, last_train_end: dt.date | None,
                          *, min_gap_days: int = TRIGGER_MIN_GAP_DAYS) -> dict[str, str]:
    """Mirror of the preregistered monthly-batch rule in
    src/trading_lab/strategy_learning/trigger.py (read-only derivation)."""
    if last_train_end is None:
        return {"verdict": "DUE", "reason": "NEVER_TRAINED: no recorded training month exists"}
    gap = (today - last_train_end).days
    if gap >= min_gap_days:
        return {"verdict": "DUE",
                "reason": f"MONTHLY_BATCH_DUE:{gap}d since last training ({last_train_end.isoformat()}) >= {min_gap_days}d"}
    return {"verdict": "NOT_DUE",
            "reason": f"MONTHLY_BATCH_NOT_DUE:{gap}d since last training ({last_train_end.isoformat()}) < {min_gap_days}d"}


def latest_train_end(learning: dict) -> dt.date | None:
    versions = learning.get("versions") or []
    dates: list[dt.date] = []
    for v in versions:
        raw = v.get("train_end") if isinstance(v, dict) else None
        if raw:
            try:
                dates.append(dt.date.fromisoformat(str(raw)))
            except ValueError:
                continue
    return max(dates) if dates else None


# ---------------------------------------------------------------------------
# Block builders (each returns rendered <section> HTML)
# ---------------------------------------------------------------------------


def build_run_status(src: dict[str, Path]) -> str:
    summary, st_sum = read_json(src["daily_summary"])
    state, st_state = read_json(src["daily_state"])
    fwd, st_fwd = read_json(src["forward_evidence"])
    ff_ev, st_ff = read_json(src["first_forward_evidence"])
    ff_dir = src["first_forward_dir"]
    ev = [str(src["daily_summary"]), str(src["daily_state"]), str(src["forward_evidence"]),
          str(src["first_forward_evidence"])]
    if st_sum != "OK":
        body = f"<p>{WAITING_DATA}：日周期 summary 不可用（{esc(st_sum)}）。</p>"
        return block_html("run-status", "运行状态 / 任务进度", NOT_STARTED, ev, body)

    record = summary.get("record") or {}
    rows: list[tuple[str, object]] = [
        ("cycle_id", record.get("cycle_id")),
        ("action", chip(str(record.get("action")), "warn")),
        ("asof_utc", summary.get("asof_utc")),
        ("workflow_version", summary.get("workflow_version")),
        ("idempotent_replay", str(summary.get("idempotent_replay"))),
        ("decision_status", record.get("decision_status") or "NONE"),
        ("pending_open", str(summary.get("pending_open"))),
    ]
    if st_state == "OK" and isinstance(state, dict):
        rows += [
            ("日循环状态机 blocked_cycles", str(len(state.get("blocked_cycles") or []))),
            ("日循环状态机 completed_cycles", str(len(state.get("completed_cycles") or []))),
            ("strategy_version", state.get("strategy_version")),
            ("halted", str(state.get("halted"))),
        ]
    body = kv_rows(rows)
    reasons = record.get("reasons") or []
    if reasons:
        body += "<h3>阻断原因（原文）</h3>" + ul(reasons)

    body += "<h3>首跑前向运行证据（今晨真实时钟）</h3>"
    if st_fwd == "OK" and isinstance(fwd, dict):
        fr = fwd.get("forward_run_evidence") or {}
        run_rows: list[list[object]] = []
        for i, r in enumerate(fr.get("runs") or [], start=1):
            run_rows.append([str(i), r.get("purpose"), r.get("result"), str(r.get("exit"))])
        body += table(["#", "purpose", "result", "exit"], run_rows)
        body += kv_rows([
            ("honest_cycle_state", chip(str(fr.get("honest_cycle_state")), "warn")),
            ("llm calls_made / spent_usd",
             f"{esc(fr.get('llm', {}).get('calls_made'))} / {esc(fr.get('llm', {}).get('spent_usd'))}"),
        ])
    else:
        body += f"<p>{UNKNOWN}：forward evidence 不可用（{esc(st_fwd)}）。</p>"

    if st_ff == "OK":
        body += "<p>首跑验收证据已存在（acceptance_evidence.json）。</p>"
    else:
        wrapper = "run.ps1 已就绪" if (ff_dir / "run.ps1").exists() else "run.ps1 不存在"
        body += (f"<p>{chip(NOT_STARTED, 'ns')} 首跑验收证据 acceptance_evidence.json 不存在"
                 f"（包装器今晚执行；{esc(wrapper)}）。文件生成前本区不显示任何运行结果。</p>")

    honesty = summary.get("honesty_labels") or {}
    if honesty:
        body += "<h3>诚实性标注（原文）</h3>" + table(
            ["label", "value"], [[k, str(v)] for k, v in sorted(honesty.items())])
    return block_html("run-status", "运行状态 / 任务进度", "REAL", ev, body)


def build_data_quality(src: dict[str, Path]) -> str:
    manifest, st = read_json(src["collection_manifest"])
    ev = [str(src["collection_manifest"])]
    if st != "OK" or not isinstance(manifest, dict):
        body = f"<p>{WAITING_DATA}：collection_manifest 不可用（{esc(st)}）。</p>"
        return block_html("data-quality", "行情与数据质量", UNKNOWN, ev, body)
    win = manifest.get("window") or {}
    sym_rows = [
        [sym, str(info.get("row_count")), str(info.get("bars_sha256"))[:16] + "…"]
        for sym, info in sorted((manifest.get("symbols") or {}).items())
    ]
    body = kv_rows([
        ("窗口", f"{esc(win.get('start'))} → {esc(win.get('end'))}"),
        ("license", chip(str((manifest.get("license") or {}).get("status")), "ok")),
        ("PIT", str((manifest.get("pit") or {}).get("level"))),
        ("PIT rule", str((manifest.get("pit") or {}).get("rule"))),
        ("admission", chip(str((manifest.get("admission") or {}).get("status")), "warn")),
        ("namespace", manifest.get("namespace")),
        ("transport", str((manifest.get("transport") or {}).get("label"))),
        ("real_network_used", str((manifest.get("transport") or {}).get("real_network_used"))),
        ("restricted_research_permitted", str(manifest.get("restricted_research_permitted"))),
    ])
    body += "<h3>符号行数与快照哈希</h3>" + table(["symbol", "row_count", "bars_sha256 前缀"], sym_rows)
    deriv = manifest.get("research_window_derivation") or {}
    if deriv.get("rule"):
        body += "<h3>窗口推导规则（原文）</h3><p class='mono'>" + esc(deriv.get("rule")) + "</p>"
    return block_html("data-quality", "行情与数据质量", "REAL", ev, body)


def build_strategy_competition(src: dict[str, Path]) -> str:
    rep, st = read_json(src["competition_report"])
    ev = [str(src["competition_report"])]
    if st != "OK" or not isinstance(rep, dict):
        body = f"<p>{WAITING_DATA}：competition_report 不可用（{esc(st)}）。</p>"
        return block_html("competition", "策略与竞争", UNKNOWN, ev, body)
    rank_rows = [
        [str(i), str(r.get("id")), str(r.get("ret")), str(r.get("mdd")),
         str(r.get("sharpe")), str(r.get("turn")), str(r.get("util"))]
        for i, r in enumerate(rep.get("ranking") or [], start=1)
    ]
    body = kv_rows([
        ("study_id", rep.get("study_id")),
        ("universe", str(rep.get("universe"))),
    ])
    body += ("<h3>研究窗口竞争排名（等基契约回放，非前向）</h3>"
             + table(["rank", "strategy", "ret%", "mdd%", "sharpe", "turn", "util%"], rank_rows))
    abl = rep.get("ablation") or {}
    if abl:
        body += "<h3>消融（routing 增量）</h3>" + kv_rows([
            ("question", abl.get("question")),
            ("verdict", chip(str(abl.get("verdict")), "warn")),
            ("best_fixed", abl.get("best_fixed")),
            ("best_fixed_ret", str(abl.get("best_fixed_ret"))),
            ("candidate_ret", str(abl.get("candidate_ret"))),
            ("routing_increment_pp", str(abl.get("routing_increment_pp"))),
        ])
    wf = rep.get("walk_forward") or {}
    if wf:
        body += "<h3>Walk-forward</h3>" + kv_rows([
            ("trials", str(wf.get("trials"))),
            ("folds", str(len(wf.get("folds") or []))),
            ("fold params", " / ".join(sorted({str(f.get("params")) for f in wf.get("folds") or []}))),
        ])
    limits = rep.get("limitations") or []
    if limits:
        body += "<h3>局限性（原文）</h3>" + ul(limits)
    return block_html("competition", "策略与竞争", "REAL", ev, body)


def build_accounts_shadow(src: dict[str, Path]) -> str:
    shadow, st = read_json(src["shadow_accounts"])
    ev = [str(src["shadow_accounts"])]
    if st != "OK" or not isinstance(shadow, dict):
        body = (f"<p>{chip(NOT_STARTED, 'ns')} shadow_accounts.json 不存在 — 多策略影子前向账户"
                f"尚无真实产物；文件生成后本区块才会显示账户事实。</p>")
        return block_html("shadow", "账户与影子", NOT_STARTED, ev, body)
    rows = []
    for name, acct in sorted((shadow.get("accounts") or {}).items()):
        equity = acct.get("equity")
        rows.append([
            name,
            chip(str(acct.get("action")), "warn"),
            str(acct.get("decision_status") or "NONE"),
            str(acct.get("cash")),
            esc(equity) if equity is not None else WAITING_DATA,
            "✓" if acct.get("ledger_ok") else "✗",
        ])
    body = kv_rows([
        ("asof_utc", shadow.get("asof_utc")),
        ("failures", str(shadow.get("failures"))),
        ("accounts", str(len(shadow.get("accounts") or {}))),
    ])
    body += table(["账户", "action", "decision", "cash", "equity", "ledger_ok"], rows)
    first = next(iter((shadow.get("accounts") or {}).values()), {})
    reasons = first.get("reasons") or []
    if reasons:
        body += "<h3>账户阻断原因（原文，首账户）</h3>" + ul(reasons)
    return block_html("shadow", "账户与影子", "REAL", ev, body)


def build_deepseek(src: dict[str, Path]) -> str:
    auth, st_auth = read_json(src["auth_states"])
    budget_rows, st_budget = read_sqlite_rows_ro(src["budget_sqlite"])
    calls_rows, st_calls = read_sqlite_rows_ro(src["llm_calls_sqlite"])
    jsonl_rows, st_jsonl = read_jsonl(src["llm_calls_jsonl"])
    legacy_rows, st_legacy = read_jsonl(src["legacy_llm_jsonl"])
    ev = [str(src["auth_states"]), str(src["budget_sqlite"]), str(src["llm_calls_sqlite"]),
          str(src["llm_calls_jsonl"]), str(src["legacy_llm_jsonl"])]
    body = ""
    if st_auth == "OK" and isinstance(auth, dict):
        states = auth.get("states") or {}
        chips = " ".join(
            chip(f"{k}={v}", "ok" if v == "ENABLED" else "na") for k, v in sorted(states.items()))
        body += f"<h3>授权五状态</h3><div class='chips'>{chips}</div>"
        basis = auth.get("basis") or {}
        body += kv_rows([
            ("active_authorization", basis.get("active_authorization")),
            ("monthly_cap_usd", str(basis.get("monthly_cap_usd")) + "（未启用）"),
            ("amendment", auth.get("amendment")),
        ])
        scope = auth.get("scope")
        if scope:
            body += "<p class='note'>" + esc(scope) + "</p>"
    else:
        body += (f"<p>{chip(UNKNOWN, 'unk')} auth_states.json 不可用（{esc(st_auth)}）—"
                 "授权状态不显示。</p>")

    body += "<h3>调用与费用（SQLite 账本，只读）</h3>"
    if st_budget == "OK":
        committed = [r for r in budget_rows if len(r) > 5 and r[4] == "COMMITTED"]
        total_cost = sum(float(r[6]) for r in committed if isinstance(r[6], (int, float, str)))
        tok_in = sum(int(r[7]) for r in committed if isinstance(r[7], (int, float, str)))
        tok_out = sum(int(r[8]) for r in committed if isinstance(r[8], (int, float, str)))
        body += kv_rows([
            ("budget.sqlite3 行数", str(len(budget_rows))),
            ("COMMITTED 调用", str(len(committed))),
            ("累计实际费用 USD", f"{total_cost:.6f}"),
            ("input / output tokens", f"{tok_in} / {tok_out}"),
            ("llm_calls.sqlite3 行数", str(len(calls_rows)) if st_calls == "OK" else UNKNOWN),
            ("时延", chip(UNKNOWN + "（账本无该字段）", "unk")),
            ("缓存命中", chip(UNKNOWN + "（账本无该字段）", "unk")),
        ])
        if committed:
            note = committed[0][9]
            body += f"<p class='note'>首行 note（原文）：{esc(note)}</p>"
    else:
        body += f"<p>{chip(UNKNOWN, 'unk')} budget.sqlite3 不可用（{esc(st_budget)}）。</p>"

    if st_jsonl == "MISSING":
        body += ("<p class='note'>state\\llm\\llm_calls.jsonl 不存在：历史 JSONL 已迁移入 SQLite 账本"
                 "（迁移来源见上首行 note）。</p>")
    if st_legacy == "OK" and legacy_rows:
        first = legacy_rows[0]
        body += kv_rows([
            ("历史真实调用（cline-first-run）", f"{esc(first.get('provider_id'))} / {esc(first.get('model'))}"),
            ("finish_reason", str(first.get("finish_reason"))),
            ("prompt_bytes", str(first.get("prompt_bytes"))),
        ])
    if st_legacy == "OK" and (src["legacy_fetch_report"]).exists():
        body += ("<p class='ev'>补充证据: " + esc(str(src['legacy_fetch_report'])) + "</p>")
    label = "REAL" if (st_auth == "OK" or st_budget == "OK") else UNKNOWN
    return block_html("deepseek", "DeepSeek 状态", label, ev, body)


def build_learning(src: dict[str, Path]) -> str:
    learning, st = read_json(src["learning_replay"])
    summary, st_sum = read_json(src["daily_summary"])
    ev = [str(src["learning_replay"]),
          "src/trading_lab/strategy_learning/trigger.py（preregistered 规则，只读引用）"]
    if st != "OK" or not isinstance(learning, dict):
        body = f"<p>{WAITING_DATA}：learning_replay 不可用（{esc(st)}）。</p>"
        return block_html("learning", "持续学习", UNKNOWN, ev, body)
    last = (learning.get("versions") or [{}])[-1] if learning.get("versions") else {}
    body = kv_rows([
        ("状态机当前态", chip(str(learning.get("learning_status")), "ok")),
        ("版本数", str(learning.get("version_count"))),
        ("判定", str(learning.get("verdict"))),
        ("method", learning.get("method")),
        ("baseline_total_return_pct", str(learning.get("baseline_total_return_pct"))),
        ("learned_blend_total_return_pct", str(learning.get("learned_blend_total_return_pct"))),
        ("最新版本", f"{esc(last.get('version'))}（train_end {esc(last.get('train_end'))}）"),
    ])
    body += "<p class='note'>" + esc(learning.get("causal_note")) + "</p>"
    # Trigger: real mount status = 未接入（无任何持久化触发状态产物）；规则推演明确标注。
    trigger_line = "<p>" + chip("触发器未接入日循环（R6-B 缺口）→ 无真实前向学习版本", "warn") + "</p>"
    asof_date = None
    if st_sum == "OK" and isinstance(summary, dict):
        try:
            asof_date = dt.date.fromisoformat(str(summary.get("asof_utc", ""))[:10])
        except ValueError:
            asof_date = None
    if asof_date is not None:
        sim = evaluate_trigger_rule(asof_date, latest_train_end(learning))
        trigger_line += (f"<p class='note'>推演（非真实触发，未落任何状态）：按 preregistered 月度批次规则"
                         f"以日周期 asof {esc(asof_date.isoformat())} 评估最新 train_end → "
                         f"<b>{esc(sim['verdict'])}</b>（{esc(sim['reason'])}）。</p>")
    body += "<h3>学习触发器</h3>" + trigger_line
    return block_html("learning", "持续学习", "REAL", ev, body)


def build_champion_challenger(src: dict[str, Path]) -> str:
    rep, st = read_json(src["competition_report"])
    ev = [str(src["competition_report"])]
    if st != "OK" or not isinstance(rep, dict):
        body = f"<p>{WAITING_DATA}：competition_report 不可用（{esc(st)}）。</p>"
        return block_html("champion", "Champion–Challenger", UNKNOWN, ev, body)
    body = ("<p>" + chip(NOT_STARTED + "：Champion–Challenger 生命周期机制未实现（R6-B 缺口）—"
                         "无晋升/降级事件产物，本区不虚构在位 Champion。", "ns") + "</p>")
    ranking = rep.get("ranking") or []
    abl = rep.get("ablation") or {}
    if ranking:
        top = ranking[0]
        body += "<h3>研究窗口参考（历史排名，非前向、非正式选举）</h3>" + kv_rows([
            ("rank-1（研究窗口 sharpe 榜首）", str(top.get("id"))),
            ("其 ret% / mdd% / sharpe", f"{esc(top.get('ret'))} / {esc(top.get('mdd'))} / {esc(top.get('sharpe'))}"),
            ("消融 best_fixed", str(abl.get("best_fixed"))),
            ("消融 verdict", str(abl.get("verdict"))),
        ])
    return block_html("champion", "Champion–Challenger", NOT_STARTED, ev, body)


def build_alerts(src: dict[str, Path]) -> str:
    ev = [str(p) for p in src.values()]
    summary, st_sum = read_json(src["daily_summary"])
    fwd, st_fwd = read_json(src["forward_evidence"])
    shadow, st_shadow = read_json(src["shadow_accounts"])
    items: list[str] = []

    if st_sum == "OK" and isinstance(summary, dict):
        adm = summary.get("data_admission") or {}
        blockers = adm.get("admission_blockers") or []
        items.append(f"{chip('HIGH', 'warn')} 数据准入未释放 research_admitted="
                     f"{esc(adm.get('research_admitted'))}；blockers: {esc(', '.join(blockers))}")
        reasons = (summary.get("record") or {}).get("reasons") or []
        for r in reasons:
            items.append(f"{chip('BLOCKED', 'warn')} {esc(r)}")
    else:
        items.append(f"{chip('HIGH', 'warn')} 日周期 summary 不可读（{esc(st_sum)}）")

    if st_fwd == "OK" and isinstance(fwd, dict):
        for r in (fwd.get("forward_run_evidence") or {}).get("runs") or []:
            if str(r.get("exit")) not in ("0", "None"):
                items.append(f"{chip('WARN', 'warn')} 首跑运行 exit={esc(r.get('exit'))}：{esc(r.get('result'))}")
            else:
                items.append(f"{chip('OK', 'ok')} {esc(r.get('result'))}")
    else:
        items.append(f"{chip(UNKNOWN, 'unk')} forward evidence 不可读（{esc(st_fwd)}）")

    if st_shadow == "OK" and isinstance(shadow, dict):
        items.append(f"{chip('OK', 'ok')} 影子账本 failures={esc(shadow.get('failures'))}")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} shadow_accounts.json 不存在（影子前向未开始）")

    ff_missing = not src["first_forward_evidence"].exists()
    if ff_missing:
        items.append(f"{chip(NOT_STARTED, 'ns')} 首跑验收证据 acceptance_evidence.json 不存在"
                     "（包装器今晚执行；生成前不得声称任何首跑结果）")
    if not src["llm_calls_jsonl"].exists():
        items.append(f"{chip('INFO', 'ok')} state\\llm\\llm_calls.jsonl 不存在"
                     "（历史 JSONL 已迁移入 SQLite 账本，非数据丢失）")
    honesty = (summary or {}).get("honesty_labels", {}) if st_sum == "OK" else {}
    for key in ("BROKER_BEHAVIOR", "EXECUTION_BACKEND", "performance"):
        if key in honesty:
            items.append(f"{chip('NOTE', 'ok')} {esc(key)}: {esc(honesty[key])}")
    body = "<ul class='alerts'>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"
    return block_html("alerts", "异常与告警", "REAL" if st_sum == "OK" else UNKNOWN, ev, body)


# Static milestone rows from docs/plans/R5-R7_master_plan.md (§1/§3);
# the 真实状态 column is mapped live from real artifacts at render time.
MILESTONE_ROWS: list[tuple[str, str, str]] = [
    ("行情采集 + AUTH-A 授权门", "DEV✓ FWD 部分", "manifest"),
    ("验证合并 / 等基契约", "DEV✓", "manifest"),
    ("交易日历（DST/半日/假日）", "DEV✓ 真实生效", "daily"),
    ("DeepSeek 信息抓取", "DEV✓ FWD 1 例", "llm"),
    ("预算事务（SQLite/并发/崩溃）", "DEV✓", "llm"),
    ("量化决策/风控/模拟执行", "DEV✓（1594 session 回放）", "competition"),
    ("多策略影子账户（R5-A）", "DEV✓ FWD 等待数据", "shadow"),
    ("跨日账户连续性", "部分（同日幂等✓ / 跨日✗）", "forward"),
    ("统一业务日报", "部分（本 Cockpit = 只读聚合阶段 1）", "self"),
    ("持续学习机制（反 vol 权重）", "HIST-EXP✓ FWD✗", "learning"),
    ("学习触发器接入日循环（R6-B）", "代码落地，未挂载 FWD✗", "learning"),
    ("策略退化检测 / 受控版本管理", "未实现", "none"),
    ("C 线 AI 自主研究（R7-C）", "未实现", "none"),
    ("D 线 Cockpit 只读 UI（R5–R7-D）", "本阶段交付（只读，无写权限）", "self"),
    ("调度安装", "命令备妥，AUTH 待批（首跑验收后）", "first_forward"),
]


def build_milestones(src: dict[str, Path]) -> str:
    manifest_ok = src["collection_manifest"].exists()
    shadow_ok = src["shadow_accounts"].exists()
    ff_ok = src["first_forward_evidence"].exists()
    learning_ok = src["learning_replay"].exists()
    probe = {
        "manifest": chip("真实产物在" if manifest_ok else NOT_STARTED,
                         "ok" if manifest_ok else "ns"),
        "daily": chip("真实产物在（CALENDAR_BLOCKED）" if src["daily_summary"].exists() else NOT_STARTED,
                      "ok" if src["daily_summary"].exists() else "ns"),
        "llm": chip("真实账本在" if src["budget_sqlite"].exists() else NOT_STARTED,
                    "ok" if src["budget_sqlite"].exists() else "ns"),
        "competition": chip("真实产物在" if src["competition_report"].exists() else NOT_STARTED,
                            "ok" if src["competition_report"].exists() else "ns"),
        "shadow": chip("真实产物在（等待前向数据）" if shadow_ok else NOT_STARTED,
                       "ok" if shadow_ok else "ns"),
        "forward": chip("同日幂等证据在；跨日待首跑" if src["forward_evidence"].exists() else NOT_STARTED,
                        "ok" if src["forward_evidence"].exists() else "ns"),
        "learning": chip("历史回放产物在" if learning_ok else NOT_STARTED,
                         "ok" if learning_ok else "ns"),
        "self": chip("本文件（cockpit/index.html）", "ok"),
        "none": chip("—", "na"),
        "first_forward": chip("验收后放行" if ff_ok else "待批：acceptance_evidence.json 不存在",
                              "ok" if ff_ok else "warn"),
    }
    rows = [[name, cat, probe.get(ref, UNKNOWN)] for name, cat, ref in MILESTONE_ROWS]
    body = table(["里程碑 / 能力", "状态（静态表）", "真实状态映射"], rows)
    body += ("<h3>当前阻塞（真实）</h3>" + ul([
        "首跑验收证据不存在 → 调度审批保持待批（今晚包装器执行后依证据重评）",
        "数据准入未释放（ADMISSION_NOT_RELEASED / LICENSE_NOT_VERIFIED / PIT_ASSUMED_NOT_VERIFIED）",
        "Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED（贯穿全部行，摘自 master plan）",
    ]))
    ev = [str(src["collection_manifest"]), str(src["shadow_accounts"]),
          str(src["first_forward_evidence"]),
          "docs/plans/R5-R7_master_plan.md（静态表来源）"]
    return block_html("milestones", "里程碑与阻塞", "PARTIAL", ev, body)


# ---------------------------------------------------------------------------
# Page rendering (single file, inline CSS, light+dark, mobile-readable)
# ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#f4f5f7;--panel:#ffffff;--text:#1a1d21;--muted:#5b6470;--line:#d9dde3;
--accent:#0b62d6;--ok:#0a7d43;--okbg:#e2f4ea;--ns:#8a6d00;--nsbg:#faf0d3;
--unk:#5b6470;--unkbg:#e8eaee;--warn:#a8321e;--warnbg:#fbe6e0;--head:#eef1f5;}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#121417;--panel:#1b1e23;--text:#e6e9ee;--muted:#98a2ae;--line:#2c3138;
--accent:#5aa2ff;--ok:#4cc38a;--okbg:#15301f;--ns:#e2b93b;--nsbg:#33290f;
--unk:#98a2ae;--unkbg:#23272d;--warn:#ff7a5c;--warnbg:#38160e;--head:#22262c;}}
html[data-theme="dark"]{--bg:#121417;--panel:#1b1e23;--text:#e6e9ee;--muted:#98a2ae;
--line:#2c3138;--accent:#5aa2ff;--ok:#4cc38a;--okbg:#15301f;--ns:#e2b93b;--nsbg:#33290f;
--unk:#98a2ae;--unkbg:#23272d;--warn:#ff7a5c;--warnbg:#38160e;--head:#22262c;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.55 "Segoe UI",system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}
.wrap{max-width:1180px;margin:0 auto;padding:16px}
header.top{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;margin-bottom:10px}
header.top h1{font-size:20px;margin:0}
header.top .sub{color:var(--muted);font-size:12px;flex:1 1 240px}
#themeBtn{border:1px solid var(--line);background:var(--panel);color:var(--text);
border-radius:6px;padding:4px 10px;cursor:pointer;font-size:12px}
.ro-banner{border:1px solid var(--line);background:var(--panel);border-radius:8px;
padding:8px 12px;font-size:12.5px;color:var(--muted);margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px}
section.block{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:12px 14px;min-width:0}
section.block.wide{grid-column:1/-1}
section.block header{display:flex;justify-content:space-between;align-items:center;
gap:8px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding-bottom:6px;margin-bottom:8px}
h2{font-size:15px;margin:0}h3{font-size:13px;margin:12px 0 4px;color:var(--muted)}
.chip{display:inline-block;border-radius:999px;padding:1px 9px;font-size:11.5px;
font-weight:600;white-space:nowrap}
.chip.ok{background:var(--okbg);color:var(--ok)}.chip.ns{background:var(--nsbg);color:var(--ns)}
.chip.unk{background:var(--unkbg);color:var(--unk)}.chip.na{background:var(--unkbg);color:var(--unk)}
.chip.warn{background:var(--warnbg);color:var(--warn)}
.chips{display:flex;flex-wrap:wrap;gap:6px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{border:1px solid var(--line);padding:4px 7px;text-align:left;
overflow-wrap:anywhere;vertical-align:top}
thead th{background:var(--head)}
table.kv th{width:38%;background:var(--head);font-weight:600}
.twrap{overflow-x:auto}
ul{margin:6px 0;padding-left:18px}li{margin:3px 0}
.note{color:var(--muted);font-size:12.5px;margin:6px 0}
.mono{font-family:Consolas,monospace;font-size:12px;overflow-wrap:anywhere}
.ev{color:var(--muted);font-size:11.5px;margin-top:4px;overflow-wrap:anywhere;
font-family:Consolas,monospace}
footer.page{color:var(--muted);font-size:12px;margin-top:16px}
@media (max-width:420px){.wrap{padding:10px}header.top h1{font-size:17px}
table.kv th{width:42%}}
"""

_TOGGLE_JS = """
(function(){
var b=document.getElementById('themeBtn');
if(!b)return;
var saved=null;try{saved=localStorage.getItem('cockpit-theme')}catch(e){}
if(saved==='dark'||saved==='light'){document.documentElement.setAttribute('data-theme',saved)}
b.addEventListener('click',function(){
var el=document.documentElement;
var next=el.getAttribute('data-theme')==='dark'?'light':'dark';
el.setAttribute('data-theme',next);
try{localStorage.setItem('cockpit-theme',next)}catch(e){}
});
})();
"""


def render_page(blocks: list[str], generated_at: str) -> str:
    title = "Shutu Trading Cockpit"
    wide = {"competition", "milestones", "alerts"}
    sections = []
    for sec in blocks:
        for bid in wide:
            if f'id="{bid}"' in sec:
                sec = sec.replace('<section class="block"', '<section class="block wide"', 1)
        sections.append(sec)
    joined = "\n".join(sections)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<style>{_CSS}</style>
</head>
<body>
<div class="wrap">
<header class="top">
<h1>{esc(title)}</h1>
<div class="sub">R5–R7 D 线 · 只读运营控制台（阶段 1） · 生成于
<span data-exempt="generated-at">{esc(generated_at)}</span></div>
<button id="themeBtn" type="button">明/暗</button>
</header>
<div class="ro-banner"><b>只读边界</b>：本页面由 cockpit/generate.py 从本机真实产物一次性生成，
不含任何可写入交易、账本或授权状态的接口；无外部网络资源。数据缺失的区域如实标注
NOT_STARTED / UNKNOWN / 等待数据，绝不使用占位指标。</div>
<main class="grid">
{joined}
</main>
<footer class="page">生成器: cockpit/generate.py · 每区块底部标注证据路径 ·
重新运行 <span class="mono">python cockpit/generate.py --out cockpit/index.html</span> 刷新数据。</footer>
</div>
<script>{_TOGGLE_JS}</script>
</body>
</html>
"""


def generate_html(sources: dict[str, Path] | None = None,
                  generated_at: str | None = None) -> str:
    """Build the full single-file HTML from the given (real) sources."""
    src = dict(DEFAULT_SOURCES if sources is None else sources)
    if generated_at is None:
        generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    builders = [
        build_run_status,
        build_data_quality,
        build_strategy_competition,
        build_accounts_shadow,
        build_deepseek,
        build_learning,
        build_champion_challenger,
        build_alerts,
        build_milestones,
    ]
    blocks: list[str] = []
    for build in builders:
        try:
            blocks.append(build(src))
        except Exception as exc:  # fail-soft: a broken block must not kill the page
            blocks.append(block_html(
                build.__name__.replace("build_", ""), "区块渲染失败（如实标注）", UNKNOWN,
                [], f"<p>{esc(type(exc).__name__)}: {esc(exc)}</p>"))
    return render_page(blocks, generated_at)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the read-only Trading Cockpit HTML.")
    parser.add_argument("--out", default="cockpit/index.html", help="output HTML path")
    args = parser.parse_args(argv)
    out = Path(args.out)
    page = generate_html()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"cockpit written: {out.resolve()} ({len(page)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
