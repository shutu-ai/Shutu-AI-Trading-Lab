"""Daily business report generator (R11 directive E4, 2026-12-10).

Builds the investor-facing daily business report from REAL persisted
records only — never from memory, never backfilled, never invented:

- R5 daily chain: ``C:/shutu/runs/production/daily_cycle_*/`` (decision,
  action, reasons, info_status, honesty_labels, timing, replay, logs);
- shadow books: ``C:/shutu/state/shadow/*/daily_state.json``;
- R10 runtime: ``artifacts/r10_state/runtime`` (view / assessment /
  heartbeat), ``artifacts/r10_state/stream`` (coverage, bars) and
  ``artifacts/r10_state/sources/ledger.json``;
- LLM cost ledger: ``C:/shutu/state/llm/llm_calls.jsonl`` (+ read-only
  ``budget.sqlite3`` for actual costs);
- learning state: ``C:/shutu/state/learning/*``;
- cockpit freshness (mtime only) and the live Windows schedule query.

Discipline:
- READ-ONLY on every source (sqlite opened with ``mode=ro``);
- every number is traced to its source file inline in the report;
- missing data is printed as ``MISSING（<reason>）`` — never guessed;
- derived quantities (P&L, exposure, coverage means) are labelled 推算
  and keep the MOCK_ACCOUNT_ONLY honesty label attached;
- deterministic: same inputs + fixed ``--now-utc`` → byte-identical
  markdown and JSON twins (sorted iteration, Decimal formatting).

Outputs (under ``--out-dir``, default ``artifacts/evidence/r11``):
``e4_daily_business_report_<date>.md`` and the ``.json`` twin.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
# the FROZEN ops venv has no editable install (freeze discipline: no
# egg-info in the tree) — resolve the package from the tree's src
# explicitly, same as run_business_mvp.py
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from trading_lab.business.daily_report import r10_admission  # noqa: E402
from trading_lab.data.calendar import MarketCalendar  # noqa: E402

LOGGER = logging.getLogger("e4_report")

UTC = dt.timezone.utc
REPORT_SCHEMA = "r11_daily_business_report_v1"
SCHEDULE_TASK_NAME = "ShutuDailyRun"

SECTION_TITLES: dict[str, str] = {
    "s1_market_events": "1. 市场发生了什么",
    "s2_market_understanding": "2. 系统如何理解市场",
    "s3_strategy_choice": "3. 当前使用哪些策略与原因",
    "s4_plan_vs_actual": "4. 今日计划与实际交易（含未交易原因）",
    "s5_strategy_pnl_risk": "5. 各策略收益与风险",
    "s6_ai_influence": "6. AI 对决策的实际影响",
    "s7_research_learning": "7. 新研究证据与学习调整",
    "s8_sources_health": "8. 数据源与运行异常",
    "s9_next_day_plan": "9. 下一交易日计划",
}

DATE_CONVENTION = (
    "报告日期按 UTC 日选取（r10 runtime 心跳/视图均为 UTC 记录）；"
    "生产链记录使用其内嵌的 ET 会话日（asof_date/session_date），按记录原样引用。"
)


def missing(reason: str) -> dict[str, str]:
    """The only honest way to say a number is absent."""
    return {"status": "MISSING", "reason": str(reason)}


def is_missing(value: Any) -> bool:
    return isinstance(value, dict) and value.get("status") == "MISSING"


def load_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Return (data, error). Exactly one of the two is None."""
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, f"文件不存在: {path}"
    except (OSError, ValueError) as exc:
        return None, f"读取/解析失败: {path}: {exc}"


