"""EDGAR enterprise fundamentals (2026-12-09 directive §5).

Ticker→CIK resolution via the EDGAR full-text search API
(``efts.sec.gov`` — reachable from this egress, unlike
``www.sec.gov/files`` which is IP-blocked); structured facts via
``data.sec.gov/api/xbrl/companyfacts/`` (public structured facts —
within the standing EDGAR authorization scope "公开申报元数据和结构化
财务事实"). Every wire passes the deployment HttpGate and the executor's
rate/day-budget gates like any other source.

The observation pool (NVDA/MSFT/AAPL/AMZN/GOOGL/META/AVGO/TSLA/JPM/XOM)
is RESEARCH-ONLY — it never widens the trading pool (§7 分离).
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

__all__ = [
    "resolve_cik", "extract_fundamentals", "extract_fundamentals_history",
    "make_companyfacts_fetcher",
]

_EDGAR_GATE_PATHS = ("data.sec.gov",)


def resolve_cik(ticker: str, *, transport: Callable[..., str],
                name_hint: str | None = None) -> int:
    """Resolve a ticker to its CIK via the EDGAR FTS API. The display
    name must embed the ticker verbatim — a fuzzy hit never resolves.
    Multi-class names (Alphabet "(GOOG, GOOGL)") and abbreviated tickers
    (JPM) miss the ticker query → ``name_hint`` runs a company-name
    query whose display must contain BOTH the hint and the ticker."""
    import re
    from urllib.parse import quote

    def _fts(query: str) -> dict[str, Any]:
        url = ("https://efts.sec.gov/LATEST/search-index"
               f"?q={quote(chr(34) + query + chr(34))}&forms=10-K"
               "&dateRange=custom&startdt=2024-01-01&enddt=2026-12-31")
        text = transport(url, {"User-Agent":
                               "ShutuTradingLab/0.3 (local research)"})
        return json.loads(text)

    want = ticker.upper()
    queries: list[tuple[str, str | None]] = [(ticker, None)]
    if name_hint:
        queries.append((name_hint, name_hint))
    for query, hint in queries:
        doc = _fts(query)
        for hit in doc.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            display = " ".join(
                str(n) for n in source.get("display_names") or [])
            ciks = source.get("ciks") or []
            parens = " ".join(re.findall(r"\(([^)]*)\)", display))
            ticker_ok = re.search(rf"\b{re.escape(want)}\b", parens) \
                is not None
            hint_ok = hint is None or hint.lower() in display.lower()
            if ticker_ok and hint_ok and ciks:
                return int(str(ciks[0]).lstrip("0") or "0")
    raise ValueError(
        f"CIK_UNRESOLVED: {ticker!r} — no FTS hit with a verbatim "
        "ticker match")


_US_GAAP = "us-GAAP"
# the structured fundamentals the directive §5 names, mapped to us-GAAP
# XBRL concepts (first present tag wins)
_METRICS: dict[str, tuple[str, ...]] = {
    "revenue": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax"),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "gross_profit": ("GrossProfit",),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment",
              "PaymentsToAcquireProductiveAssets"),
    "debt": ("LongTermDebtNoncurrent", "LongTermDebt",
             "DebtLongtermAndShorttermCombinedAmount"),
    "stockholders_equity": ("StockholdersEquity",),
}


def extract_fundamentals_history(facts_doc: Mapping[str, Any],
                                 *, periods: int = 3) -> dict[str, Any]:
    """Multi-period ANNUAL (form 10-K, fp=FY) history for the §5 metrics
    (2026-12-09 ruling §3 历史变化/同比): per metric, one row per distinct
    fiscal period end, most recent first — a restated row (same end,
    later ``filed`` date) supersedes the older filing. Derived ratios are
    emitted PER aligned period (inputs sharing the same fiscal end — a
    mixed-period ratio is silently wrong). Fiscal period ends are carried
    verbatim: an off-calendar FY (NVDA ends January) is visible in
    ``end``/``fy``, never silently mapped to calendar years."""
    entity = str(facts_doc.get("entityName", ""))
    all_facts = facts_doc.get("facts") or {}
    # the real wire uses the lowercase taxonomy key 'us-gaap' (found on
    # the first real NVDA fetch, 2026-12-09 §6)
    gaap = all_facts.get("us-gaap") or all_facts.get("us-GAAP") or {}
    out: dict[str, Any] = {"entity": entity, "metrics": {}}
    by_metric: dict[str, dict[str, tuple[str, Mapping[str, Any], str]]] = {}
    for metric, tags in _METRICS.items():
        ends: dict[str, tuple[str, Mapping[str, Any], str]] = {}
        for tag in tags:
            node = gaap.get(tag) or {}
            for unit, entries in (node.get("units") or {}).items():
                for entry in entries:
                    if str(entry.get("form", "")) != "10-K" or \
                            str(entry.get("fp", "")) != "FY":
                        continue
                    end = str(entry.get("end", ""))
                    if not end:
                        continue
                    filed = str(entry.get("filed", ""))
                    cur = ends.get(end)
                    if cur is None or filed > cur[0]:
                        ends[end] = (filed, entry, unit)
        rows = [
            {"value": float(entry.get("val", 0)), "end": end,
             "fy": entry.get("fy"), "fp": entry.get("fp"), "unit": unit}
            for end, (filed, entry, unit)
            in sorted(ends.items(), key=lambda kv: kv[0], reverse=True)
        ][:periods]
        if rows:
            by_metric[metric] = {r["end"]: r["value"] for r in rows}
            out["metrics"][metric] = rows
    rev = by_metric.get("revenue", {})
    net = by_metric.get("net_income", {})
    equity = by_metric.get("stockholders_equity", {})
    margins = []
    roes = []
    for end in sorted(rev, reverse=True):
        if end in net and rev[end] and net[end]:
            margins.append({"value": round(net[end] / rev[end], 6),
                            "unit": "ratio", "end": end})
        if end in net and end in equity and rev[end] and net[end] \
                and equity[end]:
            roes.append({"value": round(net[end] / equity[end], 6),
                         "unit": "ratio", "end": end})
    if margins:
        out["metrics"]["net_margin"] = margins
    if roes:
        out["metrics"]["roe"] = roes
    return out


def extract_fundamentals(facts_doc: Mapping[str, Any]) -> dict[str, Any]:
    """Latest ANNUAL (form 10-K, fp=FY) values for the §5 metrics, plus
    derived margins — the periods=1 view of the §3 history extraction."""
    hist = extract_fundamentals_history(facts_doc, periods=1)
    out: dict[str, Any] = {"entity": hist["entity"], "metrics": {}}
    for metric, rows in hist["metrics"].items():
        out["metrics"][metric] = rows[0]
    return out


def make_companyfacts_fetcher(
    gate: Any, *, authorization: Any, cik: int,
    transport: Callable[..., str] | None = None,
) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
    """One authorized GET returning the parsed structured-facts doc —
    same gate/binding discipline as the other real fetchers."""
    from apps.info_gateway.real_http import _bind, _fetch_guarded, _USER_AGENT
    canonical_host, canonical_path = _bind("edgar_xbrl", authorization)
    padded = str(cik).zfill(10)

    def fetch(params: Mapping[str, Any]) -> list[dict[str, Any]]:
        url = f"https://{canonical_host}/api/xbrl/companyfacts/CIK{padded}.json"
        text = _fetch_guarded(gate, authorization, url,
                              transport or _default_wire)
        return [json.loads(text)]   # list-of-one: the executor iterates

    fetch._is_r10_real_fetcher = True
    return fetch


def _default_wire(url: str, headers: Mapping[str, str]) -> str:
    import urllib.request
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return response.read().decode("utf-8")
