"""Real HTTP executors behind the host/path gate.

Directive §2: 每个真实网络请求均经过主机、路径、频率及预算门 — every real
network request passes host, path, frequency and budget gates. Frequency
(between-wire interval) and budget (persisted per-source day ledger) are
enforced by ``SourceExecutor`` + ``SourceFetchLedger``; THIS module owns
the host/path layer:

- :class:`HttpGate` — the deployment-wide allowlist (host → allowed path
  prefixes); ``check()`` refuses non-HTTPS URLs, unknown hosts and paths
  outside the prefixes, BEFORE any transport call.
- Each ``make_*_fetcher`` BINDS a structured :class:`SourceAuthorization`
  at build time: the record's ``interface_host`` must equal the source's
  canonical host and its ``interface_path_prefix`` must cover the
  canonical endpoint — otherwise ``SOURCE_AUTH_INTERFACE_MISMATCH`` at
  build (the record's interface binding is the authority, never "non-empty
  so authorized").
- Parse functions are network-free and converter-shaped:
  ``parse_fed_rss`` delegates to the round-2 ``FedPressFetcher`` (one
  formal implementation per responsibility), ``parse_gdelt_doc`` maps the
  GDELT DOC 2.0 JSON article shape onto the converter's record keys,
  ``parse_edgar_submissions`` zips the submissions JSON's parallel arrays
  into filing dicts (metadata + structured facts only — no filing bodies).

The default transport is a stdlib urllib GET exercised only at runtime
with live authorizations; tests inject fixture-text transports. No
credential value ever enters a header (the SEC fair-access User-Agent is
a generic project identifier).
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from apps.info_gateway.fed_executor import FedPressFetcher
from apps.info_gateway.source_authorization import SourceAuthorization

__all__ = [
    "HttpGate", "make_edgar_submissions_fetcher", "make_fed_press_fetcher",
    "make_gdelt_doc_fetcher", "parse_edgar_submissions", "parse_fed_rss",
    "parse_gdelt_doc",
]

# canonical wire endpoints per source — the authorization record's
# interface binding must match these exactly (host) or cover them (path)
_CANONICAL: dict[str, tuple[str, str]] = {
    "fed_press": ("www.federalreserve.gov", "/feeds/press_all.xml"),
    "gdelt_doc": ("api.gdeltproject.org", "/api/v2/doc/doc"),
    "edgar": ("data.sec.gov", "/submissions/"),
    # §5 (2026-12-09): structured XBRL facts — a distinct wire interface
    # with its own authorization record (data.sec.gov, /api/xbrl/)
    "edgar_xbrl": ("data.sec.gov", "/api/xbrl/companyfacts/"),
    # §4 (2026-12-09 ruling): BLS v1 public macro series — keyless JSON
    # POST, public domain, 20/day per directive §4
    "bls_bd": ("api.bls.gov", "/public/api/v1/timeseries/data/"),
    # 2026-12-09 batch §6: BEA NIPA macro series — keyed GET, public
    # domain, key from the environment (BEA_API_KEY, value-blind)
    "bea_api": ("apps.bea.gov", "/api/data"),
}

_USER_AGENT = "ShutuTradingLab/0.3 (local research; contact: operator)"


def _redact_query(text: str) -> str:
    """Strip everything from the first '?' — keyed vendor URLs (BEA
    puts its UserID in the query string by documented contract) must
    never surface key material through error strings, which callers
    persist to logs/heartbeats (A4, 2026-12-10)."""
    return text.split("?", 1)[0]


class HttpGate:
    """Deployment-wide host/path allowlist, checked before every wire."""

    def __init__(self, allowed: Mapping[str, tuple[str, ...]]) -> None:
        self._allowed = {str(host).lower(): tuple(prefixes)
                         for host, prefixes in allowed.items()}

    def check(self, url: str) -> None:
        if not url.startswith("https://"):
            raise ValueError(
                f"URL_NOT_HTTPS: {_redact_query(url)[:48]} — real fetches "
                "are HTTPS-only")
        rest = url[len("https://"):]
        host, _, path = rest.partition("/")
        path = "/" + path
        prefixes = self._allowed.get(host.lower())
        if prefixes is None:
            raise ValueError(
                f"HOST_NOT_AUTHORIZED: {host!r} is not in the deployment "
                "host allowlist")
        if not any(path.startswith(prefix) for prefix in prefixes):
            raise ValueError(
                f"PATH_NOT_AUTHORIZED: {_redact_query(path)!r} outside the "
                f"authorized prefixes {list(prefixes)} for {host!r}")


def _default_transport(url: str, headers: Mapping[str, str]) -> str:
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return response.read().decode("utf-8")


def _bind(source_id: str, authorization: SourceAuthorization) -> tuple[str, str]:
    """Build-time interface binding: the record's host must EQUAL the
    canonical host and its prefix must COVER the canonical endpoint."""
    canonical_host, canonical_path = _CANONICAL[source_id]
    if authorization.interface_host != canonical_host or \
            not canonical_path.startswith(authorization.interface_path_prefix):
        raise ValueError(
            "SOURCE_AUTH_INTERFACE_MISMATCH: "
            f"{source_id} fetcher requires interface "
            f"{canonical_host}{canonical_path} but the authorization "
            f"record binds {authorization.interface_host}"
            f"{authorization.interface_path_prefix} — refusing (the "
            "record's interface binding is the authority)")
    return canonical_host, canonical_path


def _fetch_guarded(gate: HttpGate, authorization: SourceAuthorization,
                   url: str, transport: Callable[..., str]) -> str:
    gate.check(url)
    host, _, path = url[len("https://"):].partition("/")
    path = "/" + path
    if host.lower() != authorization.interface_host or \
            not path.startswith(authorization.interface_path_prefix):
        raise ValueError(
            "SOURCE_AUTH_INTERFACE_MISMATCH: URL "
            f"{host}/{_redact_query(path)[:32]} outside the record's "
            f"bound interface "
            f"{authorization.interface_host}"
            f"{authorization.interface_path_prefix}")
    return transport(url, {"User-Agent": _USER_AGENT})


# ---- parse functions (network-free, converter-shaped) -------------------

def parse_fed_rss(xml_text: str) -> list[dict[str, str]]:
    """RSS 2.0 press feed → converter item dicts (round-2 parser reused)."""
    return FedPressFetcher().parse(xml_text)


def parse_gdelt_doc(json_text: str) -> list[dict[str, str]]:
    """GDELT DOC 2.0 JSON → converter record dicts. Metadata ONLY —
    the publisher's article body is never fetched (no-license rule)."""
    doc = json.loads(json_text)
    articles = doc.get("articles") if isinstance(doc, dict) else None
    if not isinstance(articles, list):
        raise ValueError(
            "UNPARSEABLE_GDELT: expected an object with an articles array")
    items: list[dict[str, str]] = []
    for article in articles:
        if not isinstance(article, dict):
            continue
        seendate = str(article.get("seendate", ""))
        url = str(article.get("url", ""))
        title = str(article.get("title", ""))
        domain = str(article.get("domain", ""))
        if not (seendate and url and title and domain):
            continue
        items.append({
            "DATEADDED": seendate,
            "SOURCEURL": url,
            "SOURCEDOMAIN": domain,
            "TITLE": title,
        })
    return items