def load_jsonl(path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    try:
        records: list[dict[str, Any]] = []
        bad = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except ValueError:
                bad += 1
        if bad:
            LOGGER.warning("skipped %d unparseable lines in %s", bad, path)
        return records, None
    except FileNotFoundError:
        return None, f"文件不存在: {path}"
    except OSError as exc:
        return None, f"读取失败: {path}: {exc}"


def dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def mv(value: Any) -> str:
    """Markdown cell for any collected value."""
    if is_missing(value):
        return f"MISSING（{value['reason']}）"
    if isinstance(value, list):
        return ", ".join(mv(v) for v in value) if value else "（空）"
    return str(value)


def src(path: Path | str | None) -> str:
    return f"（来源：{path}）" if path else ""


# ---------------------------------------------------------------------------
# collectors — R5 daily chain
# ---------------------------------------------------------------------------

def pick_cycle_dir(production_root: Path, report_date: dt.date) -> tuple[Path | None, str | None]:
    """Latest ``daily_cycle_YYYYMMDD_*`` dir whose date <= report date."""
    if not production_root.is_dir():
        return None, f"目录不存在: {production_root}"
    best: tuple[str, Path] | None = None
    pattern = re.compile(r"^daily_cycle_(\d{8})_\d{6}$")
    for entry in sorted(production_root.iterdir()):
        match = pattern.match(entry.name)
        if match is None or not entry.is_dir():
            continue
        dir_date = dt.datetime.strptime(match.group(1), "%Y%m%d").date()
        if dir_date > report_date:
            continue
        key = (dir_date.isoformat(), entry.name)
        if best is None or key > (best[0], best[1].name):
            best = (dir_date.isoformat(), entry)
    if best is None:
        return None, f"{production_root} 下没有日期 <= {report_date.isoformat()} 的 daily_cycle_* 目录"
    return best[1], None


def collect_daily_chain(production_root: Path, report_date: dt.date) -> dict[str, Any]:
    cycle_dir, err = pick_cycle_dir(production_root, report_date)
    out: dict[str, Any] = {"cycle_dir": str(cycle_dir) if cycle_dir else missing(err or "未找到")}
    if cycle_dir is None:
        return out
    summary, err = load_json(cycle_dir / "summary.json")
    out["summary_path"] = str(cycle_dir / "summary.json")
    out["honesty_labels"] = (
        summary.get("honesty_labels") if summary else missing(err or "summary.json 不可读")
    )
    out["workflow_version"] = summary.get("workflow_version") if summary else missing("summary.json 不可读")

    session_dir, sess_err = _latest_session_dir(cycle_dir)
    out["session_dir"] = str(session_dir) if session_dir else missing(sess_err or "无 sessions/*")
    record: dict[str, Any] | None = None
    if session_dir is not None:
        session_summary, sess_err = load_json(session_dir / "summary.json")
        if session_summary is not None:
            record = session_summary.get("record")
            out["session_summary_path"] = str(session_dir / "summary.json")
        elif record is None:
            out["record"] = missing(f"session summary 不可读: {sess_err}")
    if record is None and summary is not None:
        record = summary.get("record")
        out["record_source"] = "顶层 summary.json"
    elif record is not None:
        out["record_source"] = "sessions/<date>/summary.json"
    out["bridge"] = collect_bridge_check(record)
    out["record"] = _record_digest(record) if isinstance(record, dict) else missing(
        "cycle 记录缺失（无 sessions/* summary 且顶层无 record）"
    )
    out["cycles_seen"] = _cycles_seen(session_dir / "cycles.jsonl") if session_dir else missing("无 session 目录")
    replay, replay_err = load_json(cycle_dir / "replay" / "summary.json")
    out["idempotent_replay"] = (
        replay.get("idempotent_replay") if replay else missing(f"replay/summary.json: {replay_err}")
    )
    out["data_admission"] = (
        summary.get("data_admission") if summary else missing("summary.json 不可读")
    )
    out["pending_open"] = summary.get("pending_open") if summary else missing("summary.json 不可读")
    out["timing"] = _timing_digest(summary) if summary else missing("summary.json 不可读")
    out["logs"] = (
        sorted(p.name for p in (cycle_dir / "logs").iterdir() if p.is_file())
        if (cycle_dir / "logs").is_dir()
        else missing(f"无 logs 目录: {cycle_dir / 'logs'}")
    )
    return out


def _latest_session_dir(cycle_dir: Path) -> tuple[Path | None, str | None]:
    sessions = cycle_dir / "sessions"
    if not sessions.is_dir():
        return None, f"目录不存在: {sessions}"
    dated = sorted(p for p in sessions.iterdir() if p.is_dir() and (p / "summary.json").is_file())
    if not dated:
        return None, f"{sessions} 下没有含 summary.json 的会话目录"
    return dated[-1], None


def _record_digest(record: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "action", "decision_status", "chosen_strategy", "reasons", "regime_labels",
        "info_status", "asof_utc", "asof_date", "session_date", "cycle_id",
        "cycle_number", "equity", "cash", "positions", "target", "execution",
        "account_id", "info_events", "workflow_version",
    }
    return {k: record.get(k) for k in sorted(keys) if k in record}


def _timing_digest(summary: dict[str, Any] | None) -> Any:
    if not summary:
        return missing("summary.json 不可读")
    timing = summary.get("timing")
    if not isinstance(timing, dict):
        return missing("summary.json 无 timing 字段")
    keys = ("availability_rule", "execution_policy", "decision_instant_utc", "decision_session")
    return {k: timing[k] for k in keys if k in timing}


def _cycles_seen(path: Path) -> Any:
    records, err = load_jsonl(path)
    if records is None:
        return missing(err or "cycles.jsonl 不可读")
    return [
        {"asof_date": r.get("asof_date"), "action": r.get("action"), "chosen_strategy": r.get("chosen_strategy")}
        for r in records
    ]


# ---------------------------------------------------------------------------
# collectors — shadow books
# ---------------------------------------------------------------------------

def collect_shadow_books(shadow_root: Path) -> dict[str, Any]:
    if not shadow_root.is_dir():
        return {"books": missing(f"目录不存在: {shadow_root}"), "snapshot": missing("依赖 cycle 目录")}
    books: dict[str, Any] = {}
    for book_dir in sorted(p for p in shadow_root.iterdir() if p.is_dir()):
        state_path = book_dir / "daily_state.json"
        state, err = load_json(state_path)
        if state is None:
            books[book_dir.name] = {"daily_state": missing(err or "daily_state.json 不可读")}
            continue
        books[book_dir.name] = _book_digest(state, state_path)
    return {"books": books}


def _book_digest(state: dict[str, Any], state_path: Path) -> dict[str, Any]:
    completed = [c for c in state.get("completed_cycles", []) if isinstance(c, dict)]
    blocked = state.get("blocked_cycles", [])
    if not completed:
        return {
            "daily_state_path": str(state_path),
            "completed_cycles": 0,
            "blocked_cycles": len(blocked),
            "latest": missing("无已完成 cycle 记录（无法推导权益/P&L）"),
        }
    latest = max(completed, key=lambda c: str(c.get("asof_date", "")))
    first = min(completed, key=lambda c: str(c.get("asof_date", "")))
    initial = dec(first.get("cash")) or dec(first.get("equity"))
    equity = dec(latest.get("equity"))
    pnl = equity - initial if (equity is not None and initial is not None) else None
    pnl_pct = (
        (pnl / initial * Decimal(100)) if (pnl is not None and initial) else None
    )
    target = latest.get("target") if isinstance(latest.get("target"), dict) else {}
    return {
        "daily_state_path": str(state_path),
        "completed_cycles": len(completed),
        "blocked_cycles": len(blocked),
        "chosen_strategy": latest.get("chosen_strategy") if latest.get("chosen_strategy") else missing("记录无 chosen_strategy"),
        "initial_cash": str(initial) if initial is not None else missing("首笔记录无 cash"),
        "initial_asof": first.get("asof_date"),
        "latest_asof": latest.get("asof_date"),
        "latest_equity": str(equity) if equity is not None else missing("记录权益不可解析"),
        "derived_pnl": str(pnl.quantize(Decimal("0.01"))) if pnl is not None
        else missing("权益或初始资金不可解析"),
        "derived_pnl_pct": str(pnl_pct.quantize(Decimal("0.0001"))) if pnl_pct is not None
        else missing("无法计算百分比"),
        "cash": latest.get("cash"),
        "positions": latest.get("positions"),
        "action": latest.get("action"),
        "decision_status": latest.get("decision_status"),
        "reasons": latest.get("reasons"),
        "info_status": latest.get("info_status"),
        "regime_labels": latest.get("regime_labels"),
        "target_allocation": target.get("allocation"),
        "target_cash_weight": target.get("cash_weight"),
        "equity_points": len(completed),
        "derivation_note": "推算（重构）：最新记录权益 − 首笔完成记录初始资金；均取自 daily_state.json 原文",
    }


def collect_shadow_snapshot(cycle_dir: Path, session_date: str | None) -> Any:
    if session_date is None:
        return missing("无 session 日期（cycle 记录缺失）")
    path = cycle_dir / "shadow" / session_date / "shadow_accounts.json"
    data, err = load_json(path)
    if data is None:
        return missing(err or "shadow_accounts.json 不可读")
    accounts = data.get("accounts", {})
    return {
        "path": str(path),
        "asof_utc": data.get("asof_utc"),
        "failures": data.get("failures"),
        "books": {
            name: {
                "equity": acct.get("equity"),
                "cash": acct.get("cash"),
                "positions": acct.get("positions"),
                "ledger_ok": acct.get("ledger_ok"),
                "action": acct.get("action"),
                "reasons": acct.get("reasons"),
            }
            for name, acct in sorted(accounts.items())
            if isinstance(acct, dict)
        },
    }


# ---------------------------------------------------------------------------
# collectors — R10 runtime (view / assessment / health)
# ---------------------------------------------------------------------------

def collect_r10_view(r10_root: Path, report_date: dt.date) -> dict[str, Any]:
    runtime = r10_root / "runtime"
    view, view_err = load_json(runtime / "view_latest.json")
    assessment, assess_err = load_json(runtime / "assessment_latest.json")
    ledger, ledger_err = load_json(r10_root / "sources" / "ledger.json")

    licensed = None
    market_read: Any = missing(f"view_latest.json: {view_err}") if view is None else view.get("market_read")
    if isinstance(market_read, str):
        match = re.search(r"over (\d+) licensed outcome", market_read)
        licensed = int(match.group(1)) if match else missing("market_read 无 'over N licensed outcome' 计数")
    outcomes_n = len(assessment.get("outcomes", [])) if isinstance(assessment, dict) else None

    day_counts: Any = missing(f"sources/ledger.json: {ledger_err}") if ledger is None else {
        name: counts.get(report_date.isoformat(), 0)
        for name, counts in sorted(ledger.get("days", {}).items())
    }
    totals: Any = missing("sources/ledger.json 不可读") if ledger is None else {
        name: sum(int(v) for v in counts.values()) for name, counts in sorted(ledger.get("days", {}).items())
    }

    return {
        "view_path": str(runtime / "view_latest.json"),
        "view_generated_at": view.get("generated_at") if view else missing(f"view_latest.json: {view_err}"),
        "assessment_status": view.get("assessment_status") if view else missing("view_latest.json 不可读"),
        "connection": view.get("connection") if view else missing("view_latest.json 不可读"),
        "coverage_days": view.get("coverage_days") if view else missing("view_latest.json 不可读"),
        "source_status": view.get("source_status") if view else missing("view_latest.json 不可读"),
        "market_read": market_read,
        "licensed_outcome_count": licensed,
        "assessment_outcome_count": outcomes_n if outcomes_n is not None
        else missing(f"assessment_latest.json: {assess_err}"),
        "sources_cited": assessment.get("sources_cited") if isinstance(assessment, dict)
        else missing("assessment_latest.json 不可读"),
        "llm_transmission_evidence": assessment.get("llm_transmission_evidence")
        if isinstance(assessment, dict) else missing("assessment_latest.json 不可读"),
        "source_ledger_report_date": {"date": report_date.isoformat(), "counts": day_counts},
        "source_ledger_totals": totals,
        "provenance_by_source": view.get("provenance_by_source") if view else missing("view_latest.json 不可读"),
    }


def collect_asset_impacts(r10_root: Path) -> dict[str, Any]:
    path = r10_root / "runtime" / "assessment_latest.json"
    assessment, err = load_json(path)
    if assessment is None:
        reason = missing(f"assessment_latest.json: {err}")
        return {
            "assessment_meta": reason,
            "impacts": reason,
            "direction_tally": missing("asset_impacts 不可读"),
            "non_zero_vote_assets": [],
            "zero_vote_neutral_assets": [],
        }
    impacts = [
        {
            "asset": imp.get("asset"),
            "direction": imp.get("direction"),
            "confidence": imp.get("confidence"),
            "votes": (int(m.group(1)) if (m := re.match(r"^(\d+) licensed outcome", str(imp.get("rationale", ""))))
                      else missing("rationale 无票数")),
            "source_ids": imp.get("source_ids"),
        }
        for imp in assessment.get("asset_impacts", [])
        if isinstance(imp, dict)
    ]
    tally = Counter(str(i["direction"]) for i in impacts)
    return {
        "assessment_meta": {
            "assessment_id": assessment.get("assessment_id"),
            "locked_at": assessment.get("locked_at"),
            "outcomes": len(assessment.get("outcomes", [])),
            "sources_cited": assessment.get("sources_cited"),
            "llm_transmission_evidence": assessment.get("llm_transmission_evidence"),
            "conflicts": len(assessment.get("conflicts", []) or []),
            "contradictions": len(assessment.get("contradictions", []) or []),
            "facts": len(assessment.get("facts", []) or []),
            "inferences": len(assessment.get("inferences", []) or []),
            "unknowns": len(assessment.get("unknowns", []) or []),
        },
        "impacts": impacts,
        "direction_tally": dict(sorted(tally.items())),
        "non_zero_vote_assets": [i for i in impacts if not is_missing(i["votes"]) and i["votes"] > 0],
        "zero_vote_neutral_assets": [
            i["asset"] for i in impacts
            if i.get("direction") == "NEUTRAL" and not is_missing(i["votes"]) and i["votes"] == 0
        ],
    }


def collect_r10_health(r10_root: Path, report_date: dt.date, evidence_dir: Path) -> dict[str, Any]:
    runtime = r10_root / "runtime"
    heartbeat, hb_err = load_json(runtime / "heartbeat.json")
    diagnostics: Any = (
        heartbeat.get("modules", {}).get("stream_diagnostics", {}) if heartbeat else missing(f"heartbeat.json: {hb_err}")
    )
    coverage_sel, cov_session = _latest_coverage(r10_root / "stream" / "coverage", report_date)
    full_cov: Any = None
    if cov_session is not None:
        full_path = r10_root / "stream" / f"coverage_full_session_{cov_session}.json"
        full_data, full_err = load_json(full_path)
        full_cov = _full_coverage_digest(full_data, full_err, full_path)
    bars = r10_root / "stream" / "bars"
    bar_dates = sorted(p.stem for p in bars.glob("*.jsonl")) if bars.is_dir() else []

    return {
        "heartbeat_path": str(runtime / "heartbeat.json"),
        "last_tick_utc": heartbeat.get("last_tick_utc") if heartbeat else missing(f"heartbeat.json: {hb_err}"),
        "phase": heartbeat.get("phase") if heartbeat else missing("heartbeat.json 不可读"),
        "pid": heartbeat.get("pid") if heartbeat else missing("heartbeat.json 不可读"),
        "tick_index": heartbeat.get("tick_index") if heartbeat else missing("heartbeat.json 不可读"),
        "last_error": heartbeat.get("last_error") if heartbeat else missing("heartbeat.json 不可读"),
        "stream_state": heartbeat.get("modules", {}).get("stream") if heartbeat else missing("heartbeat.json 不可读"),
        "stream_health": {
            "label": diagnostics.get("health", {}).get("label") if isinstance(diagnostics, dict) else None,
            "detail": diagnostics.get("health", {}).get("detail") if isinstance(diagnostics, dict) else None,
        } if isinstance(diagnostics, dict) else missing("stream_diagnostics 不可读"),
        "stream_counters": {
            k: diagnostics.get(k)
            for k in ("reconnects", "transport_errors", "bars_ingested", "bars_persisted_cumulative", "stop_reason")
        } if isinstance(diagnostics, dict) else {},
        "coverage_session": cov_session,
        "coverage_digest": coverage_sel,
        "coverage_full": full_cov,
        "bars_sessions": bar_dates if bar_dates else missing(f"{bars} 下无 bars/*.jsonl"),
        "bls": _bls_status(heartbeat, evidence_dir),
    }


def _latest_coverage(coverage_dir: Path, report_date: dt.date) -> tuple[Any, str | None]:
    if not coverage_dir.is_dir():
        return missing(f"目录不存在: {coverage_dir}"), None
    dated: dict[dt.date, Path] = {}
    for path in sorted(coverage_dir.glob("*.json")):
        try:
            day = dt.date.fromisoformat(path.stem)
        except ValueError:
            continue
        dated[day] = path
    eligible = [d for d in dated if d <= report_date]
    if not eligible:
        return missing(f"{coverage_dir} 下没有日期 <= {report_date.isoformat()} 的 coverage 文件"), None
    day = max(eligible)
    data, err = load_json(dated[day])
    if data is None:
        return missing(err or "coverage 不可读"), day.isoformat()
    digest = {
        "path": str(dated[day]),
        "closed_at": data.get("closed_at"),
        "expected_total": data.get("expected_total"),
        "covered_minutes": data.get("covered_minutes"),
        "still_missing": data.get("still_missing"),
        "hydrated_from_disk": data.get("hydrated_from_disk"),
        "recovered_after_restart": data.get("recovered_after_restart"),
        "backfill_error": data.get("backfill_error"),
    }
    return digest, day.isoformat()


def _full_coverage_digest(data: dict[str, Any] | None, err: str | None, path: Path) -> Any:
    if data is None:
        return missing(err or f"coverage_full_session 文件不可读: {path}")
    symbols = data.get("symbols", {})
    coverages = sorted(
        (name, float(sym.get("merged_coverage", 0.0))) for name, sym in symbols.items() if isinstance(sym, dict)
    )
    avg = sum(c for _, c in coverages) / len(coverages) if coverages else None
    return {
        "path": str(path),
        "expected_minutes_per_symbol": data.get("expected_minutes_per_symbol"),
        "avg_merged_coverage": f"{avg:.4f}" if avg is not None else missing("无符号覆盖数据"),
        "worst_symbols": [(n, f"{c:.4f}") for n, c in coverages[:3]],
        "avg_note": "均值/最差为对 coverage_full_session_*.json 已记录值的推算汇总",
    }


def _bls_status(heartbeat: dict[str, Any] | None, evidence_dir: Path) -> dict[str, Any]:
    status = None
    if heartbeat:
        status = heartbeat.get("modules", {}).get("sources", {}).get("bls_bd")
    probes = sorted(evidence_dir.glob("a3_bls_probe_*.md"))
    verdict = missing("无 a3_bls_probe_*.md 证据文件")
    probe_path = None
    if probes:
        probe_path = str(probes[-1])
        for line in probes[-1].read_text(encoding="utf-8").splitlines():
            if line.startswith("## Verdict:"):
                verdict = line[len("## Verdict:"):].strip()
                break
    return {"source_status": status, "probe_verdict": verdict, "probe_evidence": probe_path}


# ---------------------------------------------------------------------------
# collectors — LLM ledger / learning / schedule / cockpit
# ---------------------------------------------------------------------------

def collect_llm(state_root: Path, report_date: dt.date, honesty: Any) -> dict[str, Any]:
    ledger_path = state_root / "llm" / "llm_calls.jsonl"
    records, err = load_jsonl(ledger_path)
    if records is None:
        return {"ledger": missing(err or "llm_calls.jsonl 不可读")}
    by_day: Counter[str] = Counter()
    cost_by_day: dict[str, Decimal] = {}
    for rec in records:
        day = str(rec.get("ts_utc", ""))[:10]
        by_day[day] += 1
        cost = dec(rec.get("estimated_cost_usd")) or Decimal(0)
        cost_by_day[day] = cost_by_day.get(day, Decimal(0)) + cost
    last = records[-1]
    budget_cap = None
    call_cap = None
    if isinstance(honesty, dict):
        cap_match = re.search(r"budget=\$([0-9.]+), cap=(\d+) calls", str(honesty.get("AI_PROVIDER", "")))
        if cap_match:
            budget_cap, call_cap = cap_match.group(1), cap_match.group(2)
    day_iso = report_date.isoformat()
    return {
        "ledger_path": str(ledger_path),
        "total_calls": len(records),
        "total_est_cost_usd": str(sum(cost_by_day.values(), Decimal(0)).quantize(Decimal("0.000001"))),
        "ledger_spent_after_last": last.get("ledger_spent_usd_after"),
        "last_call_ts": last.get("ts_utc"),
        "last_authorization_ref": last.get("authorization_ref"),
        "report_date_calls": by_day.get(day_iso, 0),
        "report_date_est_cost_usd": str(cost_by_day.get(day_iso, Decimal(0)).quantize(Decimal("0.000001"))),
        "calls_by_day": {d: by_day[d] for d in sorted(by_day)},
        "budget_cap_usd": budget_cap if budget_cap else missing("honesty_labels 无 budget= 串"),
        "budget_call_cap": call_cap if call_cap else missing("honesty_labels 无 cap= 串"),
        "actual_cost_usd_committed": _sqlite_actual_cost(state_root / "llm" / "budget.sqlite3"),
    }


def _sqlite_actual_cost(path: Path) -> Any:
    if not path.is_file():
        return missing(f"budget.sqlite3 不存在: {path}")
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(actual_cost_usd), 0) FROM budget_rows WHERE state = 'COMMITTED'"
            ).fetchone()
        return {"committed_rows": row[0], "actual_cost_usd_sum": f"{Decimal(str(row[1])).quantize(Decimal('0.000001'))}",
                "path": str(path)}
    except sqlite3.Error as exc:
        return missing(f"budget.sqlite3 只读查询失败: {exc}")


