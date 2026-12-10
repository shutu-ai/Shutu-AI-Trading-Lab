"""BEA NIPA macro wire tests (2026-12-09 batch §6) — offline: the wire
contract (canonical URL, key handling, response parsing, vintage
honesty markers) is verified without any network."""

from __future__ import annotations

import json

import pytest

from apps.info_gateway.bea_fetcher import (
    BeaRefused,
    make_bea_fetcher,
    parse_bea_data,
)
from apps.info_gateway.real_http import HttpGate
from apps.info_gateway.source_authorization import parse_source_authorization


def _auth(prefix="/api/data", host="apps.bea.gov"):
    return parse_source_authorization({
        "source_id": "bea_api", "interface_host": host,
        "interface_path_prefix": prefix,
        "category": "public_structured_facts",
        "purpose": "personal local read-only research — BEA NIPA macro "
                   "series (GDP, PCE, price indexes, personal income, "
                   "saving rate); public domain government statistics",
        "valid_from": "2026-12-09T00:00:00Z",
        "valid_until": "2027-03-09T00:00:00Z", "daily_cap": 100})


def _doc() -> str:
    """The envelope VERIFIED LIVE 2026-12-09 (apps.bea.gov/api/data):
    {"BEAAPI": {"Request": ..., "Results": {"Data": [...]}}} — the
    Request node (which echoes the UserID) is never surfaced by the
    parser."""
    return json.dumps({"BEAAPI": {
        "Request": {"RequestParam": [
            {"ParameterName": "USERID", "ParameterValue": "ECHOED-KEY"}]},
        "Results": {"Statistic": "NIPA Table", "Data": [
            {"TableName": "T10101", "SeriesCode": "A191RL",
             "LineNumber": "1", "LineDescription": "Gross domestic product",
             "TimePeriod": "2025Q3", "DataValue": "2.5",
             "CL_UNIT": "Percent change, annual rate"},
            {"TableName": "T10101", "SeriesCode": "A191RL",
             "LineNumber": "1", "LineDescription": "Gross domestic product",
             "TimePeriod": "2025Q4", "DataValue": "2.2",
             "CL_UNIT": "Percent change, annual rate"},
        ]},
    }})


def test_parse_bea_data_rows() -> None:
    rows = parse_bea_data(_doc())
    assert len(rows) == 2
    assert rows[0]["TimePeriod"] == "2025Q3"
    assert rows[1]["DataValue"] == "2.2"


def test_parse_accepts_beaaapi_result_envelope() -> None:
    doc = json.dumps({"BEAAPI_Result": [{"Data": [{"TimePeriod": "2025Q3"}]}]})
    assert parse_bea_data(doc)[0]["TimePeriod"] == "2025Q3"


def test_parse_refuses_error_result() -> None:
    doc = json.dumps({"BEAAPI": {"Results": {"Error": {
        "APIErrorCode": "32", "Description": "Table name not valid"}}}})
    with pytest.raises(BeaRefused, match="BEA_ERROR"):
        parse_bea_data(doc)


def test_parse_refuses_empty_result() -> None:
    with pytest.raises(BeaRefused, match="BEA_DATA_MISSING"):
        parse_bea_data(json.dumps({"BEAAPI": {"Results": {}}}))


def test_fetcher_requires_key_at_construction(monkeypatch) -> None:
    monkeypatch.delenv("BEA_API_KEY", raising=False)
    with pytest.raises(BeaRefused, match="KEY_MISSING"):
        make_bea_fetcher(
            HttpGate({"apps.bea.gov": ("/api/data",)}),
            authorization=_auth(), dataset="NIPA",
            table_name="T10101", frequency="Q")


def test_fetcher_gets_canonical_url_and_stamps_vintage(
        monkeypatch) -> None:
    monkeypatch.setenv("BEA_API_KEY", "test-bea-key")
    seen: list[str] = []

    def transport(url, headers):
        seen.append(url)
        return _doc()

    fetch = make_bea_fetcher(
        HttpGate({"apps.bea.gov": ("/api/data",)}),
        authorization=_auth(), dataset="NIPA",
        table_name="T10101", frequency="Q",
        transport=transport, now=lambda: __import__("datetime").datetime(
            2026, 12, 9, 16, 0, tzinfo=__import__("datetime").timezone.utc))
    docs = fetch({})
    url = seen[0]
    # the canonical host/path with the signed record's interface binding;
    # the key VALUE must never appear in the module, but the request
    # itself carries it (UserID param)
    assert url.startswith("https://apps.bea.gov/api/data?")
    assert "UserID=test-bea-key" in url
    assert "DataSetName=NIPA" in url
    assert "TableName=T10101" in url
    doc = docs[0]
    assert doc["table_name"] == "T10101"
    assert doc["vintage"] == "CURRENT_VINTAGE"
    assert "PIT" in doc["pit_restriction"]
    assert doc["fetched_at_utc"] == "2026-12-09T16:00:00+00:00"
    assert doc["source_url"].startswith("https://apps.bea.gov/api/data")


def test_fetcher_refuses_interface_mismatch(monkeypatch) -> None:
    monkeypatch.setenv("BEA_API_KEY", "test-bea-key")
    with pytest.raises(Exception, match="SOURCE_AUTH_INTERFACE_MISMATCH"):
        make_bea_fetcher(
            HttpGate({"apps.bea.gov": ("/other/",)}),
            authorization=parse_source_authorization({
                "source_id": "bea_api", "interface_host": "apps.bea.gov",
                "interface_path_prefix": "/other/",
                "category": "public_structured_facts", "purpose": "x",
                "valid_from": "2026-12-09T00:00:00Z",
                "valid_until": "2027-03-09T00:00:00Z", "daily_cap": 100}),
            dataset="NIPA", table_name="T10101", frequency="Q")


def test_composite_fetcher_one_wire_per_distinct_table(
        monkeypatch) -> None:
    from apps.info_gateway.bea_fetcher import (
        BEA_NIPA_SERIES, make_bea_composite_fetcher)
    monkeypatch.setenv("BEA_API_KEY", "test-bea-key")
    seen_tables: list[str] = []

    def transport(url, headers):
        from urllib.parse import parse_qs, urlparse
        query = parse_qs(urlparse(url).query)
        seen_tables.append(query["TableName"][0])
        return _doc()

    fetch = make_bea_composite_fetcher(
        HttpGate({"apps.bea.gov": ("/api/data",)}),
        authorization=_auth(), transport=transport,
        now=lambda: __import__("datetime").datetime(
            2026, 12, 9, 16, 0, tzinfo=__import__("datetime").timezone.utc))
    docs = fetch({})
    # 6 pins → 5 distinct tables (real_pce shares T10106 with real_gdp)
    assert len(seen_tables) == 5
    assert len(set(seen_tables)) == 5
    assert len(docs) == 6
    assert all(doc["vintage"] == "CURRENT_VINTAGE" for doc in docs)
    assert any(d["series_label"] == "pce_price_index_core_and_headline"
               for d in docs)
    labels = BEA_NIPA_SERIES
    assert {p["table"] for p in labels} >= {"T10105", "T10106", "T10102",
                                            "T20304", "T20100"}
