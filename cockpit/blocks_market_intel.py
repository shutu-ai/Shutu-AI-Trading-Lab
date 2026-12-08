"""Market Intelligence dashboard blocks (D线 D1'/D2') — R10 独立页面.

Renders a standalone ``file://``-openable HTML page from an
OFFLINE_SIMULATION slice result. Reuses cockpit/page.py primitives
(esc/table/kpi_card/chip/state_trio — pure string builders) but carries
its own skeleton: the ops cockpit's render_page is title/banner-pinned
and stays untouched. No external network resources; no ECharts yet
(tables + chips carry the data; charts are deliberately deferred to
avoid infra churn).

Anti-forgery discipline (反伪造):
- the OFFLINE_SIMULATION banner is mandatory on every render;
- every source label carries its ``_sim`` suffix verbatim;
- an empty run renders NOT_STARTED/EMPTY chips — never fabricated rows;
- transmission refusals render with their full reason list;
- analysis fields (facts / inferences / rationale / unknowns / …) render
  as distinct labeled sections, mirroring the schema separation;
- aftermath rows label their BASELINE convention (final = first
  post-event bar's open) and the price-path cards label theirs (last
  pre-event close) — two different baselines, both named (review
  finding 9);
- price-path charts are LOCAL inline SVG (no external chart assets).
"""

from __future__ import annotations

from decimal import Decimal

from page import chip, esc, kpi_card, state_trio, table

__all__ = ["render_market_intel_page"]

_BANNER = (
    "OFFLINE_SIMULATION — 合成行情 + 模拟事件 + 模拟LLM + 隔离模拟预算。"
    "非真实行情、非真实LLM调用、不构成任何前向有效性声明。")

_CSS = """
:root{--bg:#eef1f5;--panel:#fff;--text:#18202a;--muted:#5b6470;--line:#d9dde3;
--accent:#0b62d6;--ok:#0a7d43;--okbg:#e2f4ea;--warn:#a8321e;--warnbg:#fbe6e0;
--simbg:#fdf3d8;--simline:#8a6d00;}
@media (prefers-color-scheme:dark){:root{--bg:#0f1216;--panel:#171b21;
--text:#e6e9ee;--muted:#98a2ae;--line:#2c3138;--accent:#5aa2ff;--ok:#4cc38a;
--okbg:#15301f;--warn:#ff7a5c;--warnbg:#38160e;--simbg:#33290f;--simline:#e2b93b;}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 system-ui,'Segoe UI',sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:20px 16px}
.banner{border:1px solid var(--simline);background:var(--simbg);color:var(--text);
border-radius:8px;padding:10px 14px;font-weight:600;margin-bottom:16px}
header.top{display:flex;justify-content:space-between;align-items:baseline;
margin-bottom:8px}header.top h1{font-size:20px;margin:0}
.sub{color:var(--muted);font-size:12px;margin-bottom:14px}
section{background:var(--panel);border:1px solid var(--line);border-radius:8px;
padding:12px 14px;margin-bottom:14px}section h2{font-size:15px;margin:0 0 8px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:10px;margin-bottom:14px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:8px;
padding:10px 12px}.kpi-label{color:var(--muted);font-size:12px}
.kpi-value{font-size:18px;font-weight:700;margin-top:2px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-top:1px solid var(--line);padding:6px 8px;text-align:left;
vertical-align:top}th{color:var(--muted);font-weight:600;border-top:none}
.chips span{display:inline-block;border-radius:999px;padding:2px 10px;
font-size:12px;margin-right:6px;border:1px solid var(--line)}
.chip-ok{background:var(--okbg);color:var(--ok)}
.chip-dim{background:var(--warnbg);color:var(--warn)}
.chip-unk{background:var(--panel);color:var(--muted)}
.card{border:1px solid var(--line);border-radius:8px;padding:10px 12px;
margin-bottom:10px}.card h3{margin:0 0 6px;font-size:14px}
.card h4{margin:8px 0 2px;font-size:12px;color:var(--muted);text-transform:none}
.card ul{margin:2px 0 4px 18px;padding:0}
.muted{color:var(--muted)}.refused{color:var(--warn)}
footer{color:var(--muted);font-size:12px;margin-top:10px}
"""