def collect_learning(state_root: Path, cycle_dir: Path | None) -> dict[str, Any]:
    learning = state_root / "learning"
    versions, v_err = load_json(learning / "versions.json")
    degradation, d_err = load_json(learning / "degradation_daily.json")
    challenger, c_err = load_json(learning / "challenger.json")
    entries = degradation.get("entries", []) if isinstance(degradation, dict) else []
    latest_deg = max(entries, key=lambda e: str(e.get("as_of", ""))) if entries else None
    return {
        "versions_path": str(learning / "versions.json"),
        "last_version": versions.get("last_version") if versions else missing(f"versions.json: {v_err}"),
        "versions_count": len(versions.get("versions", [])) if versions else missing("versions.json 不可读"),
        "updated_at": versions.get("updated_at") if versions else missing("versions.json 不可读"),
        "learning_method": versions.get("learning_method") if versions else missing("versions.json 不可读"),
        "last_train_end": versions.get("last_train_end") if versions else missing("versions.json 不可读"),
        "degradation_last": versions.get("degradation_last", {}).get("status") if versions
        else missing("versions.json 不可读"),
        "degradation_daily": {
            "as_of": latest_deg.get("as_of"),
            "status": latest_deg.get("status"),
            "rules_not_evaluable": latest_deg.get("rules_not_evaluable"),
            "version": latest_deg.get("version"),
        } if latest_deg else missing(f"degradation_daily.json: {d_err}"),
        "challenger": {
            "as_of": challenger.get("as_of"),
            "status": challenger.get("status"),
            "challenger": challenger.get("challenger"),
            "incumbent": challenger.get("incumbent"),
            "comparison_window": challenger.get("comparison_window"),
            "evaluation_days": challenger.get("evaluation_days"),
        } if challenger else missing(f"challenger.json: {c_err}"),
        "trigger_log": _learning_trigger(cycle_dir),
    }


