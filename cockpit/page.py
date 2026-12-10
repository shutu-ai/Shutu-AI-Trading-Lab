"""Cockpit page rendering — fintech dashboard HTML components + skeleton.

Pure string building: no I/O, no imports beyond the stdlib ``html`` escaper.
The page is a local single folder: inline CSS + a tiny theme-toggle and
chart-init script, plus a LOCAL ``echarts.min.js`` reference (downloaded
into this directory — no CDN, no external network resource). Light and
dark themes both provided (prefers-color-scheme plus a manual override,
persisted per browser).

Three-state display discipline (产品化整改):
- EXISTS  — the underlying artifact exists (数据存在)
- LATEST  — it is the newest available data of its kind (数据最新)
- SUCCESS — the business outcome succeeded (业务成功)
These are three independent chips, never collapsed into one: a PENDING
cycle EXISTS and is LATEST but is not a SUCCESS, and that is not a
failure either — it renders as its own PENDING chip.
"""

from __future__ import annotations

import html as html_mod
import json

__all__ = [
    "esc",
    "kv_rows",
    "chip",
    "state_chip",
    "state_trio",
    "status_chip",
    "table",
    "ul",
    "details_html",
    "kpi_card",
    "block_html",
    "render_page",
]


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


def state_chip(state: str, present: bool | None = True) -> str:
    """One tri-state chip: ok (true), dim (false), unknown (None)."""
    kind = {True: "ok", False: "dim", None: "unk"}[present]
    return chip(state, kind)


def state_trio(*, exists: bool | None = None, latest: bool | None = None,
               success: bool | None = None, extra: str = "") -> str:
    """The three independent states 数据存在 / 数据最新 / 业务成功, each
    labelled separately; ``extra`` carries additional verbatim chips such
    as PENDING / EXECUTED."""
    parts = [state_chip("EXISTS 数据存在", exists),
             state_chip("LATEST 数据最新", latest),
             state_chip("SUCCESS 业务成功", success)]
    if extra:
        parts.append(extra)
    return '<div class="chips">' + " ".join(parts) + "</div>"


def status_chip(label: str) -> str:
    mapping = {
        "REAL": "ok",
        "NOT_STARTED": "ns",
        "UNKNOWN": "unk",
        "PARTIAL": "warn",
        "BLOCKED": "warn",
    }
    return chip(label, mapping.get(label, "unk"))


def table(headers: list[str], rows: list[list[object]],
          numeric_from: int | None = None) -> str:
    out = ['<div class="twrap"><table><thead><tr>']
    out.extend(f"<th>{esc(h)}</th>" for h in headers)
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        for j, cell in enumerate(row):
            cls = ' class="num"' if numeric_from is not None and j >= numeric_from \
                and not (isinstance(cell, str) and cell.startswith("<")) else ""
            if isinstance(cell, str) and cell.startswith("<"):
                out.append(f"<td>{cell}</td>")
            else:
                out.append(f"<td{cls}>{esc(cell)}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{i if i.startswith('<') else esc(i)}</li>" for i in items) + "</ul>"


def details_html(summary: str, body: str, *, open_: bool = False) -> str:
    """A collapsed-by-default details area — technical evidence, raw
    fields and internal paths live here, never in the main view."""
    return (f"<details{' open' if open_ else ''}><summary>{esc(summary)}"
            f"</summary><div class='details-body'>{body}</div></details>")


def kpi_card(label: str, value: str, *, sub: str = "", kind: str = "unk",
             note: str = "") -> str:
    sub_html = f"<div class='kpi-sub'>{esc(sub)}</div>" if sub else ""
    note_html = f"<div class='kpi-note'>{esc(note)}</div>" if note else ""
    return (f"<div class='kpi kpi-{kind}'><div class='kpi-label'>{esc(label)}"
            f"</div><div class='kpi-value'>{esc(value)}</div>{sub_html}"
            f"{note_html}</div>")


def block_html(block_id: str, title: str, status_label: str, evidence: list[str], body: str,
               extra_header: str = "") -> str:
    ev_attr = esc(" | ".join(evidence)) if evidence else ""
    ev_lines = "".join(f'<div class="ev">证据: {esc(p)}</div>' for p in evidence)
    eh = f"<div class='block-extra'>{extra_header}</div>" if extra_header else ""
    return (
        f'<section class="block" id="{esc(block_id)}" data-status="{esc(status_label)}" '
        f'data-evidence="{ev_attr}">'
        f'<header><h2>{esc(title)}</h2>{eh}{status_chip(status_label)}</header>'
        f"{body}{ev_lines}</section>"
    )


