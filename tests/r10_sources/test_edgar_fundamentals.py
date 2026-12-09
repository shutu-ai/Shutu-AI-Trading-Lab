"""EDGAR enterprise fundamentals (2026-12-09 directive §5): ticker→CIK
resolution via the EDGAR FTS API (verbatim ticker match only), structured
us-GAAP extraction (latest 10-K annual values + derived margins), and the
gate/binding discipline for the companyfacts wire."""

from __future__ import annotations

import json

import pytest

from apps.info_gateway.edgar_fundamentals import (
    extract_fundamentals,
    extract_fundamentals_history,
    make_companyfacts_fetcher,
    resolve_cik,
)
from apps.info_gateway.real_http import HttpGate
from apps.info_gateway.source_authorization import parse_source_authorization


def _auth(prefix="/api/xbrl/", host="data.sec.gov"):
    return parse_source_authorization({
        "source_id": "edgar_xbrl", "interface_host": host,
        "interface_path_prefix": prefix,
        "category": "public_structured_facts",
        "purpose": "research observation pool fundamentals",
        "valid_from": "2026-12-09T00:00:00Z",
        "valid_until": "2027-03-09T00:00:00Z",
        "daily_cap": 100})


def _fts_doc(display: str, cik: str = "0001045810") -> str:
    return json.dumps({"hits": {"hits": [
        {"_source": {"display_names": [display], "ciks": [cik]}}]}})


def test_resolve_cik_requires_verbatim_ticker_match() -> None:
    seen: list[str] = []

    def transport(url, headers):
        seen.append(url)
        return _fts_doc("NVIDIA CORP  (NVDA)  (CIK 0001045810)")

    assert resolve_cik("NVDA", transport=transport) == 1045810
    assert seen and seen[0].startswith("https://efts.sec.gov/LATEST")


def test_resolve_cik_refuses_fuzzy_match() -> None:
    def transport(url, headers):
        return _fts_doc("NVIDIA CORPORATION HOLDINGS LP")   # no (NVDA)

    with pytest.raises(Exception, match="CIK_UNRESOLVED"):
        resolve_cik("NVDA", transport=transport)


# ---- structured us-GAAP extraction ----

def _facts_doc() -> dict:
    def unit(val: int, end: str, fy: int) -> dict:
        return {"USD": [{"val": val, "end": end, "fy": fy, "fp": "FY",
                         "form": "10-K", "frame": f"CY{end[:4]}"}]}

    return {
        "entityName": "NVIDIA CORP",
        "facts": {"us-GAAP": {
            "RevenueFromContractWithCustomerExcludingAssessedTax":
                {"units": unit(130497, "2026-01-26", 2026)},
            "Revenues": {"units": unit(60922, "2025-01-26", 2025)},
            "NetIncomeLoss": {"units": unit(72880, "2026-01-26", 2026)},
            "GrossProfit": {"units": unit(97586, "2026-01-26", 2026)},
            "NetCashProvidedByUsedInOperatingActivities":
                {"units": unit(64089, "2026-01-26", 2026)},
            "PaymentsToAcquirePropertyPlantAndEquipment":
                {"units": unit(3236, "2026-01-26", 2026)},
            "StockholdersEquity": {"units": unit(62878, "2026-01-26", 2026)},
        }},
    }


def test_extract_fundamentals_latest_annual_with_derived() -> None:
    out = extract_fundamentals(_facts_doc())
    assert out["entity"] == "NVIDIA CORP"
    metrics = out["metrics"]
    # the LATEST 10-K value wins (FY2026, not the FY2025 Revenues row)
    assert metrics["revenue"]["value"] == 130497
    assert metrics["net_income"]["value"] == 72880
    assert metrics["net_margin"]["value"] == round(72880 / 130497, 6)
    assert metrics["operating_cash_flow"]["value"] == 64089
    assert metrics["capex"]["value"] == 3236
    assert metrics["roe"]["value"] == round(72880 / 62878, 6)


def test_extract_fundamentals_ignores_non_10k_and_unframed() -> None:
    doc = _facts_doc()
    units = doc["facts"]["us-GAAP"]["NetIncomeLoss"]["units"]["USD"]
    units.append({"val": 1, "end": "2026-02-01", "fy": 2026, "fp": "Q1",
                  "form": "10-Q"})   # no frame + wrong form → ignored
    out = extract_fundamentals(doc)
    assert out["metrics"]["net_income"]["value"] == 72880


# ---- companyfacts wire: gate + binding discipline ----

def test_companyfacts_fetcher_url_and_binding() -> None:
    gate = HttpGate({"data.sec.gov": ("/api/xbrl/",)})
    seen: list[str] = []

    def transport(url, headers):
        seen.append(url)
        return json.dumps(_facts_doc())

    fetch = make_companyfacts_fetcher(
        gate, authorization=_auth(), cik=1045810, transport=transport)
    doc = fetch({})[0]   # list-of-one: the executor iterates
    assert doc["entityName"] == "NVIDIA CORP"
    assert seen == ["https://data.sec.gov/api/xbrl/companyfacts/"
                    "CIK0001045810.json"]
    assert getattr(fetch, "_is_r10_real_fetcher", False) is True


def test_companyfacts_fetcher_refuses_wrong_interface() -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INTERFACE_MISMATCH"):
        make_companyfacts_fetcher(
            HttpGate({"data.sec.gov": ("/submissions/",)}),
            authorization=parse_source_authorization({
                "source_id": "edgar_xbrl", "interface_host": "data.sec.gov",
                "interface_path_prefix": "/submissions/",
                "category": "public_structured_facts",
                "purpose": "wrong binding",
                "valid_from": "2026-12-09T00:00:00Z",
                "valid_until": "2027-03-09T00:00:00Z",
                "daily_cap": 100}),
            cik=1045810)


# ---- 2026-12-09 ruling §3: multi-period history (同比 YoY input) ----

def test_extract_fundamentals_history_periods_desc_with_restatement_dedup() -> None:
    doc = _facts_doc()
    rev = doc["facts"]["us-GAAP"][
        "RevenueFromContractWithCustomerExcludingAssessedTax"]["units"]["USD"]
    rev[0]["filed"] = "2025-02-26"
    rev.append({"val": 45180, "end": "2024-01-28", "fy": 2024, "fp": "FY",
                "form": "10-K", "filed": "2024-02-21"})
    # a restated FY2026 row (same fiscal end, LATER filed date wins)
    rev.append({"val": 999999, "end": "2026-01-26", "fy": 2026, "fp": "FY",
                "form": "10-K", "filed": "2026-06-20"})
    hist = extract_fundamentals_history(doc, periods=3)
    rows = hist["metrics"]["revenue"]
    assert [r["end"] for r in rows] == [
        "2026-01-26", "2025-01-26", "2024-01-28"]      # fiscal ends, desc
    assert rows[0]["value"] == 999999                  # later-filed restatement
    assert rows[1]["value"] == 60922
    assert rows[2]["value"] == 45180
    # single-period metrics still carry their one row
    assert [r["end"] for r in hist["metrics"]["net_income"]] == ["2026-01-26"]
    # derived ratios exist per aligned period (not just the latest)
    assert hist["metrics"]["net_margin"][0]["end"] == "2026-01-26"
    # latest-only view unchanged by the history addition
    assert extract_fundamentals(doc)["metrics"]["revenue"]["value"] == 999999
