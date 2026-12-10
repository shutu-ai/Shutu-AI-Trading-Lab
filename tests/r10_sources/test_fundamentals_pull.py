"""Ten-company fundamentals pull (2026-12-09 ruling §3): per-company
multi-period extraction + fiscal YoY composition; the wire loop reuses
the tested companyfacts fetcher behind the deployment gate."""

from __future__ import annotations

import json

from apps.info_gateway.fundamentals_pull import build_company_payload, run_pull


def _doc() -> dict:
    # two fiscal years with JANUARY ends (off-calendar FY — the end
    # dates are the period labels, never silently mapped to CY)
    rows = [("2025-01-26", 2025, 60922, 29760, 42978),
            ("2026-01-26", 2026, 130497, 72880, 62878)]

    def units(col: int) -> dict:
        return {"USD": [{"val": r[col], "end": r[0], "fy": r[1],
                         "fp": "FY", "form": "10-K", "filed": "2026-02-25"}
                        for r in rows]}

    return {"entityName": "NVIDIA CORP", "facts": {"us-GAAP": {
        "Revenues": {"units": units(2)},
        "NetIncomeLoss": {"units": units(3)},
        "StockholdersEquity": {"units": units(4)},
    }}}


def test_payload_composes_history_and_fiscal_yoy() -> None:
    payload = build_company_payload(
        "NVDA", 1045810, _doc(), fetched_utc="2026-12-09T13:40:00+00:00")
    assert payload["ticker"] == "NVDA" and payload["cik"] == 1045810
    assert payload["entity"] == "NVIDIA CORP"
    rev = payload["history"]["metrics"]["revenue"]
    assert [r["end"] for r in rev] == ["2026-01-26", "2025-01-26"]
    # YoY off fiscal ends (同比), labeled with BOTH ends — never mapped
    # to calendar years
    yoy = payload["yoy"]["revenue"]
    assert yoy["prev_end"] == "2025-01-26"
    assert yoy["cur_end"] == "2026-01-26"
    assert yoy["change"] == round(130497 / 60922 - 1, 4)
    # derived margins exist per aligned period
    assert len(payload["history"]["metrics"]["net_margin"]) == 2


def test_payload_yoy_honestly_absent_for_single_period() -> None:
    doc = _doc()
    del doc["facts"]["us-GAAP"]["Revenues"]["units"]["USD"][1]
    payload = build_company_payload(
        "NVDA", 1045810, doc, fetched_utc="2026-12-09T13:40:00+00:00")
    assert "revenue" not in payload["yoy"]   # no fabricated growth number


def test_run_pull_wires_gated_fetches_and_writes_index(tmp_path) -> None:
    docs = {"0001045810": _doc(),
            "0000789019": {"entityName": "MICROSOFT CORP",
                           "facts": {"us-GAAP": {}}}}

    def transport(url, headers):
        cik = url.rsplit("CIK", 1)[1].split(".")[0]
        return json.dumps(docs[cik])

    pool = {"NVDA": 1045810, "MSFT": 789019}
    from apps.info_gateway.real_http import HttpGate
    from apps.info_gateway.source_authorization import (
        parse_source_authorization)
    auth = parse_source_authorization({
        "source_id": "edgar_xbrl", "interface_host": "data.sec.gov",
        "interface_path_prefix": "/api/xbrl/",
        "category": "public_structured_facts",
        "purpose": "research observation pool fundamentals",
        "valid_from": "2026-12-09T00:00:00Z",
        "valid_until": "2027-03-09T00:00:00Z", "daily_cap": 100})
    result = run_pull(
        pool=pool, authorization=auth,
        gate=HttpGate({"data.sec.gov": ("/api/xbrl/",)}),
        transport=transport, out_dir=tmp_path,
        clock=lambda: __import__("datetime").datetime(
            2026, 12, 9, 13, 40, tzinfo=__import__("datetime").timezone.utc))
    assert result["wires"] == 2
    assert result["companies"] == ["MSFT", "NVDA"]
    nvda = json.loads((tmp_path / "NVDA.json").read_text(encoding="utf-8"))
    assert nvda["yoy"]["revenue"]["change"] == round(130497 / 60922 - 1, 4)
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index["wires"] == 2
    assert "quarterly" in index["quarters_note"]   # honest scope note
