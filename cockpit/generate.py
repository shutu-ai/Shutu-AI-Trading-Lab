"""Trading Cockpit — read-only operations console generator (R5-R7 D线, phase 2).

Read-only contract (hard constraint):
- This module ONLY reads real artifacts (JSON via open(...,"r"), SQLite via
  ``mode=ro`` URIs) and writes exactly one file: the generated HTML report.
- It never writes to trading state, ledgers, authorization state, or any
  state path. It does not import oms/risk/broker/business modules;
  it is a standalone stdlib-only consumer of on-disk evidence, plus its
  two cockpit siblings: discovery.py (artifact discovery + fail-soft
  readers) and page.py (HTML helpers + page skeleton).

Latest-run discovery contract (phase 2):
- No run directory is ever hardcoded. discovery.py scans the runs /
  merged / updates trees, parses the timestamp out of each directory name,
  and resolves the newest artifact-bearing candidate. Directory rotation
  therefore can never show stale state as current: every block labels the
  exact run directory it renders, and a newer incomplete run directory
  (no summary.json yet) is disclosed in the alerts block.
- Missing artifacts render NOT_STARTED / UNKNOWN — never placeholders,
  never a crash.

Honesty contract:
- Every displayed value comes verbatim from a real artifact, or is a count
  derived from a real artifact, or is a preregistered-rule derivation that
  is explicitly labelled as a simulation (推演). Missing files render
  NOT_STARTED / UNKNOWN blocks — never placeholder numbers.

Phase 3 additions:
- heartbeat block: filesystem mtimes (real metadata) of daily_state.json and
  the newest forward evidence, plus the daily cycle counters; the declared
  staleness rule (>HEARTBEAT_STALE_HOURS without any update renders STALE,
  last mtime disclosed) is labelled on the page. Timestamps render through
  discovery.mtime_iso so they are byte-identical to the cited metadata.
- degradation block: state/learning/degradation_daily.json is shown ONLY
  when it exists; the versions register's degradation fields render as
  OK / DEGRADED / NOT_EVALUABLE chips; a register without the fields is
  UNKNOWN — no invented status.
- champion block upgrade: state/learning/challenger.json is the real
  champion-challenger competition record (status + both Sharpes + the
  verbatim no-auto-promotion note); missing file = NOT_STARTED.
- R7 research block: the repo's artifacts/evidence/r7 append-only registry
  (hypotheses/experiments) and the newest cycle report's
  next_research_inputs — hypotheses, verdicts, failure reasons, and the
  next-round direction, all verbatim.
- report-index block: every report.html / research.html under the runs root
  with its mtime, newest first, linked by a RELATIVE href so the page opens
  them on this machine.
- post_run_refresh.ps1 (separate file) reuses refresh.ps1 for flow wiring.

Usage:
    python cockpit/generate.py --out cockpit/index.html
    pwsh -File cockpit/refresh.ps1     (regenerate + open)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

try:
    from discovery import (  # noqa: F401  (re-exported for tests/cli)
        SOURCE_KEYS,
        auth_a_day_usage,
        discover_sources,
        mtime_iso,
        read_daily_requests_ro,
        read_json,
        read_jsonl,
        read_sqlite_rows_ro,
    )
    from page import (  # noqa: F401  (re-exported)
        block_html,
        chip,
        esc,
        kv_rows,
        render_page,
        status_chip,
        table,
        ul,
    )
except ImportError:  # unusual invocation modes: make this script's dir importable
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from discovery import (  # noqa: F401
        SOURCE_KEYS,
        auth_a_day_usage,
        discover_sources,
        mtime_iso,
        read_daily_requests_ro,
        read_json,
        read_jsonl,
        read_sqlite_rows_ro,
    )
    from page import (  # noqa: F401
        block_html,
        chip,
        esc,
        kv_rows,
        render_page,
        status_chip,
        table,
        ul,
    )

__all__ = [
    "SOURCE_KEYS",
    "generate_html",
    "read_daily_requests_ro",
    "auth_a_day_usage",
    "heartbeat_verdict",
    "main",
]

NOT_STARTED = "NOT_STARTED"
UNKNOWN = "UNKNOWN"
WAITING_DATA = "等待数据"

# Preregistered learning-trigger constants (mirrors the strategy-learning
# trigger module — pure function, no state).
TRIGGER_MIN_GAP_DAYS = 28

# Heartbeat staleness rule (declared here, labelled on the page): no
# daily-state / forward-evidence update for more than this many hours is
# STALE. Strictly greater — exactly 48h is not yet stale.
HEARTBEAT_STALE_HOURS = 48

# Display cap for the historical report index (the total count is always
# disclosed next to it — nothing is silently hidden).
REPORT_INDEX_CAP = 50


# ---------------------------------------------------------------------------
# Preregistered learning-trigger derivation (labelled 推演, never persisted)
# ---------------------------------------------------------------------------


def evaluate_trigger_rule(today: dt.date, last_train_end: dt.date | None,
                          *, min_gap_days: int = TRIGGER_MIN_GAP_DAYS) -> dict[str, str]:
    """Mirror of the preregistered monthly-batch rule (read-only derivation)."""
    if last_train_end is None:
        return {"verdict": "DUE", "reason": "NEVER_TRAINED: no recorded training month exists"}
    gap = (today - last_train_end).days
    if gap >= min_gap_days:
        return {"verdict": "DUE",
                "reason": f"MONTHLY_BATCH_DUE:{gap}d since last training ({last_train_end.isoformat()}) >= {min_gap_days}d"}
    return {"verdict": "NOT_DUE",
            "reason": f"MONTHLY_BATCH_NOT_DUE:{gap}d since last training ({last_train_end.isoformat()}) < {min_gap_days}d"}


def latest_train_end(state: dict) -> dt.date | None:
    versions = state.get("versions") or []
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
# Small local helpers
# ---------------------------------------------------------------------------


def _exists(path) -> bool:
    return path is not None and Path(path).exists()


def _slot(path, pattern: str) -> str:
    """Evidence-path string for a source slot (pattern text when undiscovered)."""
    return str(path) if path is not None else pattern


def _mtime_ts(path) -> float | None:
    """Filesystem mtime as an epoch float, or None when unstattable."""
    if path is None:
        return None
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def heartbeat_verdict(latest_mtime_ts: float | None, now_ts: float,
                      *, stale_hours: float = HEARTBEAT_STALE_HOURS) -> str:
    """The declared staleness rule (pure): more than ``stale_hours`` since
    the newest update is STALE; exactly-at-threshold is not yet stale;
    no data at all is NOT_STARTED."""
    if latest_mtime_ts is None:
        return NOT_STARTED
    if (now_ts - latest_mtime_ts) > stale_hours * 3600.0:
        return "STALE"
    return "FRESH"


def _status_kind(status: str) -> str:
    """Chip colour for status vocabularies (degradation / challenger)."""
    if status in ("OK", "CHALLENGER_LEADING"):
        return "ok"
    if status in ("DEGRADED", "INCUMBENT_LEADING"):
        return "warn"
    if status in ("NOT_EVALUABLE", "INSUFFICIENT_DATA"):
        return "ns"
    return "unk"


# ---------------------------------------------------------------------------
# Block builders (each returns rendered <section> HTML)
# ---------------------------------------------------------------------------


def build_run_status(src: dict) -> str:
    run_dir = src["daily_run_dir"]
    summary, st_sum = read_json(src["daily_summary"])
    state, st_state = read_json(src["daily_state"])
    fwd, st_fwd = read_json(src["forward_evidence"])
    ff_ev, st_ff = read_json(src["first_forward_evidence"])
    ff_dir = src["first_forward_dir"]
    ev = [
        _slot(src["daily_summary"], "runs/daily_*/summary.json（未发现运行目录）"),
        _slot(src["daily_state"], "state/daily_r4/daily_state.json"),
        _slot(src["forward_evidence"], "state/daily_r4/forward_evidence_*.json（未发现）"),
        _slot(src["first_forward_evidence"],
              "runs/first_forward_*/acceptance_evidence.json（未发现）"),
    ]
    if st_sum != "OK" or not isinstance(summary, dict):
        body = ("<p>" + chip(NOT_STARTED, "ns")
                + " 未发现任何 daily_* / forward_run_* 运行目录带 summary.json"
                "（目录轮转后本区永远跟随最新运行；缺失即如实标注，绝不显示旧运行状态）。"
                f"读取状态：{esc(st_sum)}。</p>")
        return block_html("run-status", "运行状态 / 任务进度", NOT_STARTED, ev, body)

    record = summary.get("record") or {}
    rows: list[tuple[str, object]] = [
        ("运行目录（最新发现）", f"<span class='mono'>{esc(Path(run_dir).name)}</span>"),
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

    body += "<h3>前向运行证据（真实时钟）</h3>"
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
        body += (f"<p>{chip(UNKNOWN, 'unk')} forward_evidence_*.json 不存在"
                 f"（{esc(st_fwd)}）。</p>")

    if st_ff == "OK":
        body += "<p>首跑验收证据已存在（acceptance_evidence.json）。</p>"
    else:
        wrapper = "run.ps1 已就绪" if (ff_dir and (Path(ff_dir) / "run.ps1").exists()) \
            else "未发现 first_forward_* 目录"
        body += (f"<p>{chip(NOT_STARTED, 'ns')} 首跑验收证据 acceptance_evidence.json 不存在"
                 f"（{esc(wrapper)}）。文件生成前本区不显示任何运行结果。</p>")

    honesty = summary.get("honesty_labels") or {}
    if honesty:
        body += "<h3>诚实性标注（原文）</h3>" + table(
            ["label", "value"], [[k, str(v)] for k, v in sorted(honesty.items())])
    return block_html("run-status", "运行状态 / 任务进度", "REAL", ev, body)


def build_heartbeat(src: dict) -> str:
    """Heartbeat: filesystem mtimes of the daily state machine and the newest
    forward evidence + cycle counters, with the declared 48h staleness rule.
    mtimes are real filesystem metadata rendered via the shared mtime_iso
    helper; STALE discloses the last update time."""
    state, st_state = read_json(src["daily_state"])
    state_ts = _mtime_ts(src["daily_state"])
    fwd_ts = _mtime_ts(src["forward_evidence"])
    fwd_iso = mtime_iso(src["forward_evidence"])
    state_iso = mtime_iso(src["daily_state"])
    ev = [
        _slot(src["daily_state"], "state/daily_r4/daily_state.json"),
        _slot(src["forward_evidence"], "state/daily_r4/forward_evidence_*.json（未发现）"),
        "mtime 来源：文件系统元数据（UTC），由 discovery.mtime_iso 统一渲染",
    ]
    body = "<h3>日循环状态机</h3>"
    if state_iso is not None:
        body += kv_rows([
            ("daily_state.json 最后更新（mtime）", state_iso),
        ])
        if st_state == "OK" and isinstance(state, dict):
            body += kv_rows([
                ("cycle_counter", str(state.get("cycle_counter"))),
                ("completed_cycles", str(len(state.get("completed_cycles") or []))),
                ("blocked_cycles", str(len(state.get("blocked_cycles") or []))),
                ("halted", str(state.get("halted"))),
                ("strategy_version", state.get("strategy_version")),
            ])
        else:
            body += (f"<p>{chip(UNKNOWN, 'unk')} 文件存在但不可解析"
                     f"（{esc(st_state)}）。</p>")
    else:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} daily_state.json 不存在"
                 " — 日循环状态机尚未产出。</p>")

    body += "<h3>前向证据</h3>"
    if fwd_iso is not None:
        name = Path(src["forward_evidence"]).name
        body += kv_rows([
            ("forward evidence（最新）", f"<span class='mono'>{esc(name)}</span>"),
            ("最后更新（mtime）", fwd_iso),
        ])
    else:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} forward_evidence_*.json 不存在"
                 "。</p>")

    latest_ts = max((t for t in (state_ts, fwd_ts) if t is not None),
                    default=None)
    verdict = heartbeat_verdict(latest_ts, dt.datetime.now(dt.timezone.utc)
                                .timestamp())
    if verdict == "STALE":
        last_iso = state_iso if (
            state_ts is not None and (fwd_ts is None or state_ts >= fwd_ts)
        ) else fwd_iso
        chip_html = chip(f"STALE (last: {last_iso})", "warn")
    elif verdict == "FRESH":
        chip_html = chip("FRESH", "ok")
    else:
        chip_html = chip(NOT_STARTED, "ns")
    body = ("<h3>心跳判定</h3><p>" + chip_html +
            f" <span class='note'>规则（声明式）：最新更新距今 &gt;"
            f"{esc(HEARTBEAT_STALE_HOURS)}h 判 STALE；无任何数据显示"
            f" {NOT_STARTED}。判定基于生成时刻的真实时钟与文件 mtime。</span></p>"
            + body)
    label = "REAL" if latest_ts is not None else NOT_STARTED
    return block_html("heartbeat", "心跳与最后更新", label, ev, body)


def build_data_quality(src: dict) -> str:
    manifest, st = read_json(src["collection_manifest"])
    merged_dir = src["merged_dir"]
    ev = [
        _slot(src["collection_manifest"],
              "data/merged/*/collection_manifest.json（未发现）"),
        _slot(src["daily_requests_sqlite"], "state/market_data/daily_requests.sqlite3"),
    ]
    if st != "OK" or not isinstance(manifest, dict):
        body = (f"<p>{WAITING_DATA}：未发现任何 merged/* 目录带 collection_manifest.json"
                f"（{esc(st)}）。</p>")
    else:
        win = manifest.get("window") or {}
        sym_rows = [
            [sym, str(info.get("row_count")), str(info.get("bars_sha256"))[:16] + "…"]
            for sym, info in sorted((manifest.get("symbols") or {}).items())
        ]
        body = kv_rows([
            ("最新合并目录", f"<span class='mono'>{esc(Path(merged_dir).name)}</span>"),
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

    # merge inputs disclosure (which updates were merged into this view)
    mrep, st_mrep = read_json(src["merge_report"])
    if st_mrep == "OK" and isinstance(mrep, dict):
        inp_rows = [
            [str(i.get("role")), str(i.get("path")), str(i.get("rows"))]
            for i in (mrep.get("inputs") or [])
        ]
        body += "<h3>合并输入（本次视图由哪些目录合并而来）</h3>"
        body += table(["role", "path", "rows"], inp_rows)
        body += kv_rows([
            ("merge tool", mrep.get("tool")),
            ("conflicts", str(len(mrep.get("conflicts") or []))),
        ])

    # latest incremental updates directory
    upd = src["updates_dir"]
    if upd is None:
        body += (f"<p class='note'>{chip(NOT_STARTED, 'ns')} 未发现 data/updates/* 增量更新目录。</p>")
    else:
        um, st_um = read_json(src["update_manifest"])
        upd_kv = [("最新增量更新目录", f"<span class='mono'>{esc(Path(upd).name)}</span>")]
        if st_um == "OK" and isinstance(um, dict):
            upd_kv.append(("update_manifest admission",
                           str((um.get("admission") or {}).get("status"))))
            sym_counts = ", ".join(
                f"{k}={v.get('row_count')}"
                for k, v in sorted((um.get("symbols") or {}).items()))
            if sym_counts:
                upd_kv.append(("增量行数", sym_counts))
        else:
            upd_kv.append(("update_manifest", UNKNOWN + f"（{esc(st_um)}）"))
        body += "<h3>增量更新</h3>" + kv_rows(upd_kv)

    # AUTH-A per-trading-day GET counter (read-only)
    body += "<h3>AUTH-A 每日 GET 计数（SQLite 账本，mode=ro 只读）</h3>"
    req_rows, st_req = read_daily_requests_ro(src["daily_requests_sqlite"])
    if st_req != "OK":
        body += (f"<p>{chip(NOT_STARTED, 'ns')} daily_requests.sqlite3 不存在"
                 f"（{esc(st_req)}）— AUTH-A 日计数账本尚未建立。</p>")
    else:
        usage = auth_a_day_usage(req_rows)
        usage_rows = [
            [g["ref"], g["trading_day"], str(g["reserved_rows"]),
             str(g["completed_rows"]), str(g["used"])]
            for g in usage
        ]
        body += table(["ref", "trading_day", "RESERVED 行", "COMPLETED 行", "计入 GET 数"],
                      usage_rows)
        body += ("<p class='note'>计数规则与账本 used() 一致（保守计数）：RESERVED"
                 "（在途/中止/崩溃）按全额请求计入，COMPLETED 按实际花费计入；"
                 "全部行通过只读 URI 读取。</p>")
    return block_html("data-quality", "行情与数据质量", "REAL" if st == "OK" else UNKNOWN, ev, body)


def build_strategy_competition(src: dict) -> str:
    rep, st = read_json(src["competition_report"])
    ev = [_slot(src["competition_report"],
                "runs/*_competition_*/competition_report.json（未发现）")]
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


def build_accounts_shadow(src: dict) -> str:
    shadow, st = read_json(src["shadow_accounts"])
    ev = [_slot(src["shadow_accounts"], "runs/shadow/shadow_accounts.json")]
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


def build_deepseek(src: dict) -> str:
    auth, st_auth = read_json(src["auth_states"])
    budget_rows, st_budget = read_sqlite_rows_ro(src["budget_sqlite"])
    calls_rows, st_calls = read_sqlite_rows_ro(src["llm_calls_sqlite"])
    jsonl_rows, st_jsonl = read_jsonl(src["llm_calls_jsonl"])
    legacy_rows, st_legacy = read_jsonl(src["legacy_llm_jsonl"])
    ev = [
        _slot(src["auth_states"], "state/llm/auth_states.json"),
        _slot(src["budget_sqlite"], "state/llm/budget.sqlite3"),
        _slot(src["llm_calls_sqlite"], "state/llm/llm_calls.sqlite3"),
        _slot(src["llm_calls_jsonl"], "state/llm/llm_calls.jsonl（已迁移入 SQLite）"),
        _slot(src["legacy_llm_jsonl"], "runs/cline-first-run-*/llm_calls.jsonl（未发现）"),
    ]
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
        body += ("<p class='note'>state/llm/llm_calls.jsonl 不存在：历史 JSONL 已迁移入 SQLite 账本"
                 "（迁移来源见上首行 note）。</p>")
    if st_legacy == "OK" and legacy_rows:
        first = legacy_rows[0]
        body += kv_rows([
            ("历史真实调用（cline 首跑）", f"{esc(first.get('provider_id'))} / {esc(first.get('model'))}"),
            ("finish_reason", str(first.get("finish_reason"))),
            ("prompt_bytes", str(first.get("prompt_bytes"))),
        ])
    if _exists(src["legacy_fetch_report"]):
        body += ("<p class='ev'>补充证据: " + esc(str(src['legacy_fetch_report'])) + "</p>")
    label = "REAL" if (st_auth == "OK" or st_budget == "OK") else UNKNOWN
    return block_html("deepseek", "DeepSeek 状态", label, ev, body)


def _render_note(note: dict) -> str:
    """Render a degradation note dict (whatever fields the producer wrote)
    without inventing structure: status chips, scalar kv rows, string lists
    as ul, and lists of dicts as a verbatim table (union of keys)."""
    out = ""
    status = note.get("status")
    if status is not None:
        out += f"<p>{chip(str(status), _status_kind(str(status)))}</p>"
    skip = {"status"}
    scalars: list[tuple[str, object]] = []
    lists: list[tuple[str, list]] = []
    for k in sorted(note.keys()):
        if k in skip:
            continue
        v = note[k]
        if isinstance(v, list):
            lists.append((k, v))
        elif isinstance(v, dict):
            scalars.append((k, json.dumps(v, ensure_ascii=False, sort_keys=True)))
        else:
            scalars.append((k, v))
    if scalars:
        out += kv_rows([(k, v) for k, v in scalars])
    for k, v in lists:
        if v and all(isinstance(i, str) for i in v):
            out += f"<p class='note'>{esc(k)}（原文）:</p>" + ul(v)
        elif v and all(isinstance(i, dict) for i in v):
            keys = sorted({str(kk) for row in v for kk in row})
            rows = []
            for row in v:
                cells = []
                for kk in keys:
                    cell = row.get(kk)
                    if kk == "status" and cell is not None:
                        cells.append(chip(str(cell), _status_kind(str(cell))))
                    elif isinstance(cell, (dict, list)):
                        cells.append(json.dumps(cell, ensure_ascii=False,
                                                sort_keys=True))
                    else:
                        cells.append(cell if cell is not None else "—")
                rows.append(cells)
            out += f"<p class='note'>{esc(k)}（逐条，字段原文）:</p>" + table(keys, rows)
        else:
            out += kv_rows([(k, json.dumps(v, ensure_ascii=False))])
    return out


def build_degradation(src: dict) -> str:
    """Learning degradation display: degradation_daily.json is shown ONLY
    when the file exists; the versions register's degradation fields render
    as OK / DEGRADED / NOT_EVALUABLE chips. Nothing here invents a status:
    a register that predates the degradation fields is UNKNOWN."""
    deg, st_deg = read_json(src["degradation_daily"])
    reg, st_reg = read_json(src["learning_versions"])
    ev = [
        _slot(src["degradation_daily"], "state/learning/degradation_daily.json"),
        _slot(src["learning_versions"], "state/learning/versions.json"),
        "src/trading_lab/strategy_learning/daily_loop.py（degradation 词汇表来源，只读引用）",
    ]
    body = "<h3>degradation_daily.json（存在才显示）</h3>"
    has_deg_file = st_deg == "OK" and isinstance(deg, dict)
    if has_deg_file:
        body += _render_note(deg)
    else:
        body += (f"<p class='note'>{chip('未产出', 'ns')} 文件不存在"
                 f"（{esc(st_deg)}）——本子区只在真实文件存在时显示，绝不虚构。</p>")

    body += "<h3>当前版本退化（versions.json degradation 字段）</h3>"
    reg_status = NOT_STARTED
    if st_reg == "OK" and isinstance(reg, dict):
        last = reg.get("degradation_last")
        if isinstance(last, dict) and last:
            body += _render_note(last)
            reg_status = "REAL"
        else:
            body += (f"<p>{chip(UNKNOWN, 'unk')} 登记存在但尚无任何退化评估字段"
                     "（登记早于退化评估上线，或尚未触发评估）— 不虚构状态。</p>")
            reg_status = UNKNOWN
        # per-version attached degradation, if any
        attached = [(v.get("version"), v.get("train_end"),
                     (v.get("degradation") or {}).get("status"))
                    for v in (reg.get("versions") or [])
                    if isinstance(v, dict) and isinstance(v.get("degradation"), dict)]
        if attached:
            rows = [[str(v or UNKNOWN), str(t or UNKNOWN),
                     chip(str(s), _status_kind(str(s)))] for v, t, s in attached]
            body += "<h3>按版本登记的退化评估</h3>" + \
                table(["version", "train_end", "status"], rows)
    else:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} versions.json 不存在"
                 f"（{esc(st_reg)}）— 学习登记尚未产出，无退化状态可显示。</p>")

    label = "REAL" if (has_deg_file or reg_status == "REAL") \
        else (UNKNOWN if reg_status == UNKNOWN else NOT_STARTED)
    return block_html("degradation", "学习退化", label, ev, body)


def build_learning(src: dict) -> str:
    reg, st_reg = read_json(src["learning_versions"])
    replay, st_rep = read_json(src["learning_replay"])
    summary, st_sum = read_json(src["daily_summary"])
    ev = [
        _slot(src["learning_versions"], "state/learning/versions.json"),
        _slot(src["learning_replay"],
              "runs/*_learning_*/learning_replay.json（未发现）"),
        "src/trading_lab/strategy_learning/trigger.py（preregistered 规则，只读引用）",
    ]
    body = ""

    # 1) real forward registry (written only by the daily learning flow)
    body += "<h3>学习登记（versions.json，日循环真实产物）</h3>"
    if st_reg == "OK" and isinstance(reg, dict):
        reg_last = latest_train_end(reg)
        body += kv_rows([
            ("登记状态", chip("存在", "ok")),
            ("schema", reg.get("schema")),
            ("learning_method", reg.get("learning_method")),
            ("版本数", str(len(reg.get("versions") or []))),
            ("最新 train_end", reg_last.isoformat() if reg_last else WAITING_DATA),
        ])
    else:
        body += (f"<p>{chip(NOT_STARTED, 'ns')} 学习登记 versions.json 不存在（{esc(st_reg)}）—"
                 "日学习流程尚未产出真实登记；NOT_DUE 评估不写任何状态，故缺失属如实状态而非数据丢失。</p>")

    # 2) historical replay evidence (discovered latest *_learning_* run)
    body += "<h3>历史因果回放（研究窗口，非前向）</h3>"
    if st_rep == "OK" and isinstance(replay, dict):
        last = (replay.get("versions") or [{}])[-1] if replay.get("versions") else {}
        body += kv_rows([
            ("状态机当前态", chip(str(replay.get("learning_status")), "ok")),
            ("版本数", str(replay.get("version_count"))),
            ("判定", str(replay.get("verdict"))),
            ("method", replay.get("method")),
            ("baseline_total_return_pct", str(replay.get("baseline_total_return_pct"))),
            ("learned_blend_total_return_pct", str(replay.get("learned_blend_total_return_pct"))),
            ("最新版本", f"{esc(last.get('version'))}（train_end {esc(last.get('train_end'))}）"),
        ])
        body += "<p class='note'>" + esc(replay.get("causal_note")) + "</p>"
    else:
        body += f"<p>{WAITING_DATA}：learning_replay 不可用（{esc(st_rep)}）。</p>"

    # 3) trigger: real mount status + labelled rule simulation
    trigger_line = ("<p>触发器已挂载日循环（-Learning，fail-soft）；真实前向学习版本"
                    "仅在登记出现版本后才存在。</p>")
    last_end = latest_train_end(reg) if st_reg == "OK" and isinstance(reg, dict) else None
    end_source = "登记" if last_end is not None else None
    if last_end is None and st_rep == "OK" and isinstance(replay, dict):
        last_end = latest_train_end(replay)
        end_source = "历史回放" if last_end is not None else None
    asof_date = None
    if st_sum == "OK" and isinstance(summary, dict):
        try:
            asof_date = dt.date.fromisoformat(str(summary.get("asof_utc", ""))[:10])
        except ValueError:
            asof_date = None
    if asof_date is not None and end_source is not None:
        sim = evaluate_trigger_rule(asof_date, last_end)
        trigger_line += (f"<p class='note'>推演（非真实触发，未落任何状态）：按 preregistered 月度批次规则"
                         f"以日循环 asof {esc(asof_date.isoformat())} 对{esc(end_source)}最新 train_end"
                         f"（{esc(last_end.isoformat())}）评估 → "
                         f"<b>{esc(sim['verdict'])}</b>（{esc(sim['reason'])}）。</p>")
    elif asof_date is not None:
        trigger_line += (f"<p class='note'>推演缺输入：无任何已记录 train_end（登记与回放均缺失）。"
                         f"若按规则评估将是 DUE/NEVER_TRAINED，但本页不以推演代替真实状态。</p>")
    body += "<h3>学习触发器</h3>" + trigger_line
    label = "REAL" if (st_reg == "OK" or st_rep == "OK") else UNKNOWN
    return block_html("learning", "持续学习", label, ev, body)


def build_champion_challenger(src: dict) -> str:
    """Champion-Challenger: the real competition record
    (state/learning/challenger.json) when it exists — status chip
    (CHALLENGER_LEADING / INCUMBENT_LEADING / INSUFFICIENT_DATA), both
    Sharpes, and the verbatim no-auto-promotion note; the record only
    JUDGES, promotion stays prohibited. Missing file = NOT_STARTED (with
    the research-window ranking kept as labelled reference only)."""
    ch, st_ch = read_json(src["challenger_state"])
    rep, st = read_json(src["competition_report"])
    ev = [
        _slot(src["challenger_state"], "state/learning/challenger.json"),
        _slot(src["competition_report"],
              "runs/*_competition_*/competition_report.json（未发现）"),
    ]
    body = ""
    label = UNKNOWN
    if st_ch == "OK" and isinstance(ch, dict):
        label = "REAL"
        status = str(ch.get("status") or UNKNOWN)
        challenger = ch.get("challenger") or {}
        incumbent = ch.get("incumbent") or {}
        body += ("<h3>实际竞争（challenger.json，日循环真实记录）</h3>"
                 + kv_rows([
                     ("竞争状态", chip(status, _status_kind(status))),
                     ("challenger", f"{esc(challenger.get('id'))}"
                      f"（version {esc(challenger.get('version'))}）"),
                     ("challenger sharpe", esc(challenger.get("sharpe"))
                      if challenger.get("sharpe") is not None else WAITING_DATA),
                     ("incumbent", esc(incumbent.get("id"))),
                     ("incumbent sharpe", esc(incumbent.get("sharpe"))
                      if incumbent.get("sharpe") is not None else WAITING_DATA),
                     ("window / evaluation days",
                      f"{esc(ch.get('window_days'))} / {esc(ch.get('evaluation_days'))}"),
                     ("comparison_window", str(ch.get("comparison_window"))),
                     ("as_of / updated_at",
                      f"{esc(ch.get('as_of'))} / {esc(ch.get('updated_at'))}"),
                     ("schema", ch.get("schema")),
                 ]))
        if ch.get("reason"):
            body += f"<p class='note'>判定依据（原文）：{esc(ch['reason'])}</p>"
        if ch.get("promotion"):
            body += (f"<p class='note'>{chip('仅记录', 'warn')} "
                     f"{esc(ch['promotion'])}</p>")
        history = ch.get("history") or []
        if history:
            rows = [
                [str(h.get("as_of")), str(h.get("status")),
                 esc(h.get("challenger_sharpe"))
                 if h.get("challenger_sharpe") is not None else WAITING_DATA,
                 esc(h.get("incumbent_sharpe"))
                 if h.get("incumbent_sharpe") is not None else WAITING_DATA,
                 str(h.get("evaluation_days"))]
                for h in history[:10]]
            body += ("<h3>判定历史（最新在前"
                     f"{'，显示最新 10 条' if len(history) > 10 else ''}）</h3>"
                     + table(["as_of", "status", "challenger sharpe",
                              "incumbent sharpe", "days"], rows))
    else:
        body += ("<p>" + chip(NOT_STARTED + "：state/learning/challenger.json 不存在"
                              "（" + esc(st_ch) + "）— 竞争状态机尚未产出记录；"
                              "文件缺失即 NOT_STARTED，本区不虚构在位 Champion。", "ns") + "</p>")

    # research-window reference (kept as labelled context, never a forward claim)
    if st == "OK" and isinstance(rep, dict):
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
    else:
        body += f"<p class='note'>{WAITING_DATA}：competition_report 不可用（{esc(st)}）。</p>"
    if label == UNKNOWN and st_ch != "OK":
        label = NOT_STARTED
    return block_html("champion", "Champion–Challenger", label, ev, body)


def _latest_by_hypothesis(rows: list[dict]) -> dict[str, dict]:
    """Latest registry record per hypothesis_id (append-only ledger: the
    highest seq wins). Pure."""
    latest: dict[str, dict] = {}
    for r in rows:
        hid = str(r.get("hypothesis_id") or "")
        if not hid:
            continue
        prev = latest.get(hid)
        if prev is None or int(r.get("seq") or 0) >= int(prev.get("seq") or 0):
            latest[hid] = r
    return latest


def _r7_counts(hyp_rows: list[dict], exp_rows: list[dict]) -> dict[str, int]:
    """Registry counts: ledger lifecycle status per hypothesis (latest
    record wins — append-only) for HYPOTHESIZED; experiment verdicts for
    PASS / FAIL / INCONCLUSIVE. Pure derivation over real rows."""
    counts = {"HYPOTHESIZED": 0, "PASS": 0, "FAIL": 0, "INCONCLUSIVE": 0}
    for r in _latest_by_hypothesis(hyp_rows).values():
        if str(r.get("status")) == "HYPOTHESIZED":
            counts["HYPOTHESIZED"] += 1
    for r in exp_rows:
        verdict = str(r.get("verdict"))
        if verdict in counts:
            counts[verdict] += 1
    return counts


def build_r7_research(src: dict) -> str:
    """R7 research block: the append-only registry (hypotheses lifecycle +
    experiment verdicts) and the newest cycle report's next_research_inputs.
    Everything verbatim from the registry / report; missing registry =
    NOT_STARTED."""
    hyp_rows, st_h = read_jsonl(src["r7_hypotheses"])
    exp_rows, st_e = read_jsonl(src["r7_experiments"])
    report, st_r = read_json(src["r7_cycle_report"])
    registry_dir = src["r7_registry_dir"]
    ev = [
        _slot(src["r7_hypotheses"],
              "artifacts/evidence/r7/registry/hypotheses.jsonl（未发现）"),
        _slot(src["r7_experiments"],
              "artifacts/evidence/r7/registry/experiments.jsonl（未发现）"),
        _slot(src["r7_cycle_report"],
              "artifacts/evidence/r7/cycle_*/research_report.json（未发现）"),
    ]
    if st_h != "OK" and st_e != "OK" and st_r != "OK":
        body = (f"<p>{chip(NOT_STARTED, 'ns')} R7 研究登记不存在"
                f"（<span class='mono'>{esc(registry_dir)}</span> 无 jsonl、"
                "亦无 cycle 报告）— 尚未运行任何研究闭环轮次，"
                "本区不虚构假设或判定。</p>")
        return block_html("r7-research", "R7 研究闭环（C 线）", NOT_STARTED, ev, body)

    body = ""
    if st_h == "OK" or st_e == "OK":
        counts = _r7_counts(hyp_rows if st_h == "OK" else [],
                            exp_rows if st_e == "OK" else [])
        chip_parts = []
        for k, v in counts.items():
            kind = "na"
            if v and k == "PASS":
                kind = "ok"
            elif v and k == "FAIL":
                kind = "warn"
            elif v:
                kind = "ns"
            chip_parts.append(chip(f"{k} {v}", kind))
        body += ("<h3>登记计数（append-only registry，最新记录为准）</h3>"
                 "<div class='chips'>" + " ".join(chip_parts) + "</div>")

    if st_h == "OK" and hyp_rows:
        latest = _latest_by_hypothesis(hyp_rows)
        rows = []
        for hid, r in sorted(latest.items(), key=lambda kv: int(kv[1].get("seq") or 0)):
            verdict = r.get("verdict")
            rows.append([
                str(r.get("factor_name")), str(r.get("symbol")),
                esc(hid[:8]) + "…",
                str(r.get("status")),
                str(verdict) if verdict else "—",
                "; ".join(str(x) for x in (r.get("reasons") or [])) or "—",
            ])
        body += "<h3>假设生命周期（每假设取最新登记）</h3>" + table(
            ["factor", "symbol", "hypothesis", "status", "verdict",
             "失败原因（原文）"], rows)

    if st_r == "OK" and isinstance(report, dict):
        cyc_dir = Path(src["r7_cycle_report"]).parent
        uni = report.get("universe") or {}
        budget = report.get("trial_budget") or {}
        dist = report.get("verdict_distribution") or {}
        body += "<h3>最新轮次报告</h3>" + kv_rows([
            ("cycle 目录", f"<span class='mono'>{esc(cyc_dir.name)}</span>"),
            ("study_id", report.get("study_id")),
            ("研究窗口", f"{esc(uni.get('window_start'))} → {esc(uni.get('window_end'))}"),
            ("判定分布（原文）", json.dumps(dist, ensure_ascii=False, sort_keys=True)),
            ("试验预算", f"本轮登记 {esc(budget.get('registered_this_round'))}"
             f"/ cap {esc(budget.get('cap_per_round'))}，deferred {esc(budget.get('deferred'))}"),
            ("结论标签", report.get("conclusion_label")),
            ("LLM 参与", report.get("llm_participation")),
        ])
        if report.get("honesty_note"):
            body += f"<p class='note'>{esc(report['honesty_note'])}</p>"
        nri = report.get("next_research_inputs") or {}
        if isinstance(nri, dict) and nri:
            body += "<h3>下一轮研究输入（next_research_inputs 原文）</h3>"
            falsified = nri.get("falsified") or []
            if falsified:
                f_rows = [
                    [str(f.get("factor_name")), str(f.get("symbol")),
                     str(f.get("verdict")),
                     "; ".join(str(x) for x in (f.get("reasons") or [])) or "—"]
                    for f in falsified]
                body += "<p class='note'>被证伪方向：</p>" + table(
                    ["factor", "symbol", "verdict", "原因（原文）"], f_rows)
            open_combos = nri.get("open_combinations") or []
            combo_lines = [
                f"{esc(c.get('factor_name'))} @ {esc(c.get('symbol'))}"
                f"（{esc(str(c.get('hypothesis_id'))[:8])}…）"
                for c in open_combos]
            body += (f"<p class='note'>未测组合（deferred，下一轮确定性重枚举）："
                     f"{chip(str(len(open_combos)) + ' 个', 'na')}"
                     + ("：" + "、".join(combo_lines) if combo_lines else "") + "</p>")
            if nri.get("promotion_note"):
                body += (f"<p class='note'>{chip('晋升边界', 'warn')} "
                         f"{esc(nri['promotion_note'])}</p>")
    elif st_r != "OK":
        body += (f"<p class='note'>{UNKNOWN}：无 cycle 报告（{esc(st_r)}）—"
                 "下一轮输入仅登记在 registry 中。</p>")

    label = "REAL"
    return block_html("r7-research", "R7 研究闭环（C 线）", label, ev, body)


def build_report_index(src: dict, html_dir: Path | None = None) -> str:
    """Historical report index: every report.html / research.html under the
    runs root, newest mtime first, each linked by a RELATIVE href (resolved
    against the generated HTML's own directory) so it opens on this machine."""
    index = src.get("report_html_index") or []
    ev = [
        (f"runs/**/report.html, runs/**/research.html（共 {len(index)} 份，"
         "mtime 新者优先）") if index else
        "runs/**/report.html, runs/**/research.html（未发现）",
        "mtime 来源：文件系统元数据（UTC），由 discovery.mtime_iso 统一渲染",
    ]
    if not index:
        body = (f"<p>{chip(NOT_STARTED, 'ns')} 未在 runs 目录树下发现任何 "
                "report.html / research.html — 历史报告索引为空。</p>")
        return block_html("report-index", "历史报告索引", NOT_STARTED, ev, body)
    base = Path(html_dir) if html_dir is not None \
        else Path(__file__).resolve().parent
    rows = []
    for p in index[:REPORT_INDEX_CAP]:
        p = Path(p)
        rel = None
        try:
            rel = os.path.relpath(p.resolve(), base.resolve())
        except ValueError:  # different drives → absolute URI fallback
            rel = p.as_uri()
        shown = f"{p.parent.name} / {p.name}"
        rows.append([
            p.parent.name,
            p.name,
            mtime_iso(p) or UNKNOWN,
            f"<a href='{esc(rel)}'>{esc(shown)}</a>",
        ])
    body = (f"<p>共发现 {len(index)} 份"
            + (f"（显示最新 {REPORT_INDEX_CAP} 份）" if len(index) > REPORT_INDEX_CAP else "")
            + "，按 mtime 新者优先；链接为相对路径（相对本 HTML 所在目录），本机可直接打开。</p>")
    body += table(["运行目录", "报告", "最后更新（mtime）", "打开"], rows)
    return block_html("report-index", "历史报告索引", "REAL", ev, body)


def build_alerts(src: dict) -> str:
    ev = [
        _slot(src["daily_summary"], "runs/daily_*/summary.json（未发现运行目录）"),
        _slot(src["merged_dir"], "data/merged/*（未发现合并目录）"),
        _slot(src["daily_requests_sqlite"], "state/market_data/daily_requests.sqlite3"),
        _slot(src["shadow_accounts"], "runs/shadow/shadow_accounts.json"),
        _slot(src["first_forward_evidence"],
              "runs/first_forward_*/acceptance_evidence.json（未发现）"),
    ]
    summary, st_sum = read_json(src["daily_summary"])
    fwd, st_fwd = read_json(src["forward_evidence"])
    shadow, st_shadow = read_json(src["shadow_accounts"])
    items: list[str] = []

    run_dir = src["daily_run_dir"]
    if st_sum == "OK" and isinstance(summary, dict):
        adm = summary.get("data_admission") or {}
        blockers = adm.get("admission_blockers") or []
        items.append(f"{chip('HIGH', 'warn')} 数据准入未释放 research_admitted="
                     f"{esc(adm.get('research_admitted'))}；blockers: {esc(', '.join(blockers))}")
        reasons = (summary.get("record") or {}).get("reasons") or []
        for r in reasons:
            items.append(f"{chip('BLOCKED', 'warn')} {esc(r)}")
    elif run_dir is None:
        items.append(f"{chip(NOT_STARTED, 'ns')} 未发现任何带 summary.json 的 daily_* / "
                     "forward_run_* 运行目录（本页不显示旧运行状态）")

    # directory-rotation honesty: a newer run dir without a summary yet
    incomplete = src.get("newer_incomplete_runs") or []
    if incomplete:
        sel = Path(run_dir).name if run_dir else "（无）"
        items.append(f"{chip('NOTE', 'warn')} 发现更新的运行目录但尚无 summary.json"
                     f"（本页显示的是 {esc(sel)}）: {esc(', '.join(incomplete))}")

    if src["merged_dir"] is None:
        items.append(f"{chip(NOT_STARTED, 'ns')} 未发现 merged/* 合并数据目录")

    req_rows, st_req = read_daily_requests_ro(src["daily_requests_sqlite"])
    if st_req == "OK":
        usage = auth_a_day_usage(req_rows)
        items.append(f"{chip('OK', 'ok')} AUTH-A 日计数账本在：{str(len(req_rows))} 行 / "
                     f"{str(len(usage))} 个交易日")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} AUTH-A 日计数账本 daily_requests.sqlite3 不存在")

    if st_fwd == "OK" and isinstance(fwd, dict):
        for r in (fwd.get("forward_run_evidence") or {}).get("runs") or []:
            if str(r.get("exit")) not in ("0", "None"):
                items.append(f"{chip('WARN', 'warn')} 前向运行 exit={esc(r.get('exit'))}：{esc(r.get('result'))}")
            else:
                items.append(f"{chip('OK', 'ok')} {esc(r.get('result'))}")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} forward_evidence_*.json 不存在（无前向运行证据）")

    if st_shadow == "OK" and isinstance(shadow, dict):
        items.append(f"{chip('OK', 'ok')} 影子账本 failures={esc(shadow.get('failures'))}")
    else:
        items.append(f"{chip(NOT_STARTED, 'ns')} shadow_accounts.json 不存在（影子前向未开始）")

    if not _exists(src["first_forward_evidence"]):
        items.append(f"{chip(NOT_STARTED, 'ns')} 首跑验收证据 acceptance_evidence.json 不存在"
                     "（生成前不得声称任何首跑结果）")
    if not _exists(src["llm_calls_jsonl"]):
        items.append(f"{chip('INFO', 'ok')} state/llm/llm_calls.jsonl 不存在"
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
    ("行情采集（H1 全量+当日增量，AUTH-A 门）", "DEV✓ FWD 部分", "manifest"),
    ("AUTH-A 每日 GET 计数（SQLite 原子账本）", "DEV✓ 真实计数中", "autha"),
    ("验证合并（去重/冲突拒/缺口披露/等基契约）", "DEV✓", "manifest"),
    ("交易日历（DST/半日/假日）", "DEV✓ 真实生效", "daily"),
    ("DeepSeek 信息抓取", "DEV✓ FWD 1 例", "llm"),
    ("预算事务（SQLite/并发/崩溃）", "DEV✓", "llm"),
    ("量化决策/风控/模拟执行", "DEV✓（回放）", "competition"),
    ("多策略影子账户（R5-A）", "DEV✓ FWD 等待数据", "shadow"),
    ("跨日账户连续性", "机制✓（持久 state dir+幂等）；待跨日运行证实", "forward"),
    ("统一业务日报", "本 Cockpit（只读聚合，最新运行发现）", "self"),
    ("持续学习机制（反 vol 权重，因果月度）", "HIST-EXP✓（历史回放）", "learningreplay"),
    ("学习触发器接入日循环（R6-B）", "已挂载（-Learning，fail-soft）", "learningreg"),
    ("策略退化检测 / 受控版本管理", "DEV✓（degradation/lifecycle 状态机）；FWD 待触发", "learningreg"),
    ("Champion–Challenger 竞争记录（仅记录，不自动晋升）", "DEV✓；FWD 待首次评估", "challenger"),
    ("C 线 AI 自主研究（R7-C）", "部分（OSS 评估✓；假设/实验闭环进行中）", "r7"),
    ("D 线 Cockpit 只读 UI（R5–R7-D）", "本阶段交付（只读，最新运行发现）", "self"),
    ("调度安装", "命令备妥，AUTH 待批（首跑验收后）", "first_forward"),
]


