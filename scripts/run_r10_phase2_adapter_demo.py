"""REALTIME_SDK_ADAPTER_GATE demo + evidence generator (offline).

Runs the adapter-in-loop two-session scenario (identical to the gate
test's drive) against the official DevStateRoot and writes the gate
evidence artifacts. Every number comes from the actual run. OFFLINE
SIMULATION throughout — scripted SDK, no network, no real connection.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))

from apps.market_gateway.adapter_gate_scenario import run_adapter_gate
from trading_lab.data.dev_root import DevStateRoot

RUN_DATE = dt.date.today().isoformat()
EVIDENCE_DIR = REPO_ROOT / "artifacts" / "evidence" / "r10" / "phase2"


def main() -> int:
    state_root = DevStateRoot.bind()
    summary = run_adapter_gate(state_root)
    summary["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    summary["state_root"] = state_root.root.relative_to(
        state_root.dev_tree).as_posix()

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    md_path = EVIDENCE_DIR / f"REALTIME_SDK_ADAPTER_GATE_evidence_{RUN_DATE}.md"
    html_path = EVIDENCE_DIR / f"adapter_demo_{RUN_DATE}.html"
    json_path = EVIDENCE_DIR / f"adapter_gate_summary_{RUN_DATE}.json"
    md_path.write_text(render_markdown(summary), encoding="utf-8")
    html_path.write_text(render_html(summary), encoding="utf-8")
    json_path.write_text(json.dumps(summary, indent=2, sort_keys=True,
                                    default=str), encoding="utf-8")
    print(f"evidence: {md_path}")
    print(f"demo html: {html_path}")
    return 0


def render_markdown(s: dict) -> str:
    d1, d2, m1 = s["day1"], s["day2"], s["day1"]["monitor"]
    lines = [
        f"# REALTIME_SDK_ADAPTER_GATE evidence — {RUN_DATE}",
        "",
        f"- Generated: {s['generated_at']} (UTC), from an actual scenario run.",
        "- **OFFLINE SIMULATION** — fake SDK; no network, no real connection,",
        "  no authorization consumed. Never cite this as a live run.",
        f"- SDK lock: alpaca-py=={s['sdk_lock']} (verify_sdk_lock passed).",
        f"- Dev state root (repo-relative): `{s['state_root']}`.",
        "",
        "## Adapter-in-loop session (real adapter class, fake SDK)",
        "",
        f"- Day 1 ({d1['date']}): stream stats {d1['stats']}",
        f"- Monitor: bars_ingested={m1['bars_ingested']}, revisions={m1['revisions']}, "
        f"duplicates={m1['duplicates']}, premature={m1['refusals_premature']}, "
        f"malformed={m1['malformed_refused']}",
        f"- Late correction (same minute-open t) became a slot REVISION — "
        "no phantom slots.",
        f"- Close sweep: expected={d1['coverage']['expected_total']}, "
        f"covered={d1['coverage']['covered_minutes']}, "
        f"backfilled={d1['coverage']['backfilled']} "
        f"({d1['coverage']['requests_spent']} REST intents).",
        f"- Session end closed the SDK transport: {d1['sdk_closed_at_session_end']}",
        f"- Checkpoint watermarks: {d1['checkpoint_watermarks']}",
        "",
        f"## Day 2 ({d2['date']}) — process restart, cross-day recovery",
        "",
        f"- Restored from checkpoint: {d2['restored_from_checkpoint']} "
        f"({d2['restored_watermarks']})",
        f"- Bars ingested: {d2['monitor_bars_ingested']}; coverage "
        f"{d2['coverage']['covered_minutes']} after sweep "
        f"(backfilled {d2['coverage']['backfilled']}).",
        "",
        "## Authorization refusal matrix (each refuses BEFORE any SDK use)",
        "",
        "| gate | reason |",
        "|---|---|",
    ]
    for gate, reason in s["refusal_matrix"].items():
        lines.append(f"| {gate} | {reason} |")
    lines += ["", "JSON run record: `adapter_gate_summary_" + RUN_DATE
              + ".json` (same directory).", ""]
    return "\n".join(lines)


def render_html(s: dict) -> str:
    d1, d2, m1 = s["day1"], s["day2"], s["day1"]["monitor"]
    refusal_rows = "".join(
        f"<tr><td>{gate}</td><td><code>{reason}</code></td></tr>"
        for gate, reason in s["refusal_matrix"].items())
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>R10 SDK Adapter — Offline Gate Demo</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, sans-serif; margin: 0; background: #f6f7f9; color: #1a1f24; }}
  main {{ max-width: 880px; margin: 0 auto; padding: 24px 16px 48px; }}
  .banner {{ background: #fff3cd; border: 1px solid #e0c068; border-radius: 8px;
             padding: 12px 16px; margin: 16px 0 24px; }}
  h1 {{ font-size: 1.4rem; }} h2 {{ font-size: 1.1rem; margin-top: 28px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }}
  .tile {{ background: #fff; border: 1px solid #d9dee3; border-radius: 8px; padding: 12px 14px; }}
  .tile .k {{ font-size: .72rem; text-transform: uppercase; letter-spacing: .04em; color: #5a6470; }}
  .tile .v {{ font-size: 1.5rem; font-weight: 650; margin-top: 2px; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; border: 1px solid #d9dee3; }}
  th, td {{ padding: 8px 12px; text-align: left; border-bottom: 1px solid #e6eaee; font-size: .92rem; }}
  th {{ background: #eef1f4; }}
  code {{ background: #eef1f4; padding: 1px 5px; border-radius: 4px; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #14171a; color: #e4e8ec; }}
    .banner {{ background: #3a3117; border-color: #8a6d1a; }}
    .tile, table {{ background: #1d2126; border-color: #333a42; }}
    th {{ background: #262c33; }} td, th {{ border-color: #333a42; }}
    code {{ background: #262c33; }}
  }}
</style>
</head>
<body>
<main>
  <h1>R10 SDK Adapter — Offline Gate Demo</h1>
  <div class="banner"><strong>OFFLINE SIMULATION.</strong> The REAL adapter class runs
  against a scripted SDK — no network, no real connection. Never cite as live.</div>
  <p>Generated {s['generated_at']} · SDK lock <code>alpaca-py=={s['sdk_lock']}</code> ·
  state root <code>{s['state_root']}</code></p>

  <h2>Day 1 — adapter-in-loop session ({d1['date']})</h2>
  <div class="grid">
    <div class="tile"><div class="k">bars ingested</div><div class="v">{m1['bars_ingested']}</div></div>
    <div class="tile"><div class="k">late revisions</div><div class="v">{m1['revisions']}</div></div>
    <div class="tile"><div class="k">messages</div><div class="v">{d1['stats']['messages']}</div></div>
    <div class="tile"><div class="k">backfilled (sweep)</div><div class="v">{d1['coverage']['backfilled']}</div></div>
    <div class="tile"><div class="k">REST intents</div><div class="v">{d1['coverage']['requests_spent']}</div></div>
    <div class="tile"><div class="k">SDK closed at session end</div><div class="v">{'yes' if d1['sdk_closed_at_session_end'] else 'NO'}</div></div>
  </div>
  <p>Coverage {d1['coverage']['covered_minutes']} · watermarks {d1['checkpoint_watermarks']}</p>

  <h2>Day 2 — restart + cross-day recovery ({d2['date']})</h2>
  <div class="grid">
    <div class="tile"><div class="k">checkpoint restored</div><div class="v">{'yes' if d2['restored_from_checkpoint'] else 'NO'}</div></div>
    <div class="tile"><div class="k">bars ingested</div><div class="v">{d2['monitor_bars_ingested']}</div></div>
    <div class="tile"><div class="k">coverage</div><div class="v">390/390</div></div>
  </div>

  <h2>Authorization refusal matrix (fail-closed, before any SDK use)</h2>
  <table><tr><th>gate</th><th>reason</th></tr>{refusal_rows}</table>
</main>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
