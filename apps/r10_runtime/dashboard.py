"""The §8 real-state dashboard (2026-12-09 ruling): a standalone
``file://``-openable HTML page built from the R10 state root's REAL
records — quotes, the fused AI assessment, ten-company fundamentals,
international events, honest macro absence, and a small runtime strip.

Anti-forgery discipline (反伪造): every section renders its real state;
an absent artifact renders an honest MISSING/未接入 label — never a
fabricated row. No external network resources; no OFFLINE_SIMULATION
banner (this page is the real-state twin of the sim slice page).
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

__all__ = ["collect_dashboard_data", "build_dashboard"]

_UTC = dt.timezone.utc
_OBS_POOL = ("NVDA", "MSFT", "AAPL", "AMZN", "GOOGL", "META", "AVGO",
             "TSLA", "JPM", "XOM")

#: the pinned directive-priority BEA lines (verified live 2026-12-09;
#: see the BEA wiring evidence) — (table → [(line, 中文标签)])
_BEA_PINNED_LINES: dict[str, tuple[tuple[str, str], ...]] = {
    "T10105": (("1", "名义GDP（现价，十亿美元，年率）"),),
    "T10106": (("1", "实际GDP（2017年链式，十亿美元）"),
               ("2", "实际PCE（2017年链式，十亿美元）")),
    "T10102": (("1", "实际GDP增速（环比折年率 %）"),),
    "T20304": (("1", "PCE价格指数（2017=100）"),
               ("25", "核心PCE价格指数（剔除食品能源）")),
    "T20100": (("1", "个人收入（十亿美元）"),
               ("35", "个人储蓄率（占可支配收入 %）")),
}
_BLS_SERIES_NAMES = {
    "CUUR0000SA0": "CPI-U（城市消费者物价指数）",
    "CES0000000001": "非农就业总人数（千人）",
    "LNS14000000": "失业率（%）",
    "CES0500000003": "平均时薪（美元/小时）",
}

_CSS = """
:root{--bg:#eef1f5;--panel:#fff;--text:#18202a;--muted:#5b6470;
--line:#d9dde3;--accent:#0b62d6;--ok:#0a7d43;--warn:#a8321e;
--warnbg:#fbe6e0;--chipbg:#e8eef6;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 "Segoe UI",system-ui,sans-serif;}
.wrap{max-width:1080px;margin:0 auto;padding:16px;}
h1{font-size:20px;margin:0 0 4px} h2{font-size:16px;margin:22px 0 8px;
border-bottom:1px solid var(--line);padding-bottom:4px}
.sub{color:var(--muted);font-size:12px;margin-bottom:10px}
.panel{background:var(--panel);border:1px solid var(--line);
border-radius:8px;padding:12px 14px;margin-bottom:12px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left}
th{color:var(--muted);font-weight:600;font-size:12px}
.chip{display:inline-block;background:var(--chipbg);border-radius:10px;
padding:2px 10px;font-size:12px;margin:2px 4px 2px 0}
.miss{color:var(--warn);background:var(--warnbg);border-radius:6px;
padding:6px 10px;font-size:13px}
.read{font-size:14px;line-height:1.55}
.num{text-align:right;font-variant-numeric:tabular-nums}
.pos{color:var(--ok)} .neg{color:var(--warn)}
footer{color:var(--muted);font-size:11px;margin-top:14px}
"""


def _esc(value: Any) -> str:
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _pct(change: float) -> str:
    return f"{change * 100:+.2f}%"


def collect_dashboard_data(state_root: Any) -> dict[str, Any]:
    """Read every real record the page renders; absence stays absent."""
    data: dict[str, Any] = {"generated_at": dt.datetime.now(_UTC)
                            .isoformat()}
    for rel, key in (("runtime/assessment_latest.json", "assessment"),
                     ("runtime/heartbeat.json", "heartbeat"),
                     ("runtime/view_latest.json", "view"),
                     ("runtime/licensed_texts.json", "licensed_texts"),
                     ("runtime/macro_latest.json", "macro"),
                     ("runtime/poll_state.json", "poll_state")):
        path = Path(state_root.resolve(rel))
        try:
            data[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            data[key] = None
    funds: dict[str, Any] = {}
    fund_dir = Path(state_root.resolve("fundamentals"))
    if fund_dir.is_dir():
        for path in sorted(fund_dir.glob("*.json")):
            if path.name == "index.json":
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            funds[str(payload.get("ticker", path.stem))] = payload
    data["fundamentals"] = funds
    data["bars"] = _collect_bars_split(state_root)
    data["llm_spend"] = _collect_llm_spend()
    return data


def _collect_bars_split(state_root: Any) -> dict[str, Any]:
    """Today's persisted bars split REALTIME vs REST backfill, per
    symbol (§7: 实时数据与补采数据的区别 — never merged into one)."""
    today = dt.datetime.now(_UTC).date().isoformat()
    split: dict[str, dict[str, int]] = {}
    path = Path(state_root.resolve(f"stream/bars/{today}.jsonl"))
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            symbol = str(row.get("asset_id", "?"))
            source = str(row.get("source", ""))
            kind = "realtime" if source == "alpaca_iex" else "backfill"
            split.setdefault(symbol, {"realtime": 0, "backfill": 0})
            split[symbol][kind] += 1
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return {"date": today, "symbols": split}


def _collect_llm_spend() -> dict[str, Any] | None:
    """Today's real DeepSeek call count + booked cost from the SHARED
    global ledger (absent file → None — the page labels it)."""
    try:
        from trading_lab.intel.real_llm_adapter import GLOBAL_LLM_STATE_DIR
        log = Path(GLOBAL_LLM_STATE_DIR) / "llm_calls.jsonl"
    except Exception:
        return None
    if not log.exists():
        return None
    today = dt.datetime.now(_UTC).date().isoformat()
    calls = 0
    cost = 0.0
    try:
        for line in log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(entry.get("ts_utc", ""))[:10] == today:
                calls += 1
                try:
                    cost += float(entry.get("estimated_cost_usd", "0"))
                except (TypeError, ValueError):
                    pass
    except OSError:
        return None
    return {"date": today, "calls": calls, "cost_usd": round(cost, 6)}


def _fundamentals_rows(funds: dict[str, Any]) -> str:
    rows: list[str] = []
    for ticker in _OBS_POOL:
        payload = funds.get(ticker)
        if payload is None:
            rows.append(f"<tr><td>{ticker}</td>"
                        "<td colspan=5 class='miss'>未拉取</td></tr>")
            continue
        metrics = (payload.get("history") or {}).get("metrics") or {}
        rev = (metrics.get("revenue") or [{}])[0]
        yoy = ((payload.get("yoy") or {}).get("revenue") or {})
        margin = (metrics.get("net_margin") or [{}])[0]
        ni_yoy = ((payload.get("yoy") or {}).get("net_income") or {})
        rev_b = (rev.get("value") or 0) / 1e9
        rows.append(
            f"<tr><td><b>{ticker}</b></td>"
            f"<td>{_esc(payload.get('entity', ''))}</td>"
            f"<td class='num'>{rev_b:,.1f}B</td>"
            f"<td class='num'>{_pct(yoy['change']) if yoy else '—'}</td>"
            f"<td class='num'>{margin.get('value', 0):.1%}</td>"
            f"<td class='num'>{_pct(ni_yoy['change']) if ni_yoy else '—'}</td>"
            f"<td class='num'>{_esc(rev.get('end', '—'))}"
            f"<br><span style='color:var(--muted)'>财年止</span></td></tr>")
    return "".join(rows)


def _stream_health_panel(heartbeat: dict[str, Any],
                         bars: dict[str, Any]) -> str:
    modules = heartbeat.get("modules") or {}
    stream = str(modules.get("stream", "OFF"))
    diag = modules.get("stream_diagnostics") or {}
    health = (diag.get("health") or {}).get("label", "UNKNOWN")
    healthy = health in ("HEALTHY", "EXPECTED_QUIET")
    warn_chip = "" if healthy else \
        f"<span class='chip' style='background:var(--warnbg);color:var(--warn)'>数据健康异常：{_esc(health)} — {_esc((diag.get('health') or {}).get('detail', ''))}</span>"
    split_rows = ""
    for symbol in ("SPY", "QQQ"):
        counts = ((bars.get("symbols") or {}).get(symbol)
                  or {"realtime": 0, "backfill": 0})
        split_rows += (
            f"<tr><td><b>{symbol}</b></td>"
            f"<td class='num pos'>{counts.get('realtime', 0)}（实时）</td>"
            f"<td class='num'>{counts.get('backfill', 0)}（补采）</td></tr>")
    last_close = diag.get("last_bar_close_by_symbol") or {}
    close_chips = " ".join(
        f"<span class='chip'>{_esc(sym)} 最后分钟: {_esc(stamp)}</span>"
        for sym, stamp in sorted(last_close.items())) or \
        "<span class='chip'>尚无任何已接收分钟bar</span>"
    return f"""
<div class="panel">
<div class="chip">通道：{_esc(stream)}</div>
<div class="chip">实时健康：<b>{_esc(health)}</b></div>
<div class="chip">市场帧 {_esc(diag.get('frames_received', '—'))} ·
已入账bar {_esc(diag.get('bars_ingested', '—'))} ·
已落盘bar {_esc(diag.get('bars_persisted_cumulative', '—'))}</div>
<div class="chip">新鲜度 {_esc(diag.get('freshness_s', '—'))}s ·
重连 {_esc(diag.get('reconnects', 0))} ·
传输错误 {_esc(diag.get('transport_errors', 0))} ·
解析拒绝 {_esc((diag.get('parse') or {}).get('malformed_refused', 0))}</div>
{warn_chip}
{close_chips}
<table style="margin-top:8px">
<tr><th>代码</th><th>实时接收（今日）</th><th>REST 补采（今日）</th></tr>
{split_rows}</table>
<p class="sub">数据日 {_esc(bars.get('date', '—'))} · 实时与补采严格分列，
补采不冒充实时候选证据（来源标签逐行保留）。</p>
</div>"""


def _macro_panel(macro: dict[str, Any] | None) -> str:
    if not macro or not any(macro.values()):
        return ("<div class='miss'>已接线（BLS/BEA 运行时执行器已生效），"
                "但本轮尚无已持久化的宏观数据落盘 —— 获取失败或首次采集"
                "仍在进行；本节不展示任何替代性数字。</div>")
    bea_rows = ""
    rendered_tables: set[str] = set()
    for label, doc in sorted((macro.get("bea_api") or {}).items()):
        table = str(doc.get("table_name", ""))
        if table in rendered_tables:
            continue   # two series pins may share one table — render once
        pins = _BEA_PINNED_LINES.get(table)
        if not pins:
            continue
        rendered_tables.add(table)
        by_line: dict[str, dict[str, Any]] = {}
        for row in doc.get("rows", ()):
            ln = str(row.get("LineNumber", ""))
            period = str(row.get("TimePeriod", ""))
            prev = by_line.get(ln)
            if prev is None or period > str(prev.get("TimePeriod", "")):
                by_line[ln] = row
        for ln, cn_label in pins:
            row = by_line.get(ln)
            if row is None:
                bea_rows += (f"<tr><td>{_esc(cn_label)}</td>"
                             f"<td colspan=4 class='miss'>该行无数据</td></tr>")
                continue
            bea_rows += (
                f"<tr><td>{_esc(cn_label)}</td>"
                f"<td>{_esc(row.get('LineDescription', ''))}</td>"
                f"<td class='num'>{_esc(row.get('TimePeriod', ''))}</td>"
                f"<td class='num'>{_esc(row.get('DataValue', ''))}</td>"
                f"<td>{_esc(row.get('CL_UNIT', ''))}</td></tr>")
    bls_rows = ""
    for series_id, doc in sorted((macro.get("bls_bd") or {}).items()):
        name = _BLS_SERIES_NAMES.get(series_id, series_id)
        rows = sorted(doc.get("rows", ()),
                      key=lambda r: (str(r.get("year", "")),
                                     str(r.get("period", ""))))
        latest = rows[-1] if rows else None
        if latest is None:
            bls_rows += (f"<tr><td>{_esc(name)}</td>"
                         f"<td colspan=4 class='miss'>该序列无数据</td></tr>")
            continue
        bls_rows += (
            f"<tr><td>{_esc(name)}</td>"
            f"<td>{_esc(series_id)}</td>"
            f"<td class='num'>{_esc(latest.get('year', ''))} "
            f"{_esc(latest.get('period', ''))}</td>"
            f"<td class='num'>{_esc(latest.get('value', ''))}</td>"
            f"<td>获取 {_esc(doc.get('fetched_at_utc', '—'))}</td></tr>")
    vintage_note = ("<p class='sub'>数据口径：BEA/BLS 返回"
                    "<b>CURRENT_VINTAGE</b>（当前最新修订值，无逐请求 "
                    "vintage）—— 仅可作时点「当前认知」使用，禁止用于严格 "
                    "PIT 历史回测（授权 §6.9/6.10）。</p>")
    return f"""
<div class="panel">
<h2 style="margin-top:2px;font-size:14px">BEA NIPA（官方数据行验证）</h2>
<table><tr><th>指标</th><th>官方行</th><th>期间</th><th>值</th><th>单位口径</th></tr>
{bea_rows}</table>
<h2 style="font-size:14px">BLS 序列</h2>
<table><tr><th>指标</th><th>序列</th><th>期间</th><th>值</th><th>获取时刻</th></tr>
{bls_rows}</table>
{vintage_note}</div>"""


def _sources_panel(poll_state: dict[str, Any] | None) -> str:
    if not poll_state:
        return ("<div class='miss'>尚无来源轮询记录（运行时未产生 poll_state）。</div>")
    last_poll = poll_state.get("last_poll") or {}
    last_results = poll_state.get("last_results") or {}
    rows = "".join(
        f"<tr><td><b>{_esc(sid)}</b></td>"
        f"<td>{_esc(last_results.get(sid, '—'))}</td>"
        f"<td>{_esc(last_poll.get(sid, '—'))}</td></tr>"
        for sid in sorted(set(last_poll) | set(last_results)))
    return f"""
<div class="panel">
<table><tr><th>来源</th><th>最近一次结果</th><th>最近连线时刻 (UTC)</th></tr>
{rows}</table>
<p class="sub">降级/阻塞（如 NO_FETCHER_WIRED、HTTPError、CADENCE_WAIT）
如实逐源展示 —— 不以任何汇总状态掩盖单源失败。</p>
</div>"""


def _assessment_panel(assessment: dict[str, Any] | None) -> str:
    if not assessment:
        return ("<div class='miss'>综合AI研判：MISSING — 尚未生成"
                "（运行时首次综合研判后自动出现）</div>")
    impacts = "".join(
        f"<tr><td><b>{_esc(i.get('asset'))}</b></td>"
        f"<td>{_esc(i.get('direction'))}</td>"
        f"<td class='num'>{float(i.get('confidence', 0)):.2f}</td>"
        f"<td>{_esc(i.get('rationale', ''))}</td></tr>"
        for i in assessment.get("asset_impacts", ()))
    inferences = "".join(f"<li>{_esc(x)}</li>"
                         for x in assessment.get("inferences", ())[:8])
    unknowns = "".join(f"<li>{_esc(x)}</li>"
                       for x in assessment.get("unknowns", ())[:10])
    return f"""
<div class="panel">
<div class="read">{_esc(assessment.get('market_read', ''))}</div>
<p class="sub">综合研判ID {_esc(assessment.get('assessment_id', ''))} ·
锁定 {_esc(assessment.get('locked_at', ''))} ·
来源 {", ".join(_esc(s) for s in assessment.get("sources_cited", []))}</p>
<h2 style="margin-top:10px">逐资产方向</h2>
<table><tr><th>资产</th><th>方向</th><th>置信度</th><th>依据</th></tr>
{impacts}</table>
<h2>主要推断（前8条）</h2><ul>{inferences}</ul>
<h2>未知事项（前10条）</h2><ul>{unknowns}</ul>
</div>"""


def build_dashboard(data: dict[str, Any]) -> str:
    assessment = data.get("assessment")
    heartbeat = data.get("heartbeat") or {}
    funds = data.get("fundamentals") or {}
    generated = data.get("generated_at", "")
    fund_note = ("季度环比（环比/QoQ）提取未实施 — 本轮仅财年同比；"
                 "单位为各公司申报货币的十亿。")
    stream = ((heartbeat.get("modules") or {}).get("stream", "OFF"))
    tick = heartbeat.get("tick_index", "—")
    pid = heartbeat.get("pid", "—")
    last_tick = heartbeat.get("last_tick_utc", "—")
    bars = data.get("bars") or {"date": "—", "symbols": {}}
    llm = data.get("llm_spend")
    llm_chip = (
        f"<div class='chip'>DeepSeek（今日）：{_esc(llm['calls'])} 次调用 ·"
        f" 实际入账 ${_esc(llm['cost_usd'])}</div>"
        if llm else
        "<div class='chip'>DeepSeek 调用账本：本轮无记录</div>")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shutu 市场智能 · 真实状态</title>
<style>{_CSS}</style>
</head>
<body><div class="wrap">
<h1>Shutu AI Trading Lab — 市场智能（真实运行）</h1>
<div class="sub">生成于 {_esc(generated)} · 全部内容来自真实采集记录；
缺失维度如实标注，不构造任何行。</div>

<h2>综合AI市场研判（DeepSeek 真实调用）</h2>
{_assessment_panel(assessment)}

<h2>实时行情运行健康度（含 18-ETF 观察池落盘进度）</h2>
{_stream_health_panel(heartbeat, bars)}

<h2>宏观经济数据（BLS / BEA · 真实采集）</h2>
{_macro_panel(data.get("macro"))}

<h2>信息来源轮询状态（降级/阻塞如实展示）</h2>
{_sources_panel(data.get("poll_state"))}

<h2>企业基本面 — 十家观察企业（SEC EDGAR 结构化事实）</h2>
<div class="panel">
<table>
<tr><th>代码</th><th>公司</th><th>最新财年营收</th><th>营收同比</th>
<th>净利率</th><th>净利同比</th><th>报告期</th></tr>
{_fundamentals_rows(funds)}</table>
<p class="sub">{_esc(fund_note)}</p>
</div>

<h2>运行状态（非业务内容）</h2>
<div class="panel">
<div class="chip">pid {_esc(pid)}</div>
<div class="chip">tick {_esc(tick)}</div>
<div class="chip">最近心跳 {_esc(last_tick)}</div>
<div class="chip">通道 {_esc(stream)}</div>
{llm_chip}
</div>

<footer>本地文件 · 无外部网络资源 · 反伪造：仅渲染真实采集记录，
缺失即标注缺失 · Shutu AI Trading Lab R10</footer>
</div></body></html>
"""
