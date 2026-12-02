"""Cockpit page rendering — HTML helpers and the single-file page skeleton.

Pure string building: no I/O, no imports beyond the stdlib ``html`` escaper.
The page is self-contained (inline CSS + tiny theme-toggle JS, no external
resources), light+dark themed (prefers-color-scheme plus a manual override),
and mobile-readable.
"""

from __future__ import annotations

import html as html_mod

__all__ = [
    "esc",
    "kv_rows",
    "chip",
    "status_chip",
    "table",
    "ul",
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


def status_chip(label: str) -> str:
    mapping = {
        "REAL": "ok",
        "NOT_STARTED": "ns",
        "UNKNOWN": "unk",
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
    wide = {"competition", "milestones", "alerts", "r7-research"}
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
<div class="sub">R5–R7 D 线 · 只读运营控制台（最新运行发现） · 生成于
<span data-exempt="generated-at">{esc(generated_at)}</span></div>
<button id="themeBtn" type="button">明/暗</button>
</header>
<div class="ro-banner"><b>只读边界</b>：本页面由 cockpit/generate.py 从本机真实产物一次性生成；
运行目录按目录名时间戳自动发现（绝不显示旧运行状态）；SQLite 一律 mode=ro 只读；
不含任何可写入交易、账本或授权状态的接口；无外部网络资源。数据缺失的区域如实标注
NOT_STARTED / UNKNOWN / 等待数据，绝不使用占位指标。</div>
<main class="grid">
{joined}
</main>
<footer class="page">生成器: cockpit/generate.py · 每区块底部标注证据路径 ·
重新运行 <span class="mono">pwsh -File cockpit/refresh.ps1</span> 或
<span class="mono">python cockpit/generate.py --out cockpit/index.html</span> 刷新数据。</footer>
</div>
<script>{_TOGGLE_JS}</script>
</body>
</html>
"""