def build_milestones(src: dict) -> str:
    def probe_chip(key: str, present: str, absent: str = NOT_STARTED) -> str:
        ok = _exists(src.get(key))
        return chip(present if ok else absent, "ok" if ok else "ns")

    probe = {
        "manifest": probe_chip("collection_manifest", "真实产物在（最新合并目录）"),
        "daily": probe_chip("daily_summary", "真实产物在（最新运行目录）"),
        "llm": probe_chip("budget_sqlite", "真实账本在"),
        "autha": probe_chip("daily_requests_sqlite", "真实账本在"),
        "competition": probe_chip("competition_report", "真实产物在"),
        "shadow": probe_chip("shadow_accounts", "真实产物在（等待前向数据）"),
        "forward": probe_chip("forward_evidence", "真实产物在"),
        "learningreplay": probe_chip("learning_replay", "历史回放产物在"),
        "learningreg": probe_chip("learning_versions", "登记在（前向真相）"),
        "challenger": probe_chip("challenger_state", "竞争记录在（仅记录）"),
        "r7": probe_chip("r7_hypotheses", "登记在（append-only）"),
        "self": chip("本文件（cockpit/index.html）", "ok"),
        "none": chip("—", "na"),
        "first_forward": chip("验收后放行" if _exists(src["first_forward_evidence"])
                              else "待批：acceptance_evidence.json 不存在",
                              "ok" if _exists(src["first_forward_evidence"]) else "warn"),
    }
    rows = [[name, cat, probe.get(ref, UNKNOWN)] for name, cat, ref in MILESTONE_ROWS]
    body = table(["里程碑 / 能力", "状态（静态表）", "真实状态映射"], rows)
    body += ("<h3>当前阻塞（真实）</h3>" + ul([
        "首跑验收证据不存在 → 调度审批保持待批（依证据重评）",
        "数据准入未释放（ADMISSION_NOT_RELEASED / LICENSE_NOT_VERIFIED / PIT_ASSUMED_NOT_VERIFIED）",
        "Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED（贯穿全部行，摘自 master plan）",
    ]))
    ev = [
        _slot(src["collection_manifest"],
              "data/merged/*/collection_manifest.json（未发现）"),
        _slot(src["daily_requests_sqlite"], "state/market_data/daily_requests.sqlite3"),
        _slot(src["first_forward_evidence"],
              "runs/first_forward_*/acceptance_evidence.json（未发现）"),
        "docs/plans/R5-R7_master_plan.md（静态表来源）",
    ]
    return block_html("milestones", "里程碑与阻塞", "PARTIAL", ev, body)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

_BUILDERS = (
    build_run_status,
    build_heartbeat,
    build_data_quality,
    build_strategy_competition,
    build_accounts_shadow,
    build_deepseek,
    build_degradation,
    build_learning,
    build_champion_challenger,
    build_r7_research,
    build_alerts,
    build_report_index,
    build_milestones,
)


def generate_html(sources: dict | None = None,
                  generated_at: str | None = None,
                  html_dir: Path | None = None) -> str:
    """Build the full single-file HTML from the given (real) sources.
    ``sources=None`` discovers the latest runs on this machine.
    ``html_dir`` is where the HTML will be written; relative report-index
    links are computed against it (default: this cockpit directory)."""
    src = dict(discover_sources() if sources is None else sources)
    if generated_at is None:
        generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    blocks: list[str] = []
    for build in _BUILDERS:
        try:
            if build is build_report_index:
                blocks.append(build(src, html_dir))
            else:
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
    page = generate_html(html_dir=out.resolve().parent)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"cockpit written: {out.resolve()} ({len(page)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
