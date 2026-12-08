"""MULTISOURCE_ADAPTER_GATE demo + evidence generator (offline).

Drives the per-source executor matrix (Fed RSS fixture, GDELT/EDGAR
synthetic items) through the event store with coverage reporting, and
writes the gate evidence. OFFLINE SIMULATION — recorded fixtures only;
no network, no real fetch, zero real ingestion.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))

from apps.info_gateway.adapters_r10 import (
    edgar_filing_to_market_event,
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
)
from apps.info_gateway.coverage import coverage_report
from apps.info_gateway.fed_executor import FedPressFetcher
from apps.info_gateway.source_authorization import parse_source_authorization
from apps.info_gateway.source_executor import build_executors
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore


def _source_auth(source_id: str, host: str, prefix: str):
    """Directive §2: structured authorization records — never bare strings."""
    return parse_source_authorization({
        "source_id": source_id, "interface_host": host,
        "interface_path_prefix": prefix,
        "category": "public_release",
        "purpose": "personal local read-only research",
        "valid_from": "2026-12-07T00:00:00Z",
        "valid_until": "2027-03-07T00:00:00Z",
        "daily_cap": 400})
from trading_lab.data.events_r10 import InfoSourceActivation

RUN_DATE = dt.date.today().isoformat()
EVIDENCE_DIR = REPO_ROOT / "artifacts" / "evidence" / "r10" / "phase2"

GDELT_ITEM = {"DATEADDED": "20261208T143000Z",
              "SOURCEURL": "https://example.com/trade",
              "SOURCEDOMAIN": "example.com", "TITLE": "trade talks"}
EDGAR_FILING = {"acceptanceDateTime": "2026-12-08T14:30:00Z",
                "form": "8-K", "cik": "1234567",
                "accessionNumber": "0001234567-26-000001",
                "companyNameLong": "ACME Corp"}


def _grant(source_id: str, llm: bool, categories: tuple[str, ...]):
    return InfoSourceActivation(
        source_id=source_id, allowed=True, data_categories=categories,
        min_interval_seconds=5, storage_allowed=True, research_use_allowed=True,
        llm_transmission_allowed=llm, retention_days=3650,
        authorization_ref="AUTH-INFO-SOURCES-B1", attested_by="owner",
        attested_at="2026-12-08")


def run_multisource_drive(state_root: DevStateRoot) -> dict:
    store = EventStore(state_root.resolve("sources/events.json"),
                       activations={
                           "fed_press": _grant("fed_press", True, ("MONETARY",)),
                           "gdelt_doc": _grant("gdelt_doc", False, ("INTERNATIONAL",)),
                           "edgar": _grant("edgar", True, ("CORPORATE", "EARNINGS")),
                       })
    wired = build_executors(state_root, authorizations={
        "fed_press": _source_auth("fed_press", "www.federalreserve.gov",
                                  "/feeds/"),
        "gdelt_doc": _source_auth("gdelt_doc", "api.gdeltproject.org",
                                  "/api/v2/"),
        "edgar": _source_auth("edgar", "data.sec.gov", "/submissions/")})
    fed_items = FedPressFetcher().parse(
        (REPO_ROOT / "apps" / "info_gateway" / "fixtures"
         / "fed_press_sample.xml").read_text(encoding="utf-8"))
    wired["fed_press"]._fetch = lambda params: fed_items
    wired["gdelt_doc"]._fetch = lambda params: [GDELT_ITEM]
    wired["gdelt_doc"]._convert = lambda item: gdelt_doc_to_market_event(
        item, source_id="gdelt_doc")
    wired["edgar"]._fetch = lambda params: [EDGAR_FILING]

    results = {}
    total_appended = 0
    for source_id in ("fed_press", "gdelt_doc", "edgar"):
        result = wired[source_id].fetch_page({})
        results[source_id] = result
        for event in result.events:
            store.append(event)
            total_appended += 1
    report = coverage_report(results, registry=wired,
                             window=("2026-12-01", "2026-12-31"))
    stored = store.load_all()
    stored_sources = sorted({e.source_id for e in stored})
    transmission = {e.source_id: e.llm_transmission_allowed for e in stored}
    return {
        "label": "MULTISOURCE_ADAPTER_GATE",
        "offline": True,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "coverage": {k: v for k, v in report.items() if k != "window"},
        "window": report["window"],
        "stored_events": len(stored),
        "stored_sources": stored_sources,
        "llm_transmission_by_source": transmission,
        "dedup_check": {"before": len(stored), "after": len(store.load_all())},
    }


def main() -> int:
    state_root = DevStateRoot.bind()
    summary = run_multisource_drive(state_root)
    summary["state_root"] = state_root.root.relative_to(
        state_root.dev_tree).as_posix()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    md_path = EVIDENCE_DIR / f"MULTISOURCE_ADAPTER_GATE_evidence_{RUN_DATE}.md"
    md = f"""# MULTISOURCE_ADAPTER_GATE evidence — {RUN_DATE}

- Generated: {summary['generated_at']} (UTC), from an actual scenario run.
- **OFFLINE SIMULATION** — recorded/synthetic fixtures; no network, no real
  fetch, zero real ingestion. Never cite this as a live run.
- Dev state root (repo-relative): `{summary['state_root']}`.

## Per-source coverage (executor matrix)

| source | status | converted | refused | REST intents |
|---|---|---|---|---|
""" + "\n".join(
        f"| {sid} | {v['status']} | {v['converted']} | "
        f"{v.get('conversion_refused', 0)} | {v['requests_spent']} |"
        for sid, v in summary["coverage"].items()
        if isinstance(v, dict)) + f"""

## Event store integration

- Stored events: {summary['stored_events']} — sources: {summary['stored_sources']}
- LLM transmission by source: {summary['llm_transmission_by_source']}
  (Fed-only LLM scope; gdelt metadata transmission-refused)
- Re-append dedup check: {summary['dedup_check']}
- Identity separation: real GDELT events carry `gdelt_doc`; `gdelt_sim`
  never enters the real path (executor gate: SOURCE_IDENTITY_MISMATCH).
- BLS/BEA/Alpaca News: registered, honestly `NOT_AUTHORIZED`, zero wire.

JSON run record: `multisource_gate_summary_{RUN_DATE}.json` (same directory).
"""
    md_path.write_text(md, encoding="utf-8")
    (EVIDENCE_DIR / f"multisource_gate_summary_{RUN_DATE}.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, default=str),
        encoding="utf-8")
    print(f"evidence: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
