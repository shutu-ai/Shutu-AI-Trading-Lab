"""Ten-company fundamentals pull (2026-12-09 ruling §3): one gated
companyfacts GET per observation-pool company, multi-period extraction,
fiscal YoY (同比) — written per company under ``<state>/fundamentals/``.

The observation pool is RESEARCH-ONLY (never the trading pool, §7 分离).
Quarterly (环比) extraction is NOT in this round — the honest scope note
travels with the index. The wire loop reuses the tested companyfacts
fetcher: deployment HttpGate + interface-bound authorization + SEC
fair-access User-Agent, ~1 s between wires (SEC fair access: ≤10 req/s).
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from apps.info_gateway.edgar_fundamentals import (
    extract_fundamentals_history,
    make_companyfacts_fetcher,
)

__all__ = ["build_company_payload", "run_pull"]

_RATIOS = ("net_margin", "roe")
_YOY_NOTE = ("fiscal-year over fiscal-year; period ends label the true "
             "fiscal periods (off-calendar FYs stay off-calendar)")


def build_company_payload(ticker: str, cik: int,
                          facts_doc: Mapping[str, Any], *,
                          fetched_utc: str) -> dict[str, Any]:
    """History + honest YoY for one company. A metric with a single
    period has NO YoY row — absence is recorded, never fabricated."""
    history = extract_fundamentals_history(facts_doc, periods=3)
    yoy: dict[str, Any] = {}
    for metric, rows in history["metrics"].items():
        if metric in _RATIOS or len(rows) < 2:
            continue
        prev, cur = rows[1], rows[0]
        if not prev["value"] or not cur["value"]:
            continue
        yoy[metric] = {
            "change": round(cur["value"] / prev["value"] - 1, 4),
            "cur_end": cur["end"], "prev_end": prev["end"],
            "note": _YOY_NOTE,
        }
    return {
        "ticker": ticker, "cik": cik, "entity": history["entity"],
        "history": history, "yoy": yoy, "fetched_utc": fetched_utc,
        "source_id": "edgar_xbrl",
    }


def run_pull(*, pool: Mapping[str, int], authorization: Any, gate: Any,
             out_dir: Path, clock: Callable[[], dt.datetime],
             transport: Callable[..., str] | None = None,
             sleep: Callable[[float], None] = lambda s: None,
             spacing_s: float = 1.0) -> dict[str, Any]:
    """One authorized wire per company, written as
    ``<out_dir>/<TICKER>.json`` + ``index.json`` (honest wire count and
    the quarterly-scope note)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    now = clock()
    wires = 0
    companies: list[str] = []
    for ticker, cik in pool.items():
        fetch = make_companyfacts_fetcher(
            gate, authorization=authorization, cik=int(cik),
            transport=transport)
        doc = fetch({})[0]
        wires += 1
        payload = build_company_payload(
            str(ticker), int(cik), doc, fetched_utc=now.isoformat())
        path = out_dir / f"{ticker}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(path)
        companies.append(str(ticker))
        sleep(spacing_s)
    index_path = out_dir / "index.json"
    index_tmp = index_path.with_suffix(".json.tmp")
    index_tmp.write_text(json.dumps({
        "pulled_utc": now.isoformat(),
        "companies": sorted(companies),
        "wires": wires,
        "quarters_note": "quarterly (环比) extraction pending — annual "
                         "fiscal-YoY only this round",
    }, sort_keys=True), encoding="utf-8")
    index_tmp.replace(index_path)
    return {"wires": wires, "companies": sorted(companies),
            "pulled_utc": now.isoformat()}