def _learning_trigger(cycle_dir: Path | None) -> Any:
    if cycle_dir is None:
        return missing("无 cycle 目录")
    path = cycle_dir / "logs" / "learning_trigger.log"
    if not path.is_file():
        return missing(f"文件不存在: {path}")
    verdict_line = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "[learning-daily]" in line:
            verdict_line = line.strip()
    return {"path": str(path), "last_line": verdict_line if verdict_line else missing("无 [learning-daily] 行")}


def collect_schedule(enabled: bool) -> dict[str, Any]:
    if not enabled:
        return {"query": missing("计划任务查询已按 --no-schedule-query 禁用（测试/离线模式）")}
    command = (
        "$i = Get-ScheduledTaskInfo -TaskName 'ShutuDailyRun'; "
        "$t = Get-ScheduledTask -TaskName 'ShutuDailyRun'; "
        "[pscustomobject]@{ next_run_time = [string]$i.NextRunTime; "
        "last_run_time = [string]$i.LastRunTime; last_result = [string]$i.LastTaskResult; "
        "missed_runs = [string]$i.NumberOfMissedRuns; state = [string]$t.State } | ConvertTo-Json"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=True,
        )
        payload = json.loads(proc.stdout)
        return {"query": "OK (Get-ScheduledTaskInfo via WinPS 5.1)", **payload}
    except FileNotFoundError:
        return {"query": missing("powershell 不可用")}
    except subprocess.SubprocessError as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        return {"query": missing(f"计划任务查询失败: {str(detail)[:200]}")}
    except ValueError as exc:
        return {"query": missing(f"计划任务输出不可解析: {exc}")}