def _kpi(label: str, value: str) -> str:
    return kpi_card(label, value)


def _pipeline_status(result, generated_at: str) -> str:
    ran = bool(result.analyses) or bool(result.events)
    label = "PIPELINE_OK" if result.analyses else (
        "NOT_STARTED" if not ran else "NO_ANALYSES")
    chips = state_trio(exists=bool(result.events),
                       latest=bool(result.events),   # no data: no freshness claim
                       success=bool(result.analyses))
    kpis = "".join([
        _kpi("事件入库 (store)", str(result.events_ingested)),
        _kpi("准入分钟bar (admitted)", str(getattr(result, "bar_tally", {}).get(
            "bars_admitted", 0))),
        _kpi("分析产出 (gated)", str(len(result.analyses))),
        _kpi("传输拒绝 (fail-closed)", str(len(result.refusals))),
        _kpi("证据登记", str(len(result.evidence))),
        _kpi("模拟预算占用", f"${result.budget_occupied_usd}"),
    ])
    return (f'<div class="kpis">{kpis}</div>'
            f'<section><h2>流水线状态 Pipeline status</h2>{chips}'
            f'<div class="muted">状态: {esc(label)} · 生成于 {esc(generated_at)}'
            f"</div></section>")


def _events_block(result) -> str:
    rows = [[
        e["event_id"], e["source_id"], e["category"],
        e["actual_available_at"], e["license_scope"],
        "YES" if e["llm_transmission_allowed"] else "NO (fail-closed)",
    ] for e in result.events]
    if not rows:
        rows = [["EMPTY — 无事件", "", "", "", "", ""]]
    body = table(["event_id", "source", "category", "actual_available",
                  "license", "LLM transmission"], rows)
    return f'<section><h2>事件流 Event stream</h2>{body}</section>'


def _analyses_block(result) -> str:
    if not result.analyses:
        return ('<section><h2>AI 结构化分析 Structured analyses</h2>'
                '<span class="chip unk">NOT_STARTED</span>'
                '<div class="muted">EMPTY — 无分析产出</div></section>')
    cards = []
    for a in result.analyses:
        facts = "".join(
            f"<li>{esc(f.statement)} <span class='muted'>[{esc(f.kind.value)}"
            f" → {esc(f.evidence_ref)}]</span></li>" for f in a.facts)
        inferences = "".join(f"<li>{esc(i)}</li>" for i in a.inferences) or \
            "<li class='muted'>无</li>"
        contradictions = "".join(
            f"<li>{esc(c)}</li>" for c in a.contradicting_evidence) or \
            "<li class='muted'>无登记</li>"
        unknowns = "".join(f"<li>{esc(u)}</li>" for u in a.unknowns) or \
            "<li class='muted'>无</li>"
        discipline = (f"{a.dataset_class.value} · {a.run_mode.value} · "
                      f"{a.evidence_grade.value}")
        cards.append(
            f"<div class='card'><h3>{esc(a.analysis_id)} · {esc(a.category.value)}"
            f"</h3>"
            f"<div class='chips'>{chip(a.impact_direction.value, 'ok')}"
            f"{chip(f'horizon {a.impact_horizon.value}', 'unk')}"
            f"{chip(f'confidence {a.confidence}', 'unk')}"
            f"{chip(SIM_LABEL_CHIP, 'unk')}"
            f"{chip(discipline, 'unk')}</div>"
            f"<h4>事实 Facts</h4><ul>{facts}</ul>"
            f"<h4>推断 Inferences</h4><ul>{inferences}</ul>"
            f"<h4>依据 Rationale</h4><p>{esc(a.rationale)}</p>"
            f"<h4>影响对象 Impact targets</h4><p>{esc(', '.join(a.impact_targets))}</p>"
            f"<h4>矛盾证据 Contradicting evidence</h4><ul>{contradictions}</ul>"
            f"<h4>未知项 Unknowns</h4><ul>{unknowns}</ul>"
            f"<h4>后效窗口 Aftermath</h4><p>{a.aftermath_horizon_minutes} min</p>"
            f"</div>")
    return ('<section><h2>AI 结构化分析 Structured analyses</h2>'
            + "".join(cards) + "</section>")


