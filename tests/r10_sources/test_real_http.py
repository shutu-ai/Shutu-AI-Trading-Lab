"""Real HTTP executors behind the host/path gate (directive §2: every
real network request passes host, path, frequency and budget gates —
frequency+budget live in the executor/ledger, host+path here).

Fetchers BIND a structured SourceAuthorization at build time and refuse a
record whose interface doesn't match the source's canonical host/path
(Review Focus 4: a Fed fetcher driven by a GDELT-bound record is a
fail-closed refusal, not "non-empty so authorized"). Offline tests inject
fixture-text transports — the default urllib transport is runtime-only.
"""

from __future__ import annotations

import pytest

from apps.info_gateway.adapters_r10 import gdelt_doc_to_market_event
from apps.info_gateway.real_http import (
    HttpGate,
    make_edgar_submissions_fetcher,
    make_fed_press_fetcher,
    make_gdelt_doc_fetcher,
    parse_edgar_submissions,
    parse_fed_rss,
    parse_gdelt_doc,
)
from apps.info_gateway.source_authorization import parse_source_authorization

REPO = None  # fixtures read from the info_gateway fixtures dir


def _auth(source_id, host, prefix):
    return parse_source_authorization({
        "source_id": source_id, "interface_host": host,
        "interface_path_prefix": prefix,
        "category": "public_release",
        "purpose": "personal local read-only research",
        "valid_from": "2026-12-07T00:00:00Z",
        "valid_until": "2027-03-07T00:00:00Z",
        "daily_cap": 400})


def _gate():
    return HttpGate({
        "www.federalreserve.gov": ("/feeds/",),
        "api.gdeltproject.org": ("/api/v2/",),
        "data.sec.gov": ("/submissions/",),
    })


# ---- HttpGate ----

def test_gate_refusals() -> None:
    gate = _gate()
    with pytest.raises(Exception, match="URL_NOT_HTTPS"):
        gate.check("http://www.federalreserve.gov/feeds/press_all.xml")
    with pytest.raises(Exception, match="HOST_NOT_AUTHORIZED"):
        gate.check("https://example.com/feeds/press_all.xml")
    with pytest.raises(Exception, match="PATH_NOT_AUTHORIZED"):
        gate.check("https://www.federalreserve.gov/other/page.xml")
    gate.check("https://www.federalreserve.gov/feeds/press_all.xml")  # ok


# ---- Fed press ----

def test_fed_url_and_parse() -> None:
    import pathlib
    fixture = (pathlib.Path(__file__).resolve().parents[2]
               / "apps" / "info_gateway" / "fixtures"
               / "fed_press_sample.xml").read_text(encoding="utf-8")
    items = parse_fed_rss(fixture)
    assert len(items) >= 1
    assert {"title", "link", "pubDate"} <= set(items[0])
    seen_urls: list[str] = []
    fetch = make_fed_press_fetcher(
        _gate(), authorization=_auth("fed_press", "www.federalreserve.gov",
                                     "/feeds/"),
        transport=lambda url, headers: seen_urls.append(url) or fixture)
    result = fetch({})
    assert seen_urls == ["https://www.federalreserve.gov/feeds/press_all.xml"]
    assert len(result) >= 1


# ---- GDELT doc ----

GDELT_JSON = """{"articles": [
  {"url": "https://example.com/trade-talks",
   "url_mobile": "https://m.example.com/trade-talks",
   "title": "Trade talks resume",
   "seendate": "20261208T143000Z",
   "socialimage": "https://example.com/img.jpg",
   "domain": "example.com",
   "language": "eng",
   "sourcecountry": "US"}
]}"""