def parse_edgar_submissions(json_text: str) -> list[dict[str, str]]:
    """EDGAR submissions JSON (parallel arrays) → filing dicts. Metadata
    and structured facts only; frames endpoints and filing bodies are
    excluded by authorization."""
    doc = json.loads(json_text)
    recent = (doc.get("filings") or {}).get("recent") \
        if isinstance(doc, dict) else None
    if not isinstance(recent, dict):
        raise ValueError(
            "UNPARSEABLE_EDGAR: expected submissions JSON with "
            "filings.recent arrays")
    name = str(doc.get("name", ""))
    cik = str(doc.get("cik", ""))
    fields = ("accessionNumber", "filingDate", "acceptanceDateTime",
              "form", "primaryDocument")
    columns = [recent.get(field) or [] for field in fields]
    filings: list[dict[str, str]] = []
    for row in zip(*columns):
        filing = {field: str(value)
                  for field, value in zip(fields, row)}
        filing["companyNameLong"] = name
        filing["cik"] = cik
        if filing.get("acceptanceDateTime"):
            filings.append(filing)
    return filings


# ---- fetchers (gate + bind + fetch + parse) ------------------------------

def make_fed_press_fetcher(gate: HttpGate, *, authorization: SourceAuthorization,
                           transport: Callable[..., str] | None = None
                           ) -> Callable[[Mapping[str, Any]], list[dict[str, str]]]:
    _bind("fed_press", authorization)
    wire = transport or _default_transport

    def fetch(params: Mapping[str, Any]) -> list[dict[str, str]]:
        url = "https://www.federalreserve.gov/feeds/press_all.xml"
        text = _fetch_guarded(gate, authorization, url, wire)
        return parse_fed_rss(text)

    fetch._is_r10_real_fetcher = True   # composition honesty marker
    return fetch


def make_gdelt_doc_fetcher(gate: HttpGate, *, authorization: SourceAuthorization,
                           transport: Callable[..., str] | None = None
                           ) -> Callable[[Mapping[str, Any]], list[dict[str, str]]]:
    _bind("gdelt_doc", authorization)
    wire = transport or _default_transport

    def fetch(params: Mapping[str, Any]) -> list[dict[str, str]]:
        query = str(params.get("query", "(market OR policy) sentiment"))
        max_records = min(int(params.get("maxrecords", 75)), 75)
        url = ("https://api.gdeltproject.org/api/v2/doc/doc"
               f"?query={urllib.parse.quote(query)}"
               f"&mode=artlist&maxrecords={max_records}&format=json")
        text = _fetch_guarded(gate, authorization, url, wire)
        return parse_gdelt_doc(text)

    fetch._is_r10_real_fetcher = True   # composition honesty marker
    return fetch


def make_edgar_submissions_fetcher(
    gate: HttpGate, *, authorization: SourceAuthorization, cik: str,
    transport: Callable[..., str] | None = None,
) -> Callable[[Mapping[str, Any]], list[dict[str, str]]]:
    _bind("edgar", authorization)
    wire = transport or _default_transport
    padded = str(cik).strip().zfill(10)

    def fetch(params: Mapping[str, Any]) -> list[dict[str, str]]:
        url = f"https://data.sec.gov/submissions/CIK{padded}.json"
        text = _fetch_guarded(gate, authorization, url, wire)
        return parse_edgar_submissions(text)

    fetch._is_r10_real_fetcher = True   # composition honesty marker
    return fetch