SIM_LABEL_CHIP = "OFFLINE_SIMULATION"


def _refusals_block(result) -> str:
    rows = [[
        r.event_id, f"<span class='refused'>{esc(r.refusal_kind)}</span>",
        esc("; ".join(r.verdict.reasons)) or "—",
    ] for r in result.refusals]
    if not rows:
        rows = [["EMPTY — 无拒绝", "", ""]]
    body = table(["event_id", "refusal", "reasons (fail-closed audit)"], rows)
    note = ('<div class="muted">未授权来源永不进入 LLM(双门判定,拒绝即审计)。'
            "</div>") if result.refusals else ""
    return f'<section><h2>传输拒绝 Transmission refusals</h2>{body}{note}</section>'


def _corroboration_block(result) -> str:
    rows = [[
        c.event_id, c.asset, c.predicted.value, c.realized_direction.value,
        c.agreement.value, c.note,
    ] for c in result.corroborations]
    if not rows:
        rows = [["EMPTY", "", "", "", "", "— 无已完成的分析对照"]]
    body = table(["event", "asset", "predicted", "realized", "agreement",
                  "note (correlation, not causation)"], rows)
    return f'<section><h2>行情交叉验证 Cross-validation</h2>{body}</section>'


def _aftermath_block(result) -> str:
    """Round-3 P1-3: PENDING windows show move-so-far explicitly labeled
    non-final; only COMPLETE windows render a final aftermath move."""
    rows = []
    for a in result.aftermaths:
        if a.status.value == "COMPLETE":
            move = "—" if a.final_move_bps is None else \
                f"{a.final_move_bps} bps (final)"
        else:
            move = "—" if a.move_so_far_bps is None else \
                f"{a.move_so_far_bps} bps (move so far — 非最终)"
        rows.append([a.event_id, a.asset, f"{a.horizon_minutes} min",
                     a.status.value, move])
    if not rows:
        rows = [["EMPTY", "", "", "NOT_STARTED", "—"]]
    body = table(["event", "asset", "horizon", "window",
                  "aftermath move (final only when COMPLETE)"], rows)
    note = ('<div class="muted">基线口径: final/move-so-far 以<b>首根事后 bar 开盘</b>'
            "为基线;价格路径卡的 baseline 是<b>事前收盘</b>——两个口径,均已标注。</div>")
    return (f'<section><h2>事件后效跟踪 Aftermath</h2>{body}{note}</section>')


def _price_chart_svg(series) -> str:
    """Local inline-SVG price path (§4 acceptance): closes around the
    event window with the pre-event baseline as a dashed line. No
    external chart assets, no network resources."""
    points = series.get("points") or ()
    if len(points) < 2:
        return ""
    closes = [Decimal(p[1]) for p in points]
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or Decimal("1")
    width, height = 320, 72
    n = len(points)
    coords = []
    for i, close in enumerate(closes):
        x = 2 + i * (width - 4) / (n - 1)
        y = 6 + float((hi - close) / span) * (height - 12)
        coords.append(f"{x:.1f},{y:.1f}")
    baseline_y = 6 + float(
        (hi - Decimal(series["baseline_close"])) / span) * (height - 12)
    return (f"<svg width='{width}' height='{height}' role='img' "
            "aria-label='OFFLINE_SIMULATION price path'>"
            f"<line x1='2' y1='{baseline_y:.1f}' x2='{width - 2}' "
            f"y2='{baseline_y:.1f}' stroke='var(--muted)' "
            "stroke-dasharray='4,3'/>"
            f"<polyline fill='none' stroke='var(--accent)' "
            f"points='{' '.join(coords)}'/></svg>")