def test_gdelt_url_and_parse() -> None:
    items = parse_gdelt_doc(GDELT_JSON)
    assert len(items) == 1
    assert items[0]["TITLE"] == "Trade talks resume"
    assert items[0]["DATEADDED"] == "20261208T143000Z"
    assert items[0]["SOURCEURL"] == "https://example.com/trade-talks"
    assert items[0]["SOURCEDOMAIN"] == "example.com"
    # converter-compatible downstream: the REAL identity, license honest
    event = gdelt_doc_to_market_event(items[0], source_id="gdelt_doc")
    assert event.source_id == "gdelt_doc"
    assert event.llm_transmission_allowed is False
    seen_urls: list[str] = []
    fetch = make_gdelt_doc_fetcher(
        _gate(), authorization=_auth("gdelt_doc", "api.gdeltproject.org",
                                     "/api/v2/"),
        transport=lambda url, headers: seen_urls.append(url) or GDELT_JSON)
    result = fetch({})
    assert len(seen_urls) == 1
    assert seen_urls[0].startswith(
        "https://api.gdeltproject.org/api/v2/doc/doc?")
    assert "format=json" in seen_urls[0]
    assert len(result) == 1


# ---- EDGAR submissions ----

EDGAR_JSON = """{
  "cik": "1234567",
  "name": "ACME Corp",
  "filings": {"recent": {
    "accessionNumber": ["0001234567-26-000001"],
    "filingDate": ["2026-12-08"],
    "acceptanceDateTime": ["2026-12-08T14:30:00.000Z"],
    "form": ["8-K"],
    "primaryDocument": ["acme-8k.htm"]
  }}
}"""


def test_edgar_url_and_parse() -> None:
    filings = parse_edgar_submissions(EDGAR_JSON)
    assert len(filings) == 1
    assert filings[0]["acceptanceDateTime"] == "2026-12-08T14:30:00.000Z"
    assert filings[0]["form"] == "8-K"
    assert filings[0]["companyNameLong"] == "ACME Corp"
    seen_urls: list[str] = []
    seen_headers: list[dict] = []
    fetch = make_edgar_submissions_fetcher(
        _gate(), authorization=_auth("edgar", "data.sec.gov",
                                     "/submissions/"),
        cik="1234567",
        transport=lambda url, headers:
        seen_urls.append(url) or seen_headers.append(dict(headers))
        or EDGAR_JSON)
    result = fetch({})
    assert seen_urls == ["https://data.sec.gov/submissions/CIK0001234567.json"]
    assert "User-Agent" in seen_headers[0]
    assert len(result) == 1


# ---- gates fire BEFORE any transport call ----

def test_fetcher_gates_before_transport() -> None:
    calls = {"n": 0}

    def transport(url, headers):
        calls["n"] += 1
        return ""

    # a gate that does NOT allow the Fed host → refusal before the wire
    narrow_gate = HttpGate({"api.gdeltproject.org": ("/api/v2/",)})
    fetch = make_fed_press_fetcher(
        narrow_gate,
        authorization=_auth("fed_press", "www.federalreserve.gov",
                            "/feeds/"),
        transport=transport)
    with pytest.raises(Exception, match="HOST_NOT_AUTHORIZED"):
        fetch({})
    assert calls["n"] == 0   # zero transport calls on refusal


# ---- Review Focus 4: interface mismatch refuses at BUILD ----

def test_fetcher_refuses_interface_mismatch() -> None:
    """A Fed-canonical fetcher built with a GDELT-bound record refuses at
    build time — the record's interface binding is the authority."""
    with pytest.raises(Exception, match="SOURCE_AUTH_INTERFACE_MISMATCH"):
        make_fed_press_fetcher(
            _gate(),
            authorization=_auth("fed_press", "api.gdeltproject.org",
                                "/api/v2/"),
            transport=lambda url, headers: "")


def test_fetcher_refuses_prefix_shorter_than_canonical() -> None:
    """A record whose path prefix doesn't cover the canonical endpoint
    can never authorize it — refused at build."""
    with pytest.raises(Exception, match="SOURCE_AUTH_INTERFACE_MISMATCH"):
        make_fed_press_fetcher(
            _gate(),
            authorization=_auth("fed_press", "www.federalreserve.gov",
                                "/other/"),
            transport=lambda url, headers: "")
