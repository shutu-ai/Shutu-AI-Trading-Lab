"""REALTIME_STREAM_OFFLINE_GATE demo + evidence generator (offline).

Runs the deterministic two-session scenario (identical to the gate
test's drive) against the official DevStateRoot, then writes:

- artifacts/evidence/r10/phase2/REALTIME_STREAM_OFFLINE_GATE_evidence_<date>.md
- artifacts/evidence/r10/phase2/realtime_stream_demo_<date>.html

Every number in the artifacts is taken from the actual run output —
nothing is hand-written. OFFLINE SIMULATION throughout: scripted
transports, no network, no vendor contact, no authorization consumed.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))

from apps.market_gateway.stream_gate_scenario import run_two_session_gate
from trading_lab.data.dev_root import DevStateRoot

RUN_DATE = dt.date.today().isoformat()
EVIDENCE_DIR = REPO_ROOT / "artifacts" / "evidence" / "r10" / "phase2"


def main() -> int:
    state_root = DevStateRoot.bind()
    summary = run_two_session_gate(state_root)
    summary["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    # repo-relative root in committed evidence — never a machine-local path
    summary["state_root"] = state_root.root.relative_to(
        state_root.dev_tree).as_posix()

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    md_path = EVIDENCE_DIR / f"REALTIME_STREAM_OFFLINE_GATE_evidence_{RUN_DATE}.md"
    html_path = EVIDENCE_DIR / f"realtime_stream_demo_{RUN_DATE}.html"
    json_path = EVIDENCE_DIR / f"gate_summary_{RUN_DATE}.json"
    md = render_markdown(summary)
    html = render_html(summary)
    md_path.write_text(md, encoding="utf-8")
    html_path.write_text(html, encoding="utf-8")
    json_path.write_text(json.dumps(summary, indent=2, sort_keys=True,
                                    default=str), encoding="utf-8")
    print(f"evidence: {md_path}")
    print(f"demo html: {html_path}")
    return 0


def render_markdown(s: dict) -> str:
    day1, day2 = s["day1"], s["day2"]
    d1, d2 = day1["date"], day2["date"]
    lines = [
        f"# REALTIME_STREAM_OFFLINE_GATE evidence — {RUN_DATE}",
        "",
        f"- Generated: {s['generated_at']} (UTC), from an actual scenario run.",
        "- **OFFLINE SIMULATION** — scripted transports; no network, no vendor",
        "  contact, no authorization consumed. Never cite this as a live run.",
        f"- SDK lock: alpaca-py=={s['sdk_lock']} (verify_sdk_lock passed).",
        f"- Dev state root (DevStateRoot-enforced, repo-relative): `{s['state_root']}`.",
        f"- Calendar supply: {s['supply']['version']} ({s['supply']['window']}).",
        "",
        f"## Day 1 ({d1}) — reconnect + duplicate + late revision + premature + future frame + sweep repair",
        "",
        f"- Session: {day1['session']}",
        f"- Stream stats: connects={day1['stats']['connects']}, "
        f"reconnects={day1['stats']['reconnects']}, "
        f"auth_timeouts={day1['stats']['auth_timeouts']}, "
        f"messages={day1['stats']['messages']}",
        f"- Monitor: bars_ingested={day1['monitor']['bars_ingested']}, "
        f"duplicates={day1['monitor']['duplicates']}, "
        f"revisions={day1['monitor']['revisions']}, "
        f"premature/future refused={day1['monitor']['refusals_premature']}, "
        f"malformed refused={day1['monitor']['malformed_refused']}",
        f"- Coverage after close sweep: expected={day1['coverage']['expected_total']}, "
        f"covered={day1['coverage']['covered_minutes']}, "
        f"backfilled={day1['coverage']['backfilled']} "
        f"({day1['coverage']['requests_spent']} REST intents), "
        f"still_missing={day1['coverage']['still_missing']}",
        f"- Checkpoint watermarks: {day1['checkpoint_watermarks']}",
        "",
        f"## Day 2 ({d2}) — cross-day recovery from checkpoint",
        "",
        f"- Restored from checkpoint: {day2['restored_from_checkpoint']}",
        f"- Coverage after close sweep: expected={day2['coverage']['expected_total']}, "
        f"covered={day2['coverage']['covered_minutes']}, "
        f"backfilled={day2['coverage']['backfilled']}, "
        f"still_missing={day2['coverage']['still_missing']}",
        "",
        "## A3 integration — aggregation and completeness over both days",
        "",
        f"- SPY aggregated bucket counts: {s['aggregation']} "
        "(60m buckets align to clock hours; each day's incomplete open-hour "
        "bucket is dropped — incompleteness is reported, never fabricated).",
        "- Completeness (per symbol per day):",
        "",
        "| symbol | day | expected | present | missing |",
        "|--------|-----|----------|---------|---------|",
    ]
    for symbol, days in s["completeness"].items():
        for label, r in days.items():
            lines.append(f"| {symbol} | {label} | {r['expected_slots']} | "
                         f"{r['present_slots']} | {r['missing_keys']} |")
    lines += ["", f"JSON run record: `gate_summary_{RUN_DATE}.json` "
              "(same directory).", ""]
    return "\n".join(lines)


def render_html(s: dict) -> str:
    day1, day2 = s["day1"], s["day2"]
    d1, d2 = day1["date"], day2["date"]
    day2_covered = day2["coverage"]["covered_minutes"]
    day2_tile = (f"{min(day2_covered.values())}/{day2['coverage']['expected_total']}"
                 if day2_covered else f"0/{day2['coverage']['expected_total']}")
    comp_rows = "".join(
        f"<tr><td>{symbol}</td><td>{label}</td><td>{r['expected_slots']}</td>"
        f"<td>{r['present_slots']}</td><td>{r['missing_keys']}</td></tr>"
        for symbol, days in s["completeness"].items()
        for label, r in days.items())
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>R10 Realtime Stream — Offline Gate Demo</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, sans-serif; margin: 0; background: #f6f7f9; color: #1a1f24; }}
  main {{ max-width: 880px; margin: 0 auto; padding: 24px 16px 48px; }}
  .banner {{ background: #fff3cd; border: 1px solid #e0c068; border-radius: 8px;
             padding: 12px 16px; margin: 16px 0 24px; }}
  h1 {{ font-size: 1.4rem; }} h2 {{ font-size: 1.1rem; margin-top: 28px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 12px; margin: 12px 0; }}
  .tile {{ background: #fff; border: 1px solid #d9dee3; border-radius: 8px; padding: 12px 14px; }}
  .tile .k {{ font-size: .72rem; text-transform: uppercase; letter-spacing: .04em; color: #5a6470; }}
  .tile .v {{ font-size: 1.5rem; font-weight: 650; margin-top: 2px; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; border: 1px solid #d9dee3;
            border-radius: 8px; overflow: hidden; }}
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
  <h1>R10 Realtime Stream — Offline Gate Demo</h1>
  <div class="banner"><strong>OFFLINE SIMULATION.</strong> Scripted transports only —
  no network, no vendor contact, no authorization consumed. This page demonstrates
  the A-line machinery and must never be cited as a live run.</div>
  <p>Generated {s['generated_at']} · SDK lock <code>alpaca-py=={s['sdk_lock']}</code> ·
  state root <code>{s['state_root']}</code></p>

  <h2>Day 1 — {d1} (reconnect · duplicate · late revision · premature · future frame · sweep repair)</h2>
  <div class="grid">
    <div class="tile"><div class="k">bars ingested</div><div class="v">{day1['monitor']['bars_ingested']}</div></div>
    <div class="tile"><div class="k">reconnects</div><div class="v">{day1['stats']['reconnects']}</div></div>
    <div class="tile"><div class="k">duplicates</div><div class="v">{day1['monitor']['duplicates']}</div></div>
    <div class="tile"><div class="k">late revisions</div><div class="v">{day1['monitor']['revisions']}</div></div>
    <div class="tile"><div class="k">premature/future refused</div><div class="v">{day1['monitor']['refusals_premature']}</div></div>
    <div class="tile"><div class="k">backfilled (sweep)</div><div class="v">{day1['coverage']['backfilled']}</div></div>
    <div class="tile"><div class="k">REST intents</div><div class="v">{day1['coverage']['requests_spent']}</div></div>
  </div>
  <p>Coverage after close sweep: expected {day1['coverage']['expected_total']} min/symbol —
  covered {day1['coverage']['covered_minutes']} — still missing {day1['coverage']['still_missing']}.
  Checkpoint watermarks: {day1['checkpoint_watermarks']}.</p>

  <h2>Day 2 — {d2} (cross-day recovery from checkpoint)</h2>
  <div class="grid">
    <div class="tile"><div class="k">checkpoint restored</div><div class="v">{'yes' if day2['restored_from_checkpoint'] else 'NO'}</div></div>
    <div class="tile"><div class="k">bars backfilled</div><div class="v">{day2['coverage']['backfilled']}</div></div>
    <div class="tile"><div class="k">coverage</div><div class="v">{day2_tile}</div></div>
  </div>

  <h2>A3 integration — SPY aggregation buckets over both days</h2>
  <div class="grid">
    <div class="tile"><div class="k">5m bars</div><div class="v">{s['aggregation']['5m']}</div></div>
    <div class="tile"><div class="k">15m bars</div><div class="v">{s['aggregation']['15m']}</div></div>
    <div class="tile"><div class="k">30m bars</div><div class="v">{s['aggregation']['30m']}</div></div>
    <div class="tile"><div class="k">60m bars</div><div class="v">{s['aggregation']['60m']}</div></div>
  </div>
  <p>60m buckets align to clock hours; each day's incomplete open-hour bucket is dropped —
  incompleteness is reported, never fabricated.</p>

  <h2>Completeness — per symbol per day (1m slots)</h2>
  <table>
    <tr><th>symbol</th><th>day</th><th>expected</th><th>present</th><th>missing</th></tr>
    {comp_rows}
  </table>
</main>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
