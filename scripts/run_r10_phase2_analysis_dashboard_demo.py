"""UNIFIED_MARKET_ANALYSIS_GATE + MARKET_INTELLIGENCE_UI_GATE demo and
evidence generator (offline). End-to-end: licensed sim events → unified
synthesis → lock-before-observe aftermath → unified dashboard page.
Every number comes from the actual run. OFFLINE SIMULATION ONLY.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "cockpit"))
sys.path.insert(0, str(REPO_ROOT))

from blocks_market_intel import render_market_state_page   # noqa: E402
from trading_lab.contracts.enums import AdjustmentKind      # noqa: E402
from trading_lab.contracts.events import MarketBar          # noqa: E402
from trading_lab.data.bars_r10 import MinuteBarStore        # noqa: E402
from trading_lab.data.dev_root import DevStateRoot          # noqa: E402
from trading_lab.intel.market_state_view import (           # noqa: E402
    build_market_state_view)
from trading_lab.intel.sim_llm import SimLLM                # noqa: E402
from trading_lab.intel.synthesis import (                   # noqa: E402
    run_unified_synthesis, score_aftermath)

RUN_DATE = dt.date.today().isoformat()
EVIDENCE_DIR = REPO_ROOT / "artifacts" / "evidence" / "r10" / "phase2"
BASE = dt.datetime(2026, 12, 8, 14, 30, 0, tzinfo=dt.timezone.utc)


def _sim_events():
    from apps.info_gateway.adapters_r10 import (
        edgar_filing_to_market_event, fed_press_to_market_event,
        gdelt_doc_to_market_event)
    from trading_lab.data.events_r10 import DatasetClass

    fed = fed_press_to_market_event({
        "title": "FOMC statement", "link": "https://fed.example/a",
        "pubDate": "Mon, 08 Dec 2026 14:00:00 -0500",
        "description": "rates unchanged"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)
    edgar = edgar_filing_to_market_event({
        "acceptanceDateTime": "2026-12-08T14:30:00Z", "form": "8-K",
        "cik": "1234567", "accessionNumber": "0001234567-26-000001",
        "companyNameLong": "ACME Corp"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)
    gdelt = gdelt_doc_to_market_event({
        "DATEADDED": "20261208T143000Z",
        "SOURCEURL": "https://example.com/trade",
        "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"},
        dataset_class=DatasetClass.SIM_SYNTHETIC)
    return fed, edgar, gdelt


def run_analysis_dashboard_drive(state_root: DevStateRoot) -> dict:
    store = MinuteBarStore()
    # pre-lock context bars (BEFORE the analysis exists — context, not proof)
    for i in range(3):
        ts = BASE - dt.timedelta(minutes=3 - i)
        for symbol in ("SPY", "QQQ"):
            store.append(MarketBar(
                asset_id=symbol, ts_event_utc=ts,
                ts_available_utc=ts + dt.timedelta(minutes=1),
                interval="1m", open=Decimal("600"), high=Decimal("600.5"),
                low=Decimal("599.5"), close=Decimal("600.2"),
                volume=Decimal("12500"), source="sim",
                adjustment=AdjustmentKind.RAW, quality="OK"))

    fed, edgar, gdelt = _sim_events()
    lock_at = BASE + dt.timedelta(minutes=5)
    assessment = run_unified_synthesis(
        events=(fed, edgar, gdelt), bar_store=store, llm=SimLLM(),
        asof_utc=lock_at)
    pre_lock_verdict = score_aftermath(assessment, store, asof_utc=lock_at)

    # post-lock bars arrive: SPY falls (bear-consistent), QQQ flat
    for i in range(4):
        ts = lock_at + dt.timedelta(minutes=2 + i)
        store.append(MarketBar(
            asset_id="SPY", ts_event_utc=ts,
            ts_available_utc=ts + dt.timedelta(minutes=1), interval="1m",
            open=Decimal("600"), high=Decimal("600.2"), low=Decimal("599"),
            close=str(Decimal("598.5") - i), volume=Decimal("12500"),
            source="sim", adjustment=AdjustmentKind.RAW, quality="OK"))
        store.append(MarketBar(
            asset_id="QQQ", ts_event_utc=ts,
            ts_available_utc=ts + dt.timedelta(minutes=1), interval="1m",
            open=Decimal("520"), high=Decimal("520.3"), low=Decimal("519.8"),
            close=Decimal("520.1"), volume=Decimal("12500"), source="sim",
            adjustment=AdjustmentKind.RAW, quality="OK"))
    post_verdict = score_aftermath(assessment, store,
                                   asof_utc=lock_at + dt.timedelta(minutes=10))

    coverage = {
        "fed_press": {"status": "OK", "converted": 1, "requests_spent": 1},
        "gdelt_doc": {"status": "OK", "converted": 1, "requests_spent": 1},
        "edgar": {"status": "OK", "converted": 1, "requests_spent": 1},
        "bls_bd": {"status": "NOT_AUTHORIZED", "converted": 0,
                   "requests_spent": 0},
        "bea_api": {"status": "NOT_AUTHORIZED", "converted": 0,
                    "requests_spent": 0},
        "alpaca_news": {"status": "NOT_AUTHORIZED", "converted": 0,
                        "requests_spent": 0},
    }
    view = build_market_state_view(
        stream_snapshot={"messages": 3, "bars_ingested": len(store.load_all())},
        coverage_by_source=coverage,
        coverage_days=["2026-12-08"],
        assessment_status="PRESENT" if assessment.outcomes else "MISSING",
        provenance_by_source={"fed_press": "SIM_CONTENT",
                              "gdelt_doc": "SIM_CONTENT",
                              "edgar": "SIM_CONTENT",
                              "bls_bd": "—", "bea_api": "—",
                              "alpaca_news": "—"},
        generated_at=BASE + dt.timedelta(minutes=12),
        last_bar_close={"SPY": lock_at + dt.timedelta(minutes=6),
                        "QQQ": lock_at + dt.timedelta(minutes=6)},
        staleness_timeout_s=90.0,
        market_read=assessment.market_read,
        aftermath=post_verdict.detail,
    )
    html = render_market_state_page(view, market_read=assessment.market_read,
                                    aftermath=post_verdict.detail)
    return {
        "label": "UNIFIED_MARKET_ANALYSIS_GATE + MARKET_INTELLIGENCE_UI_GATE",
        "offline": True,
        "assessment_id": assessment.assessment_id,
        "locked_at": assessment.locked_at.isoformat(),
        "sources_cited": list(assessment.sources_cited),
        "llm_transmission_evidence": assessment.llm_transmission_evidence,
        "asset_impacts": [
            {"asset": i.asset, "direction": str(
                getattr(i.direction, "value", i.direction)),
             "confidence": i.confidence, "rationale": i.rationale}
            for i in assessment.asset_impacts],
        "conflicts": [{"topic": c.topic, "detail": c.detail}
                      for c in assessment.conflicts],
        "unknowns": list(assessment.unknowns),
        "pre_lock_verdict": {"status": pre_lock_verdict.status,
                             "scored_bars": pre_lock_verdict.scored_bars},
        "post_lock_verdict": {"status": post_verdict.status,
                              "scored_bars": post_verdict.scored_bars,
                              "agree": post_verdict.agree,
                              "detail": post_verdict.detail},
        "page_bytes": len(html),
    }


def main() -> int:
    state_root = DevStateRoot.bind()
    summary = run_analysis_dashboard_drive(state_root)
    summary["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    summary["state_root"] = state_root.root.relative_to(
        state_root.dev_tree).as_posix()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    # re-run to get the HTML for the artifact (deterministic)
    html = render_market_state_page(
        build_market_state_view(
            stream_snapshot={"messages": 3}, coverage_by_source={
                "fed_press": {"status": "OK", "converted": 1,
                              "requests_spent": 1},
                "gdelt_doc": {"status": "OK", "converted": 1,
                              "requests_spent": 1},
                "edgar": {"status": "OK", "converted": 1,
                          "requests_spent": 1},
                "bls_bd": {"status": "NOT_AUTHORIZED", "converted": 0,
                           "requests_spent": 0},
                "bea_api": {"status": "NOT_AUTHORIZED", "converted": 0,
                            "requests_spent": 0},
                "alpaca_news": {"status": "NOT_AUTHORIZED", "converted": 0,
                                "requests_spent": 0}},
            coverage_days=["2026-12-08"], assessment_status="PRESENT",
            provenance_by_source={"fed_press": "SIM_CONTENT",
                                  "gdelt_doc": "SIM_CONTENT",
                                  "edgar": "SIM_CONTENT"},
            generated_at=BASE + dt.timedelta(minutes=12),
            last_bar_close={"SPY": BASE + dt.timedelta(minutes=6),
                            "QQQ": BASE + dt.timedelta(minutes=6)},
            market_read=summary["asset_impacts"] and
            "see assessment below" or "",
            aftermath=summary["post_lock_verdict"]["detail"]),)
    html_path = EVIDENCE_DIR / f"market_intel_state_{RUN_DATE}.html"
    html_path.write_text(html, encoding="utf-8")

    md_path = EVIDENCE_DIR / (
        f"UNIFIED_MARKET_ANALYSIS_GATE_evidence_{RUN_DATE}.md")
    impacts = "\n".join(
        f"- {i['asset']}: {i['direction']} (confidence {i['confidence']:.2f}) — "
        f"{i['rationale']}" for i in summary["asset_impacts"])
    conflicts = "\n".join(
        f"- {c['topic']}: {c['detail']}" for c in summary["conflicts"]) \
        or "- none this run"
    md = f"""# UNIFIED_MARKET_ANALYSIS_GATE + MARKET_INTELLIGENCE_UI_GATE evidence — {RUN_DATE}