def _price_paths_block(result) -> str:
    series = getattr(result, "chart_series", ()) or ()
    if not series:
        return ('<section><h2>价格路径 Price paths</h2>'
                '<div class="muted">EMPTY — 无价格路径数据</div></section>')
    cards = []
    for s in series:
        svg = _price_chart_svg(s)
        cards.append(
            f"<div class='card'><h3>{esc(s['event_id'])} · {esc(s['asset'])}"
            f"</h3><p class='muted'>事前收盘基线 baseline {esc(s['baseline_close'])} · "
            f"窗口 {esc(s['status'])}</p>{svg}</div>")
    return ('<section><h2>价格路径 Price paths (OFFLINE_SIMULATION)</h2>'
            + "".join(cards) + "</section>")


def _budget_block(result) -> str:
    body = (f"<p>隔离模拟账本(独立 JSONL,行级 OFFLINE_SIMULATION 标记;非真实账本):"
            f"</p><p><b>占用 ${esc(str(result.budget_occupied_usd))}</b></p>"
            f"<p class='muted'>真实调用账本不在本阶段;接入统一全局账本需另行授权。</p>")
    return f'<section><h2>模拟预算 Simulated budget</h2>{body}</section>'


def _data_quality_block(result) -> str:
    sources = sorted({e["source_id"] for e in result.events}) or \
        ["(empty run — no sources)"]
    items = "".join(
        f"<li><code>{esc(s)}</code> — SIM fixture source (合成数据)</li>"
        for s in sources)
    bars_note = "行情源: <code>alpaca_iex_sim</code> — SIM fixture (合成 1m bars)"
    body = (f"<ul>{items}</ul><p class='muted'>{bars_note}</p>"
            "<p class='muted'>所有来源均为离线模拟 fixture;真实源接入需对应 AUTH 批准。</p>")
    return f'<section><h2>数据质量与来源 Data quality</h2>{body}</section>'


def render_market_intel_page(result, *, generated_at: str) -> str:
    """Render the standalone Market Intelligence page for a slice result."""
    blocks = [
        _pipeline_status(result, generated_at),
        _events_block(result),
        _analyses_block(result),
        _refusals_block(result),
        _corroboration_block(result),
        _aftermath_block(result),
        _price_paths_block(result),
        _budget_block(result),
        _data_quality_block(result),
    ]
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>Market Intelligence — OFFLINE SIMULATION</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n<div class=\"wrap\">\n"
        "<header class=\"top\"><h1>Market Intelligence</h1>"
        f"<span class=\"muted\">R10 · {esc(generated_at)}</span></header>\n"
        f"<div class=\"banner\">{esc(_BANNER)}</div>\n"
        + "\n".join(blocks)
        + f"\n<footer>OFFLINE_SIMULATION page · generated {esc(generated_at)} · "
          "local file, no network resources</footer>\n</div>\n</body>\n</html>\n")


# ---------------------------------------------------------------------------
# D-line: unified market state page (consumes MarketStateView from A/B/C)
# ---------------------------------------------------------------------------

