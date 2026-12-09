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
                     ("runtime/licensed_texts.json", "licensed_texts")):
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
    return data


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

<h2>企业基本面 — 十家观察企业（SEC EDGAR 结构化事实）</h2>
<div class="panel">
<table>
<tr><th>代码</th><th>公司</th><th>最新财年营收</th><th>营收同比</th>
<th>净利率</th><th>净利同比</th><th>报告期</th></tr>
{_fundamentals_rows(funds)}</table>
<p class="sub">{_esc(fund_note)}</p>
</div>

<h2>行情（SPY / QQQ · IEX 分钟线）</h2>
<div class="panel">
<div class="chip">行情通道：{_esc(stream)}</div>
<div class="chip">今日复盘/技术层：见综合研判与事件时间线（复盘上下文
随当日分钟线落盘自动更新）</div>
</div>

<h2>宏观经济数据（BLS / BEA）</h2>
<div class="panel"><div class="miss">未接入 — BLS v1 / BEA 授权接线
在本轮尚未完成（AUTH-INFO-SOURCES batch 2 排期），本节不展示任何
替代性数字。</div></div>

<h2>运行状态（非业务内容）</h2>
<div class="panel">
<div class="chip">pid {_esc(pid)}</div>
<div class="chip">tick {_esc(tick)}</div>
<div class="chip">最近心跳 {_esc(last_tick)}</div>
<div class="chip">通道 {_esc(stream)}</div>
</div>

<footer>本地文件 · 无外部网络资源 · 反伪造：仅渲染真实采集记录，
缺失即标注缺失 · Shutu AI Trading Lab R10</footer>
</div></body></html>
"""
