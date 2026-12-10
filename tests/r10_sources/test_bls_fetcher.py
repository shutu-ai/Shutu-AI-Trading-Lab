"""BLS public-data wire (2026-12-09 ruling §4): CPI / employment /
unemployment / earnings series via api.bls.gov v1 (public domain
government statistics), behind the deployment HttpGate + structured
authorization (20/day cap per directive §4).

Live probe status: 200 on 2026-12-07; Akamai 403 from this egress on
2026-12-09 (both GET and POST endpoints) — the wiring lands, the
runtime reports the source honestly until egress clears."""

from __future__ import annotations

import json

import pytest

from apps.info_gateway.bls_fetcher import make_bls_fetcher, parse_bls_series
from apps.info_gateway.real_http import HttpGate
from apps.info_gateway.source_authorization import parse_source_authorization


def _auth(prefix="/public/api/v1/", host="api.bls.gov"):
    return parse_source_authorization({
        "source_id": "bls_bd", "interface_host": host,
        "interface_path_prefix": prefix,
        "category": "public_structured_facts",
        "purpose": "personal local read-only research — BLS public "
                   "macro series (CPI, employment, unemployment, "
                   "earnings), public domain",
        "valid_from": "2026-12-09T00:00:00Z",
        "valid_until": "2027-03-09T00:00:00Z", "daily_cap": 20})


def _doc() -> str:
    cpi = [
        {"year": "2026", "period": "M11", "periodName": "November",
         "value": "322.548", "footnotes": [{}]},
        {"year": "2026", "period": "M10", "periodName": "October",
         "value": "322.031", "footnotes": [{}]},
    ]
    payrolls = [
        {"year": "2026", "period": "M11", "periodName": "November",
         "value": "156200", "footnotes": []},
    ]
    series = [
        {"seriesID": "CUUR0000SA0", "data": cpi},
        {"seriesID": "CES0000000001", "data": payrolls},
    ]
    return json.dumps({"status": "REQUEST_SUCCEEDED",
                       "Results": {"series": series}})


def test_parse_bls_series_rows() -> None:
    rows = parse_bls_series(_doc())
    assert [r["series_id"] for r in rows] == ["CUUR0000SA0",
                                              "CES0000000001"]
    assert rows[0]["rows"][0] == {"year": "2026", "period": "M11",
                                  "value": "322.548"}
    assert len(rows[0]["rows"]) == 2


def test_parse_refuses_failed_status() -> None:
    with pytest.raises(ValueError, match="REQUEST_NOT_SUCCEEDED"):
        parse_bls_series(json.dumps({"status": "REQUEST_FAILED"}))


def test_fetcher_posts_real_url_and_parses() -> None:
    seen: list[tuple[str, str]] = []

    def transport(url, headers):
        seen.append((url, headers.get("Content-Type", "")))
        return _doc()

    fetch = make_bls_fetcher(
        HttpGate({"api.bls.gov": ("/public/api/v1/",)}),
        authorization=_auth(),
        series_ids=("CUUR0000SA0", "CES0000000001"), transport=transport)
    items = fetch({})
    assert items and items[0]["series_id"] == "CUUR0000SA0"
    url, _headers = seen[0]
    assert url == "https://api.bls.gov/public/api/v1/timeseries/data/"


def test_fetcher_refuses_interface_mismatch() -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INTERFACE_MISMATCH"):
        make_bls_fetcher(
            HttpGate({"api.bls.gov": ("/other/",)}),
            authorization=parse_source_authorization({
                "source_id": "bls_bd", "interface_host": "api.bls.gov",
                "interface_path_prefix": "/other/",
                "category": "public_structured_facts", "purpose": "x",
                "valid_from": "2026-12-09T00:00:00Z",
                "valid_until": "2027-03-09T00:00:00Z", "daily_cap": 20}),
            series_ids=("CUUR0000SA0",))