def render_market_state_page(view, *, market_read: str = "",
                             aftermath: str = "") -> str:
    """Standalone market-intelligence page over the unified view. Every
    block renders its missing/unauthorized state truthfully; statuses come
    FROM the view (data-derived), never hand-set here."""
    from datetime import timezone as _tz

    # cockpit stays standalone (realops independence test): NO trading_lab
    # imports — the view arrives as a frozen dataclass and is read by
    # attribute (duck-typed: generated_at/source_status/last_bar_close/...)
    for required in ("generated_at", "source_status", "last_bar_close",
                     "connection", "assessment_status", "coverage_days"):
        if not hasattr(view, required):
            raise TypeError(
                f"render_market_state_page expects a unified market state "
                f"view; missing attribute {required!r}")
    generated = view.generated_at.astimezone(_tz.utc).isoformat()
    source_rows = "".join(
        f"<tr><td>{sid}</td><td><code>{status}</code></td>"
        f"<td>{view.provenance_by_source.get(sid, '—')}</td></tr>"
        for sid, status in sorted(view.source_status.items())) or (
        "<tr><td colspan=3>NO SOURCE DATA</td></tr>")
    watermark_rows = "".join(
        f"<tr><td>{asset}</td><td>{stamp}</td></tr>"
        for asset, stamp in sorted(view.last_bar_close.items())) or (
        "<tr><td colspan=2>NO BARS — DISCONNECTED</td></tr>")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shutu Market Intelligence — Unified State</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, sans-serif; margin: 0; background: #f6f7f9; color: #1a1f24; }}
  main {{ max-width: 920px; margin: 0 auto; padding: 24px 16px 48px; }}
  .banner {{ background: #fff3cd; border: 1px solid #e0c068; border-radius: 8px;
             padding: 12px 16px; margin: 16px 0 24px; }}
  h1 {{ font-size: 1.4rem; }} h2 {{ font-size: 1.05rem; margin-top: 28px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }}
  .kpi {{ background: #fff; border: 1px solid #d9dee3; border-radius: 8px; padding: 12px 14px; }}
  .kpi .k {{ font-size: .72rem; text-transform: uppercase; letter-spacing: .04em; color: #5a6470; }}
  .kpi .v {{ font-size: 1.4rem; font-weight: 650; margin-top: 2px; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; border: 1px solid #d9dee3; }}
  th, td {{ padding: 8px 12px; text-align: left; border-bottom: 1px solid #e6eaee; font-size: .92rem; }}
  th {{ background: #eef1f4; }}
  code {{ background: #eef1f4; padding: 1px 5px; border-radius: 4px; }}
  .note {{ font-size: .85rem; color: #5a6470; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #14171a; color: #e4e8ec; }}
    .banner {{ background: #3a3117; border-color: #8a6d1a; }}
    .kpi, table {{ background: #1d2126; border-color: #333a42; }}
    th {{ background: #262c33; }} td, th {{ border-color: #333a42; }}
    code {{ background: #262c33; }} .note {{ color: #9aa4af; }}
  }}
</style>
</head>
<body>
<main>
  <h1>Shutu Market Intelligence — Unified State</h1>
  <div class="banner"><strong>OFFLINE / SIMULATION AWARENESS.</strong> Statuses are derived
  from data, never asserted. Simulated and real provenance are labeled per source;
  missing, stale and unauthorized states are shown as they are.</div>
  <p class="note">Generated {generated} · coverage days: {", ".join(view.coverage_days) or "none"}</p>

  <h2>Realtime stream</h2>
  <div class="kpis">
    <div class="kpi"><div class="k">connection</div><div class="v"><code>{view.connection}</code></div></div>
    <div class="kpi"><div class="k">assessment</div><div class="v"><code>{view.assessment_status}</code></div></div>
    <div class="kpi"><div class="k">staleness window</div><div class="v">{view.staleness_timeout_s:.0f}s</div></div>
  </div>
  <h2>AI market read</h2>
  <p><strong>{market_read or "NO ASSESSMENT — analysis not completed"}</strong></p>
  <p class="note">Aftermath verification: {aftermath or "none recorded"}</p>

  <h2>Source coverage &amp; authorization</h2>
  <table><tr><th>source</th><th>status</th><th>provenance</th></tr>{source_rows}</table>

  <h2>Latest watermarks</h2>
  <table><tr><th>symbol</th><th>last complete minute</th></tr>{watermark_rows}</table>
</main>
</body>
</html>
"""