_CSS = """
:root{--bg:#eef1f5;--panel:#ffffff;--panel2:#f7f9fb;--text:#18202a;--muted:#5b6470;
--line:#d9dde3;--line2:#e7ebf0;--accent:#0b62d6;--accent2:#0e7c66;
--ok:#0a7d43;--okbg:#e2f4ea;--ns:#8a6d00;--nsbg:#faf0d3;--dim:#9aa4b0;--dimbg:#eceff3;
--unk:#5b6470;--unkbg:#e8eaee;--warn:#a8321e;--warnbg:#fbe6e0;--head:#eef1f5;
--shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.08);}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#0f1216;--panel:#171b21;--panel2:#1d222a;--text:#e6e9ee;--muted:#98a2ae;
--line:#2c3138;--line2:#262b32;--accent:#5aa2ff;--accent2:#3ecfb0;
--ok:#4cc38a;--okbg:#15301f;--ns:#e2b93b;--nsbg:#33290f;--dim:#6b7580;--dimbg:#20242b;
--unk:#98a2ae;--unkbg:#23272d;--warn:#ff7a5c;--warnbg:#38160e;--head:#20242b;
--shadow:0 1px 2px rgba(0,0,0,.5);}}
html[data-theme="dark"]{--bg:#0f1216;--panel:#171b21;--panel2:#1d222a;--text:#e6e9ee;
--muted:#98a2ae;--line:#2c3138;--line2:#262b32;--accent:#5aa2ff;--accent2:#3ecfb0;
--ok:#4cc38a;--okbg:#15301f;--ns:#e2b93b;--nsbg:#33290f;--dim:#6b7580;--dimbg:#20242b;
--unk:#98a2ae;--unkbg:#23272d;--warn:#ff7a5c;--warnbg:#38160e;--head:#20242b;
--shadow:0 1px 2px rgba(0,0,0,.5);}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.55 "Segoe UI",system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}
.wrap{max-width:1720px;margin:0 auto;padding:18px 20px 28px}
header.top{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:14px}
header.top h1{font-size:19px;margin:0;letter-spacing:.2px}
header.top .sub{color:var(--muted);font-size:12px;flex:1 1 300px}
.topbadge{display:inline-block;border:1px solid var(--line);border-radius:6px;
padding:2px 9px;font-size:11.5px;color:var(--muted);background:var(--panel)}
#themeBtn{border:1px solid var(--line);background:var(--panel);color:var(--text);
border-radius:6px;padding:4px 12px;cursor:pointer;font-size:12px}
.ro-banner{border:1px solid var(--line);background:var(--panel);border-radius:10px;
padding:8px 14px;font-size:12.5px;color:var(--muted);margin-bottom:14px;
box-shadow:var(--shadow)}
.kpi-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
gap:12px;margin-bottom:14px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:12px 14px;min-width:0;box-shadow:var(--shadow)}
.kpi-label{font-size:11.5px;color:var(--muted);letter-spacing:.3px;text-transform:uppercase}
.kpi-value{font-size:22px;font-weight:650;margin-top:3px;font-variant-numeric:tabular-nums;
overflow-wrap:anywhere}
.kpi-sub{font-size:12px;color:var(--muted);margin-top:2px;overflow-wrap:anywhere}
.kpi-note{font-size:11.5px;margin-top:4px;overflow-wrap:anywhere}
.kpi-ok .kpi-value{color:var(--accent2)}.kpi-warn .kpi-value{color:var(--warn)}
.kpi-ns .kpi-value{color:var(--ns)}.kpi-unk .kpi-value{color:var(--text)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:14px}
section.block{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:13px 15px;min-width:0;box-shadow:var(--shadow)}
section.block.wide{grid-column:1/-1}
section.block header{display:flex;justify-content:space-between;align-items:center;
gap:8px;flex-wrap:wrap;border-bottom:1px solid var(--line2);padding-bottom:7px;
margin-bottom:9px}
.block-extra{color:var(--muted);font-size:11.5px;flex:1 1 200px}
h2{font-size:15px;margin:0}h3{font-size:12.5px;margin:13px 0 5px;color:var(--muted);
letter-spacing:.2px;text-transform:uppercase}
.chip{display:inline-block;border-radius:999px;padding:1px 9px;font-size:11.5px;
font-weight:600;white-space:nowrap}
.chip.ok{background:var(--okbg);color:var(--ok)}.chip.ns{background:var(--nsbg);color:var(--ns)}
.chip.unk{background:var(--unkbg);color:var(--unk)}.chip.na{background:var(--unkbg);color:var(--unk)}
.chip.warn{background:var(--warnbg);color:var(--warn)}
.chip.dim{background:var(--dimbg);color:var(--dim)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:4px 0}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{border:1px solid var(--line2);padding:4px 8px;text-align:left;
overflow-wrap:anywhere;vertical-align:top}
thead th{background:var(--head);font-size:11.5px;color:var(--muted);
text-transform:uppercase;letter-spacing:.3px}
td.num{text-align:right;font-variant-numeric:tabular-nums}
table.kv th{width:38%;background:var(--head);font-weight:600;font-size:12px}
.twrap{overflow-x:auto}
ul{margin:6px 0;padding-left:18px}li{margin:3px 0}
.note{color:var(--muted);font-size:12.5px;margin:6px 0}
.mono{font-family:Consolas,ui-monospace,monospace;font-size:12px;overflow-wrap:anywhere}
.ev{color:var(--muted);font-size:11.5px;margin-top:4px;overflow-wrap:anywhere;
font-family:Consolas,ui-monospace,monospace}
details{border:1px solid var(--line2);border-radius:8px;padding:6px 10px;margin:8px 0;
background:var(--panel2)}
details summary{cursor:pointer;font-size:12.5px;color:var(--muted);user-select:none}
details[open] summary{margin-bottom:6px}
.details-body{font-size:12.5px}
footer.page{color:var(--muted);font-size:12px;margin-top:18px}
.chart{width:100%;height:300px;margin-top:8px}
.chart-note{color:var(--muted);font-size:11.5px;margin-top:2px}
.legend-row{display:flex;gap:10px;flex-wrap:wrap;margin:4px 0}
.legend-row .swatch{display:inline-block;width:10px;height:10px;border-radius:2px;
margin-right:4px;vertical-align:middle}
@media (max-width:520px){.wrap{padding:10px 12px}header.top h1{font-size:16px}
table.kv th{width:42%}.kpi-value{font-size:18px}}
"""