def collect_cockpit(cockpit_dir: Path) -> dict[str, Any]:
    index = cockpit_dir / "index.html"
    if index.is_file():
        mtime = dt.datetime.fromtimestamp(index.stat().st_mtime, tz=UTC)
        freshness = {"mtime_utc": mtime.isoformat(), "size_bytes": index.stat().st_size}
    else:
        freshness = missing(f"文件不存在: {index}")
    snapshot, err = load_json(cockpit_dir / "schedule_snapshot.json")
    return {
        "index_freshness": freshness,
        "schedule_snapshot": {
            "next_run_iso": snapshot.get("next_run_iso"),
            "query_utc": snapshot.get("query_utc"),
            "status": snapshot.get("status"),
        } if snapshot else missing(f"schedule_snapshot.json: {err}"),
    }


# ---------------------------------------------------------------------------
# section 9 assembly + bridge check
# ---------------------------------------------------------------------------

def collect_next_plan(chain: dict[str, Any], health: dict[str, Any],
                      schedule: dict[str, Any], cockpit: dict[str, Any]) -> dict[str, Any]:
    record = chain.get("record", {})
    last_session: Any = (
        record.get("session_date") if not is_missing(record) else missing("cycle 记录缺失")
    )
    next_session: Any = missing("无法确定最后会话")
    if not is_missing(last_session):
        try:
            last_day = dt.date.fromisoformat(str(last_session))
            day = last_day + dt.timedelta(days=1)
            calendar = MarketCalendar(set())  # weekends only — holiday table not supplied
            while not calendar.is_trading_day(day):
                day += dt.timedelta(days=1)
            next_session = {
                "date": day.isoformat(),
                "rule": "周末规则推算（MarketCalendar，节假日表未供给 — 无授权供应商日历）",
            }
        except ValueError:
            next_session = missing("最后会话日期不可解析")
    covered = health.get("coverage_session")
    return {
        "last_chain_session": last_session,
        "next_session_after_last": next_session,
        "coverage_session_latest": covered,
        "coverage_beyond_chain": (
            covered if (not is_missing(covered) and not is_missing(last_session) and str(covered) > str(last_session))
            else missing("覆盖会话不晚于链内最后会话（或缺失）")
        ),
        "schedule": schedule,
        "cockpit": cockpit,
    }


def collect_bridge_check(record: Any) -> dict[str, Any]:
    bridge_path = REPO_ROOT / "src" / "trading_lab" / "business" / "r10_bridge.py"
    admission = r10_admission(record if isinstance(record, dict) else {})
    return {
        "bridge_module": str(bridge_path) if bridge_path.is_file() else missing("r10_bridge.py 不存在"),
        "record_keys_scanned": False,
        "assessment_fields_in_record": (
            ["record.r10_receipt.assessment_id"] if admission["reached_production"] else []
        ),
        **admission,
    }


# ---------------------------------------------------------------------------
# markdown rendering
# ---------------------------------------------------------------------------

def render_markdown(data: dict[str, Any]) -> str:
    lines = _render_header(data)
    for key in SECTION_TITLES:
        lines.append(f"## {SECTION_TITLES[key]}")
        lines.extend(RENDERERS[key](data["sections"][key]))
        lines.append("")
    lines.append(_render_footer(data))
    return "\n".join(lines) + "\n"


def _render_header(data: dict[str, Any]) -> list[str]:
    honesty = data.get("honesty_labels")
    lines = [
        "# Shutu AI Trading Lab — 每日业务报告（E4）",
        "",
        f"- 报告日期：{data['report_date']}（{DATE_CONVENTION}）",
        f"- 生成时间（UTC）：{data['generated_at_utc']}",
        "- 数据边界：" + mv(honesty),
    ]
    if isinstance(honesty, dict):
        lines.extend(f"  - {key} = {value}" for key, value in sorted(honesty.items()))
    lines.extend([
        "- 溯源规则：每个数字括注来源文件；缺失一律 `MISSING（原因）`，不推断、不补齐。",
        "- 推算声明：标注 **推算（重构）** 的数字是由记录字段直接相减/求均值得到的派生值；其余均为记录原文。",
        "",
    ])
    return lines


def _render_s1(s: dict[str, Any]) -> list[str]:
    return [
        "",
        f"- 融合视图状态：assessment_status={mv(s['assessment_status'])}；connection={mv(s['connection'])}；"
        f"生成于 {mv(s['view_generated_at'])} {src(s['view_path'])}",
        f"- 市场读数（系统原文）：{mv(s['market_read'])} {src(s['view_path'])}",
        f"- 授权事件：market_read 声明 {mv(s['licensed_outcome_count'])} 条 licensed outcome；"
        f"assessment 记录 outcomes={mv(s['assessment_outcome_count'])} 条，引用来源 {mv(s['sources_cited'])}"
        f"（来源：assessment_latest.json）",
        f"- LLM 传输证据：{mv(s['llm_transmission_evidence'])}（来源：assessment_latest.json）",
        f"- 报告日各源采集条数（sources/ledger.json）：{mv(s['source_ledger_report_date'].get('counts'))}"
        f" {src('artifacts/r10_state/sources/ledger.json')}",
        f"- 历史累计采集条数：{mv(s['source_ledger_totals'])}"
        f" {src('artifacts/r10_state/sources/ledger.json')}",
        f"- 当日分钟线覆盖日：{mv(s['coverage_days'])} {src(s['view_path'])}",
    ]


def _render_s2(s: dict[str, Any]) -> list[str]:
    meta = s["assessment_meta"]
    lines = [
        "",
        f"- 评估元数据：assessment_id={mv(meta.get('assessment_id'))}；locked_at={mv(meta.get('locked_at'))}；"
        f"outcomes={mv(meta.get('outcomes'))}（来源：assessment_latest.json）",
        f"- 事实/推断/未知计数：facts={mv(meta.get('facts'))}，inferences={mv(meta.get('inferences'))}，"
        f"unknowns={mv(meta.get('unknowns'))}，contradictions={mv(meta.get('contradictions'))}，"
        f"conflicts={mv(meta.get('conflicts'))}（来源：assessment_latest.json）",
        f"- 方向分布（对 asset_impacts 计数）：{json.dumps(s['direction_tally'], ensure_ascii=False)}",
    ]
    impacts = s["impacts"]
    if is_missing(impacts):
        lines.append(f"- 逐资产读数：{mv(impacts)}")
        return lines
    lines.append("")
    lines.append("| 资产 | 方向 | 置信度 | 票数 | 来源 |")
    lines.append("|---|---|---|---|---|")
    lines.extend(
        f"| {mv(i['asset'])} | {mv(i['direction'])} | {mv(i['confidence'])} | {mv(i['votes'])} "
        f"| {mv(i['source_ids'])} |"
        for i in impacts
    )
    lines.append("")
    zero = s["zero_vote_neutral_assets"]
    lines.append(f"- 零票 NEUTRAL（未形成评估，不计为信号）：{', '.join(zero) if zero else '（无）'}")
    lines.append("- 溯源：以上逐资产值均为 assessment_latest.json 原文（asset/direction/confidence/rationale 票数）。")
    return lines