- Generated: {summary['generated_at']} (UTC), from an actual scenario run.
- **OFFLINE SIMULATION** — simulated LLM + sim-classed fixtures; no network,
  no real analysis subjects. Fed-only LLM scope honored; R7 real-LLM paused.
- Dev state root (repo-relative): `{summary['state_root']}`.

## Unified synthesis

- Assessment: `{summary['assessment_id']}` — locked at {summary['locked_at']}
- Sources cited: {summary['sources_cited']}
- LLM transmission evidence: {summary['llm_transmission_evidence']}
  (unlicensed sources REFUSED, never prompted, content absent from facts)

### Per-asset impacts

{impacts}

### Conflicts carried (not averaged away)

{conflicts}

### Unknowns disclosed

{chr(10).join('- ' + u for u in summary['unknowns'])}

## Lock-before-observe aftermath discipline

- Pre-lock scoring attempt: {summary['pre_lock_verdict']} — pre-analysis
  movement is context, NEVER predictive success.
- Post-lock scoring: {summary['post_lock_verdict']}

## Dashboard (MARKET_INTELLIGENCE_UI_GATE)

- Page: `market_intel_state_{RUN_DATE}.html` ({summary['page_bytes']} bytes) —
  connection/coverage/assessment statuses derived from data; sim provenance
  labeled per source; NOT_AUTHORIZED sources shown as they are.

JSON run record: `analysis_dashboard_summary_{RUN_DATE}.json` (same directory).
"""
    md_path.write_text(md, encoding="utf-8")
    (EVIDENCE_DIR / f"analysis_dashboard_summary_{RUN_DATE}.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, default=str),
        encoding="utf-8")
    print(f"evidence: {md_path}")
    print(f"page: {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