_TOGGLE_JS = """
(function(){
var b=document.getElementById('themeBtn');
function applyCharts(){
  try{
    var cs=getComputedStyle(document.documentElement);
    var text=cs.getPropertyValue('--text').trim()||'#333';
    var muted=cs.getPropertyValue('--muted').trim()||'#888';
    var line=cs.getPropertyValue('--line').trim()||'#ddd';
    document.querySelectorAll('.chart').forEach(function(el){
      var id=el.getAttribute('id');
      var spec=(window.COCKPIT_CHARTS||{})[id];
      if(!spec||typeof echarts==='undefined'){return;}
      var inst=echarts.getInstanceByDom(el);
      if(inst){inst.dispose();}
      inst=echarts.init(el,null,{renderer:'canvas'});
      var s=spec();
      s.textStyle={color:text};
      if(s.legend){s.legend.textStyle={color:muted};}
      if(s.xAxis){(Array.isArray(s.xAxis)?s.xAxis:[s.xAxis]).forEach(function(a){
        a.axisLine={lineStyle:{color:line}};a.axisLabel={color:muted};
        if(a.axisName)a.axisNameTextStyle={color:muted};});}
      if(s.yAxis){(Array.isArray(s.yAxis)?s.yAxis:[s.yAxis]).forEach(function(a){
        a.axisLine={lineStyle:{color:line}};a.axisLabel={color:muted};
        a.splitLine={lineStyle:{color:line}};
        if(a.axisName)a.axisNameTextStyle={color:muted};});}
      inst.setOption(s);
      window.addEventListener('resize',function(){try{inst.resize()}catch(e){}});
    });
  }catch(e){}
}
window.COCKPIT_RERENDER_CHARTS=applyCharts;
if(!b)return;
var saved=null;try{saved=localStorage.getItem('cockpit-theme')}catch(e){}
if(saved==='dark'||saved==='light'){document.documentElement.setAttribute('data-theme',saved)}
b.addEventListener('click',function(){
  var el=document.documentElement;
  var next=el.getAttribute('data-theme')==='dark'?'light':'dark';
  el.setAttribute('data-theme',next);
  try{localStorage.setItem('cockpit-theme',next)}catch(e){}
  if(window.COCKPIT_RERENDER_CHARTS)window.COCKPIT_RERENDER_CHARTS();
});
if(window.COCKPIT_RERENDER_CHARTS)window.COCKPIT_RERENDER_CHARTS();
})();
"""