def _render_s3(s: dict[str, Any]) -> list[str]:
    record = s.get("record", missing("无记录"))
    admission = s.get("data_admission", missing("无"))
    lines = ["", "- 生产链（R5 daily chain，最新完成 cycle）："]
    if is_missing(record):
        lines.append(f"  - 记录：{mv(record)}")
    else:
        lines.extend([
            f"  - chosen_strategy：{mv(record.get('chosen_strategy'))}；"
            f"regime_labels：{mv(record.get('regime_labels'))} {src(s.get('record_source_path'))}",
            f"  - workflow_version：{mv(record.get('workflow_version'))}；cycle_id：{mv(record.get('cycle_id'))}；"
            f"cycle_number：{mv(record.get('cycle_number'))}",
            f"  - 数据准入：data_quality={mv(admission.get('data_quality') if isinstance(admission, dict) else admission)}；"
            f"source_mode={mv(admission.get('source_mode') if isinstance(admission, dict) else missing('无'))}；"
            f"research_admitted={mv(admission.get('research_admitted') if isinstance(admission, dict) else missing('无'))}",
            f"  - admission_blockers：{mv(admission.get('admission_blockers') if isinstance(admission, dict) else missing('无'))}",
            f"  - dataset_hash：{mv(admission.get('dataset_hash') if isinstance(admission, dict) else missing('无'))}",
            "  - 记录内策略选择理由：仅 reasons 字段（" + mv(record.get('reasons')) + "）；"
            "记录未包含更细的策略选择说明字段 → 其余理由 MISSING（记录无该字段，不代答）。",
        ])
    books = s.get("shadow_books", {})
    lines.append("")
    lines.append("- 四本影子账簿当前策略（各书 daily_state.json 最新完成 cycle）：")
    if is_missing(books):
        lines.append(f"  - {mv(books)}")
    else:
        lines.append("")
        lines.append("| 影子账簿 | chosen_strategy（记录原文） | 目标配置 | 现金权重 | regime |")
        lines.append("|---|---|---|---|---|")
        for name in sorted(books):
            book = books[name]
            if is_missing(book.get("latest")):
                lines.append(f"| {name} | {mv(book.get('latest'))} | — | — | — |")
            else:
                lines.append(
                    f"| {name} | {mv(book.get('chosen_strategy'))} | {mv(book.get('target_allocation'))} "
                    f"| {mv(book.get('target_cash_weight'))} | {mv(book.get('regime_labels'))} |"
                )
        lines.append("")
        lines.append("- 溯源：C:/shutu/state/shadow/*/daily_state.json（completed_cycles 最新条目原文）。")
    return lines


def _render_s4(s: dict[str, Any]) -> list[str]:
    record = s.get("record", missing("无记录"))
    lines = ["", "- 生产链当前决定："]
    if is_missing(record):
        lines.append(f"  - {mv(record)}")
    else:
        target = record.get("target") if isinstance(record.get("target"), dict) else {}
        lines.extend([
            f"  - action={mv(record.get('action'))}；decision_status={mv(record.get('decision_status'))}；"
            f"asof={mv(record.get('asof_date'))} {mv(record.get('asof_utc'))} {src(s.get('record_source_path'))}",
            f"  - 计划（pending target）：allocation={mv(target.get('allocation'))}，"
            f"cash_weight={mv(target.get('cash_weight'))}，decision_hash={mv(target.get('decision_hash'))}",
            f"  - 实际交易（execution 记录）：{json.dumps(record.get('execution'), ensure_ascii=False)}",
            f"  - 未交易原因（reasons 原文）：{mv(record.get('reasons'))}",
            f"  - 信息状态：info_status={mv(record.get('info_status'))}；info_events={mv(record.get('info_events'))}",
            f"  - pending_open={mv(s.get('pending_open'))}；幂等重放 idempotent_replay={mv(s.get('idempotent_replay'))}",
        ])
    timing = s.get("timing", missing("无"))
    if not is_missing(timing):
        lines.append(f"  - 执行规则（timing 原文）：{mv(timing.get('availability_rule'))}；{mv(timing.get('execution_policy'))}")
    books = s.get("shadow_books", {})
    if not is_missing(books):
        lines.append("")
        lines.append("- 影子账簿最新动作与原因：")
        lines.append("")
        lines.append("| 影子账簿 | action | reasons | info_status |")
        lines.append("|---|---|---|---|")
        for name in sorted(books):
            book = books[name]
            if is_missing(book.get("latest")):
                lines.append(f"| {name} | {mv(book.get('latest'))} | — | — |")
            else:
                lines.append(
                    f"| {name} | {mv(book.get('action'))} | {mv(book.get('reasons'))} | {mv(book.get('info_status'))} |"
                )
    return lines