_CHARTS_JS = """
(function(){
var PALETTE=['#0b62d6','#0e7c66','#b7791f','#a8321e','#7c3aed'];
function baseOpt(){
  return {animation:false,grid:{left:56,right:24,top:36,bottom:56},
    tooltip:{trigger:'axis'},legend:{type:'scroll',top:0}};
}
window.COCKPIT_CHARTS={
'chart-equity':function(){
  var D=(window.COCKPIT_CHARTS_DATA||{}).shadow_equity||[];
  if(!D.length)return null;
  var series=D.map(function(c,i){
    return {name:c.account,type:'line',showSymbol:true,
      symbolSize:7,connectNulls:false,
      data:c.points.map(function(p){return [p.session,Number(p.equity)];}),
      itemStyle:{color:PALETTE[i%PALETTE.length]},lineStyle:{width:2}};
  });
  var o=baseOpt();o.series=series;
  o.xAxis={type:'category',boundaryGap:false};
  o.yAxis={type:'value',scale:true,axisName:'equity USD'};
  return o;
},
'chart-weights':function(){
  var D=(window.COCKPIT_CHARTS_DATA||{}).learning_weights||{};
  var stamps=D.stamps||[];
  if(!stamps.length)return null;
  var names=Object.keys(D.series||{}).sort();
  var series=names.map(function(n,i){
    var vals=D.series[n];
    return {name:n,type:'line',showSymbol:false,
      data:vals.map(function(w){return w===null?null:Number(w);}),
      itemStyle:{color:PALETTE[i%PALETTE.length]},lineStyle:{width:1.6}};
  });
  var o=baseOpt();o.series=series;
  o.xAxis={type:'category',data:stamps,axisLabel:{rotate:35,fontSize:9}};
  o.yAxis={type:'value',min:0,max:1,axisName:'weight'};
  return o;
}
};
})();
"""


def render_page(blocks: list[str], generated_at: str,
                charts_payload: dict | None = None) -> str:
    """Assemble the dashboard page. ``charts_payload`` is the verbatim
    artifact data the two real-data charts plot (shadow equity curves,
    learning weight evolution); it is embedded as JSON in a script tag and
    turned into ECharts options by the inline init script. ECharts itself
    is the LOCAL echarts.min.js next to this file — no CDN."""
    title = "Shutu Trading Cockpit"
    wide = {"business-overview", "accounts", "learning", "ai-research",
            "competition", "milestones", "alerts", "report-index"}
    sections = []
    for sec in blocks:
        for bid in wide:
            if f'id="{bid}"' in sec:
                sec = sec.replace('<section class="block"', '<section class="block wide"', 1)
        sections.append(sec)
    joined = "\n".join(sections)
    payload_json = json.dumps(charts_payload or {}, ensure_ascii=False,
                              sort_keys=True)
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
<div class="sub">只读运营控制台 · 最新运行自动发现 · 生成于
<span data-exempt="generated-at">{esc(generated_at)}</span></div>
<span class="topbadge">READ-ONLY</span>
<button id="themeBtn" type="button">明 / 暗</button>
</header>
<div class="ro-banner"><b>只读边界</b>：本页面由 cockpit/generate.py 从本机真实产物一次性生成；
运行目录按目录名时间戳自动发现；SQLite 一律 mode=ro 只读；不含任何可写入交易、账本或授权状态的
接口；除本地 echarts.min.js 外无任何外部网络资源。每个区块独立标注三态：
EXISTS 数据存在 / LATEST 数据最新 / SUCCESS 业务成功 —— PENDING 是合法业务状态，
既不标成功也不标失败；缺失数据如实标注 NOT_STARTED / UNKNOWN，绝不使用占位指标。</div>
<main>
{joined}
</main>
<footer class="page">生成器: cockpit/generate.py（stdlib-only，唯一写入=index.html）·
每区块底部标注证据路径 · 图表库: 本地 echarts.min.js（无 CDN）·
刷新: <span class="mono">pwsh -File cockpit/refresh.ps1</span> 或
<span class="mono">python cockpit/generate.py --out cockpit/index.html</span></footer>
</div>
<script>window.COCKPIT_CHARTS_DATA = {payload_json};</script>
<script src="echarts.min.js"></script>
<script>{_CHARTS_JS}</script>
<script>{_TOGGLE_JS}</script>
</body>
</html>
"""