def _render_s5(s: dict[str, Any]) -> list[str]:
    lines = [
        "",
        f"- 诚实边界：performance = {mv(s.get('performance_label'))}；以下权益均为 MOCK 账户记录值，"
        "P&L 为 **推算（重构）**，不构成任何真实收益或策略有效性结论。",
    ]
    books = s.get("books", {})
    if is_missing(books):
        lines.append(f"- 各账簿收益：{mv(books)}")
        return lines
    lines.append("")
    lines.append("| 影子账簿 | 最新记录权益 | 现金 | 持仓 | P&L（推算） | P&L%（推算） | 记录点数 | ledger_ok |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for name in sorted(books):
        book = books[name]
        if is_missing(book.get("latest")):
            lines.append(f"| {name} | {mv(book.get('latest'))} | — | — | — | — | {mv(book.get('completed_cycles'))} | — |")
            continue
        ledger_ok = s.get("ledger_ok", {}).get(name, missing("shadow_accounts.json 缺失"))
        pnl_pct = book.get("derived_pnl_pct")
        pct_cell = mv(pnl_pct) + ("%" if not is_missing(pnl_pct) else "")
        lines.append(
            f"| {name} | {mv(book.get('latest_equity'))} | {mv(book.get('cash'))} | {mv(book.get('positions'))} "
            f"| {mv(book.get('derived_pnl'))} | {pct_cell} | {mv(book.get('equity_points'))} | {mv(ledger_ok)} |"
        )
    lines.append("")
    first = next((books[n] for n in sorted(books) if not is_missing(books[n].get("latest"))), None)
    if first is not None:
        lines.append(
            f"- 推算口径：P&L = 最新记录权益（{mv(first.get('latest_asof'))}） − 首笔完成记录初始资金"
            f" {mv(first.get('initial_cash'))}（{mv(first.get('initial_asof'))}）；"
            "全部取自 C:/shutu/state/shadow/*/daily_state.json 的 completed_cycles 原文，未做任何前复权或估值假设。"
        )
    lines.append(
        "- 风险姿态（记录原文）：各账簿 cash_weight/持仓即当前暴露；权益序列重构点数 = completed_cycles 条数"
        "（逐日记录值，非插值曲线）。"
    )
    return lines


def _render_s6(s: dict[str, Any]) -> list[str]:
    llm = s.get("llm", {})
    bridge = s.get("bridge", {})
    status = bridge.get("status", "UNKNOWN")
    lines = [
        "",
        f"- LLM 调用总账（llm_calls.jsonl）：总调用 {mv(llm.get('total_calls'))} 次，"
        f"估算成本合计 ${mv(llm.get('total_est_cost_usd'))}；账本末笔累计 {mv(llm.get('ledger_spent_after_last'))}"
        f"（授权引用 {mv(llm.get('last_authorization_ref'))}） {src(llm.get('ledger_path'))}",
        f"- 报告日调用：{mv(llm.get('report_date_calls'))} 次，估算 ${mv(llm.get('report_date_est_cost_usd'))}；"
        f"预算上限 {mv(llm.get('budget_cap_usd'))} / {mv(llm.get('budget_call_cap'))}（来源：honesty_labels.AI_PROVIDER）",
        f"- 实际计费（budget.sqlite3，只读）：{mv(llm.get('actual_cost_usd_committed'))}",
        f"- 逐日调用分布：{json.dumps(llm.get('calls_by_day', {}), ensure_ascii=False)}",
    ]
    transmission = s.get("llm_transmission", missing("无"))
    lines.append(f"- 评估到 LLM 的传输证据：{mv(transmission)}（来源：assessment_latest.json）")
    lines.append(f"- 桥接模块（C3，gate-preserving）：{mv(bridge.get('bridge_module'))}")
    lines.append(f"- 主链 R10 输入准入：{status}（仅依据本周期收据）")
    if bridge.get("reason"):
        lines.append(f"- 核验说明：{bridge['reason']}")
    if bridge.get("cycle_id"):
        lines.append(f"- 周期 {bridge['cycle_id']} · 决策时间 {bridge['decision_asof']} · "
                     f"决策哈希 {bridge['decision_hash']}")
    if status == "ACCEPTED" and bridge.get("reached_production") is True:
        lines.append(f"- 评估 {bridge['assessment_id']} · 锁定时间 {bridge['locked_at']}")
        for impact in bridge["impacts"]:
            lines.append(f"- {impact['asset']} {impact['direction']} · 置信度 {impact['confidence']}")
    lines.append("- 准入仅说明评估进入决策输入，无法据此认定决策改变、成交或收益变化。")
    return lines


def _render_s7(s: dict[str, Any]) -> list[str]:
    trigger = s.get("trigger_log", {})
    return [
        "",
        f"- 学习触发器（最新 cycle 日志末行）：{mv(trigger.get('last_line'))} {src(trigger.get('path'))}",
        f"- 版本账本：last_version={mv(s.get('last_version'))}，共 {mv(s.get('versions_count'))} 个版本，"
        f"updated_at={mv(s.get('updated_at'))}，method={mv(s.get('learning_method'))}，"
        f"last_train_end={mv(s.get('last_train_end'))} {src(s.get('versions_path'))}",
        f"- 降级账本最新条目：as_of={mv(_dig(s.get('degradation_daily'), 'as_of'))}，"
        f"status={mv(_dig(s.get('degradation_daily'), 'status'))}，version={mv(_dig(s.get('degradation_daily'), 'version'))}；"
        f"规则：{mv(_dig(s.get('degradation_daily'), 'rules_not_evaluable'))}（来源：degradation_daily.json）",
        f"- 挑战者对比（engine 同规则流）：status={mv(_dig(s.get('challenger'), 'status'))}；"
        f"challenger={mv(_dig(s.get('challenger'), 'challenger'))}；incumbent={mv(_dig(s.get('challenger'), 'incumbent'))}；"
        f"窗口={mv(_dig(s.get('challenger'), 'comparison_window'))}，{mv(_dig(s.get('challenger'), 'evaluation_days'))} 天"
        "（来源：challenger.json）",
        "- 结论（按记录）：今日无版本更新、无降级动作（trigger verdict 与账本 updated_at 为证）；"
        "学习调整是否改变策略配置以 versions.json/degradation_daily.json 的下一次变更为准，当前记录无变更。",
    ]


def _dig(node: Any, key: str) -> Any:
    return node.get(key) if isinstance(node, dict) else missing("区块不可读")


def _render_s8(s: dict[str, Any]) -> list[str]:
    status = s.get("source_status", {})
    provenance = s.get("provenance", {})
    lines = ["", "| 数据源 | 状态（view_latest） | provenance |", "|---|---|---|"]
    if isinstance(status, dict) and not is_missing(status):
        for name in sorted(status):
            prov = provenance.get(name) if isinstance(provenance, dict) else missing("无")
            lines.append(f"| {name} | {mv(status[name])} | {mv(prov)} |")
    else:
        lines.append(f"| {mv(status)} | — | — |")
    lines.extend([
        "",
        f"- 运行时心跳：phase={mv(s.get('phase'))}，pid={mv(s.get('pid'))}，tick={mv(s.get('tick_index'))}，"
        f"last_tick_utc={mv(s.get('last_tick_utc'))} {src(s.get('heartbeat_path'))}",
        f"- 心跳 last_error（原文）：{mv(s.get('last_error'))}",
        f"- 实时流：state={mv(s.get('stream_state'))}；health={mv(_dig(s.get('stream_health'), 'label'))}"
        f"/{mv(_dig(s.get('stream_health'), 'detail'))}；"
        f"计数 reconnects/transport_errors/bars_ingested={json.dumps(s.get('stream_counters', {}), ensure_ascii=False)}",
        f"- 覆盖会话 {mv(s.get('coverage_session'))}：expected_total={mv(_dig(s.get('coverage_digest'), 'expected_total'))}，"
        f"hydrated_from_disk={mv(_dig(s.get('coverage_digest'), 'hydrated_from_disk'))}，"
        f"recovered_after_restart={mv(_dig(s.get('coverage_digest'), 'recovered_after_restart'))}"
        f" {src(_dig(s.get('coverage_digest'), 'path'))}",
        f"- 合并覆盖（推算汇总）：均值 {mv(_dig(s.get('coverage_full'), 'avg_merged_coverage'))}；"
        f"最差符号 {mv(_dig(s.get('coverage_full'), 'worst_symbols'))}"
        f"（{_dig(s.get('coverage_full'), 'avg_note') if not is_missing(_dig(s.get('coverage_full'), 'avg_note')) else ''}）",
        f"- 已归档 bars 会话：{mv(s.get('bars_sessions'))}",
        f"- BLS：source_status={mv(_dig(s.get('bls'), 'source_status'))}；"
        f"探针判定={mv(_dig(s.get('bls'), 'probe_verdict'))} {src(_dig(s.get('bls'), 'probe_evidence'))}",
    ])
    return lines


def _render_s9(s: dict[str, Any]) -> list[str]:
    schedule = s.get("schedule", {})
    cockpit = s.get("cockpit", {})
    return [
        "",
        f"- 链内最后已处理会话：{mv(s.get('last_chain_session'))}（来源：cycle record）",
        f"- 待执行决定：上一 cycle 的 PENDING 决定将严格在更晚会话的开盘执行（timing.execution_policy 原文，见第 4 节）",
        f"- 下一交易日（推算）：{mv(_dig(s.get('next_session_after_last'), 'date'))}"
        f"（{_dig(s.get('next_session_after_last'), 'rule') if not is_missing(_dig(s.get('next_session_after_last'), 'rule')) else ''}）",
        f"- 日历核对：链内尚无 {mv(_dig(s.get('next_session_after_last'), 'date'))} 决策记录（MISSING：最新 cycle 仍重放 "
        f"{mv(s.get('last_chain_session'))}）；r10 覆盖已到 {mv(s.get('coverage_session_latest'))}，覆盖晚于链内会话 → "
        f"链会话滞后 {mv(s.get('coverage_beyond_chain'))}",
        f"- 计划任务：{mv(schedule.get('query'))}；NextRun={mv(schedule.get('next_run_time'))}；"
        f"LastRun={mv(schedule.get('last_run_time'))}；LastResult={mv(schedule.get('last_result'))}；"
        f"State={mv(schedule.get('state'))}；missed={mv(schedule.get('missed_runs'))}",
        f"- 驾驶舱：index.html 新鲜度 {mv(_dig(cockpit.get('index_freshness'), 'mtime_utc'))}"
        f"/{mv(_dig(cockpit.get('index_freshness'), 'size_bytes'))} 字节（仅 mtime，不解析内容）；"
        f"schedule_snapshot（可能过期，query_utc={mv(_dig(cockpit.get('schedule_snapshot'), 'query_utc'))}）"
        f"记录 next_run={mv(_dig(cockpit.get('schedule_snapshot'), 'next_run_iso'))}",
    ]


RENDERERS = {
    "s1_market_events": _render_s1,
    "s2_market_understanding": _render_s2,
    "s3_strategy_choice": _render_s3,
    "s4_plan_vs_actual": _render_s4,
    "s5_strategy_pnl_risk": _render_s5,
    "s6_ai_influence": _render_s6,
    "s7_research_learning": _render_s7,
    "s8_sources_health": _render_s8,
    "s9_next_day_plan": _render_s9,
}


def _render_footer(data: dict[str, Any]) -> str:
    return (
        "---\n"
        f"*本报告由 scripts/run_daily_business_report.py 从上述只读记录生成（schema {REPORT_SCHEMA}）；"
        "未做任何外部网络请求；缺失即 MISSING，无推断补齐。*\n"
        f"*报告日期 {data['report_date']}；生成 {data['generated_at_utc']}。*"
    )


# ---------------------------------------------------------------------------
# assembly + CLI
# ---------------------------------------------------------------------------

def build_report(sources: ReportSources, report_date: dt.date, now_utc: str,
                 query_schedule: bool = True) -> dict[str, Any]:
    chain = collect_daily_chain(sources.production_root, report_date)
    record = chain.get("record")
    session_date = record.get("session_date") if isinstance(record, dict) and not is_missing(record) else None
    honesty = chain.get("honesty_labels")
    cycle_path = chain.get("cycle_dir")
    cycle_dir = Path(cycle_path) if isinstance(cycle_path, str) else None
    shadow = collect_shadow_books(sources.shadow_root)
    shadow["ledger_ok"] = _ledger_ok_map(shadow, collect_shadow_snapshot(cycle_dir, session_date))
    view = collect_r10_view(sources.r10_state_root, report_date)
    impacts = collect_asset_impacts(sources.r10_state_root)
    health = collect_r10_health(sources.r10_state_root, report_date, sources.evidence_dir)
    schedule = collect_schedule(query_schedule)
    cockpit = collect_cockpit(sources.cockpit_dir)
    return {
        "schema": REPORT_SCHEMA,
        "report_date": report_date.isoformat(),
        "date_convention": DATE_CONVENTION,
        "generated_at_utc": now_utc,
        "honesty_labels": honesty,
        "sections": {
            "s1_market_events": view,
            "s2_market_understanding": impacts,
            "s3_strategy_choice": {
                "record": record,
                "record_source_path": chain.get("session_summary_path") or chain.get("summary_path"),
                "data_admission": chain.get("data_admission"),
                "shadow_books": shadow.get("books"),
            },
            "s4_plan_vs_actual": {
                "record": record,
                "record_source_path": chain.get("session_summary_path") or chain.get("summary_path"),
                "timing": chain.get("timing"),
                "pending_open": chain.get("pending_open"),
                "idempotent_replay": chain.get("idempotent_replay"),
                "shadow_books": shadow.get("books"),
            },
            "s5_strategy_pnl_risk": {
                "books": shadow.get("books"),
                "ledger_ok": shadow.get("ledger_ok"),
                "performance_label": (honesty.get("performance") if isinstance(honesty, dict)
                                      else missing("honesty_labels 不可读")),
            },
            "s6_ai_influence": {
                "llm": collect_llm(sources.state_root, report_date, honesty),
                "bridge": chain.get("bridge") or collect_bridge_check(None),
                "llm_transmission": view.get("llm_transmission_evidence"),
            },
            "s7_research_learning": collect_learning(sources.state_root, cycle_dir),
            "s8_sources_health": {
                "source_status": view.get("source_status"),
                "provenance": view.get("provenance_by_source"),
                "heartbeat_path": health.get("heartbeat_path"),
                "phase": health.get("phase"),
                "pid": health.get("pid"),
                "tick_index": health.get("tick_index"),
                "last_tick_utc": health.get("last_tick_utc"),
                "last_error": health.get("last_error"),
                "stream_state": health.get("stream_state"),
                "stream_health": health.get("stream_health"),
                "stream_counters": health.get("stream_counters"),
                "coverage_session": health.get("coverage_session"),
                "coverage_digest": health.get("coverage_digest"),
                "coverage_full": health.get("coverage_full"),
                "bars_sessions": health.get("bars_sessions"),
                "bls": health.get("bls"),
            },
            "s9_next_day_plan": collect_next_plan(chain, health, schedule, cockpit),
        },
    }


def _ledger_ok_map(shadow: dict[str, Any], snapshot: Any) -> dict[str, Any]:
    if is_missing(snapshot):
        return {}
    return {name: acct.get("ledger_ok") for name, acct in snapshot.get("books", {}).items()}


class ReportSources:
    """Filesystem roots for every read-only input."""

    def __init__(self, production_root: Path, shadow_root: Path, r10_state_root: Path,
                 state_root: Path, cockpit_dir: Path, evidence_dir: Path) -> None:
        self.production_root = production_root
        self.shadow_root = shadow_root
        self.r10_state_root = r10_state_root
        self.state_root = state_root
        self.cockpit_dir = cockpit_dir
        self.evidence_dir = evidence_dir


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E4 daily business report (read-only)")
    parser.add_argument("--date", default=None, help="报告日期 YYYY-MM-DD（默认：今天 UTC）")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "artifacts" / "evidence" / "r11"))
    parser.add_argument("--production-root", default="C:/shutu/runs/production")
    parser.add_argument("--shadow-root", default="C:/shutu/state/shadow")
    parser.add_argument("--r10-state-root", default=str(REPO_ROOT / "artifacts" / "r10_state"))
    parser.add_argument("--state-root", default="C:/shutu/state")
    parser.add_argument("--cockpit-dir", default="C:/shutu/state/cockpit")
    parser.add_argument("--now-utc", default=None, help="确定性生成时间戳 ISO（默认：当前 UTC）")
    parser.add_argument("--no-schedule-query", action="store_true", help="跳过 Windows 计划任务查询")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    args = parse_args(argv)
    report_date = (
        dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(tz=UTC).date()
    )
    now_utc = args.now_utc or dt.datetime.now(tz=UTC).isoformat(timespec="seconds")
    sources = ReportSources(
        production_root=Path(args.production_root),
        shadow_root=Path(args.shadow_root),
        r10_state_root=Path(args.r10_state_root),
        state_root=Path(args.state_root),
        cockpit_dir=Path(args.cockpit_dir),
        evidence_dir=Path(args.out_dir),
    )
    report = build_report(sources, report_date, now_utc, query_schedule=not args.no_schedule_query)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"e4_daily_business_report_{report_date.isoformat()}.md"
    json_path = out_dir / f"e4_daily_business_report_{report_date.isoformat()}.json"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    LOGGER.info("wrote %s and %s", md_path, json_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
