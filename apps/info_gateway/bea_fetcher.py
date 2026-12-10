"""BEA NIPA macro wire (2026-12-09 batch §6): nominal/real GDP, PCE,
PCE price indexes, personal income and the saving rate from
apps.bea.gov/api/data — behind the deployment HttpGate + a structured
source authorization record (bea_api.json), keyed via the environment
(``BEA_API_KEY``, value-blind: the name may appear, the value never).

VINTAGE HONESTY (batch directive §6.9/§6.10): the BEA API returns the
CURRENT published revision for every historical period — there is no
per-request vintage selection. Every parsed doc therefore carries
``vintage="CURRENT_VINTAGE"`` and a ``pit_restriction`` marker: the
values are admissible AS OF THE FETCH INSTANT but are NOT point-in-time
facts and are barred from strict PIT historical backtests. Metric
definitions/units/frequency/seasonal-adjustment are pinned from the
official NIPA table metadata at wiring time and recorded with provenance
in the wiring evidence — never from memory.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Callable, Mapping

__all__ = ["parse_bea_data", "make_bea_fetcher", "make_bea_composite_fetcher",
           "BEA_NIPA_SERIES", "PIT_RESTRICTION", "BeaRefused"]

_BEA_HOST = "apps.bea.gov"
_BEA_PATH = "/api/data"

#: the use restriction stamped on every CURRENT-VINTAGE doc (directive
#: §6.10 — 无真实历史 vintage 的数据限制用于严格 PIT 历史回测)
PIT_RESTRICTION = (
    "CURRENT_VINTAGE_ONLY: values are the latest published revision at "
    "the fetch instant, not point-in-time facts — barred from strict PIT "
    "historical backtests")


class BeaRefused(ValueError):
    """A BEA response/key contract violation — refuse, never guess."""


def parse_bea_data(json_text: str) -> list[dict[str, Any]]:
    """One BEA API response doc → the Data row list (structured values
    and labels only — US government public data). The deployed endpoint
    returns the ``{"BEAAPI": {"Request", "Results"}}`` envelope (verified
    live 2026-12-09); the ``BEAAPI_Result`` shape is accepted for
    robustness. The Request node (which echoes the UserID) is never
    surfaced — callers only ever see Results rows."""
    doc = json.loads(json_text)
    envelope: Any = doc.get("BEAAPI")
    if isinstance(envelope, Mapping):
        result = envelope.get("Results")
        if isinstance(result, Mapping):
            error = result.get("Error")
            if error is not None:
                raise BeaRefused(
                    f"BEA_ERROR: {error}")
            rows = result.get("Data")
            if isinstance(rows, list) and rows:
                return rows
        raise BeaRefused("BEA_DATA_MISSING: no Data rows in BEAAPI.Results")
    result = doc.get("BEAAPI_Result")
    if not isinstance(result, (list, tuple)) or not result:
        raise BeaRefused(
            "BEA_RESULT_MISSING: no BEAAPI_Result list in the response")
    rows: list[dict[str, Any]] = []
    for entry in result:
        if not isinstance(entry, Mapping):
            continue
        error = entry.get("Error")
        if error is not None:
            raise BeaRefused(
                f"BEA_ERROR: {error.get('APIErrorCode', '?')} "
                f"{error.get('Description', error)}")
        data = entry.get("Data")
        if isinstance(data, list):
            rows.extend(data)
    if not rows:
        raise BeaRefused("BEA_DATA_MISSING: no Data rows in the result")
    return rows


#: the directive's priority series pinned from the OFFICIAL table data
#: (line labels/units verified live 2026-12-09 ~16:05Z; see the BEA
#: wiring evidence — never from memory)
BEA_NIPA_SERIES: tuple[dict[str, Any], ...] = (
    {"label": "nominal_gdp", "table": "T10105", "frequency": "Q"},
    {"label": "real_gdp", "table": "T10106", "frequency": "Q"},
    {"label": "real_gdp_growth", "table": "T10102", "frequency": "Q"},
    {"label": "pce_price_index_core_and_headline", "table": "T20304",
     "frequency": "Q"},      # lines 1 (headline) + 25 (core)
    {"label": "personal_income_and_saving_rate", "table": "T20100",
     "frequency": "Q"},      # lines 1 (income) + 35 (saving rate)
    {"label": "real_pce", "table": "T10106", "frequency": "Q"},   # line 2
)


def make_bea_composite_fetcher(
    gate: Any, *, authorization: Any,
    series_pins: tuple[dict[str, Any], ...] = BEA_NIPA_SERIES,
    key_env: str = "BEA_API_KEY",
    transport: Callable[..., str] | None = None,
    now: Callable[[], dt.datetime] | None = None,
) -> Callable[[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """One poll = one wire per DISTINCT pinned table (5 tables → 8
    directive series). The source's budget ledger counts one intent per
    fetch_page; the poll's actual wire count (≤ len(distinct tables))
    is disclosed here and in the authorization record — the 24 h
    release-cycle cadence, not the cap, bounds the real spend."""
    single: dict[str, Callable[[Mapping[str, Any]], list[Mapping[str, Any]]]] = {}
    for pin in series_pins:
        table = str(pin["table"])
        if table in single:
            continue
        single[table] = make_bea_fetcher(
            gate, authorization=authorization, dataset="NIPA",
            table_name=table, frequency=str(pin["frequency"]),
            key_env=key_env, transport=transport, now=now)

    def fetch(params_map: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        table_docs: dict[str, list[Mapping[str, Any]]] = {}
        for table, fetch_one in single.items():
            table_docs[table] = fetch_one(params_map)
        docs: list[Mapping[str, Any]] = []
        for pin in series_pins:
            table = str(pin["table"])
            for doc in table_docs[table]:
                enriched = dict(doc)
                enriched.setdefault("series_label", str(pin["label"]))
                docs.append(_XbrlLikeDoc(enriched))
        return docs

    fetch._is_r10_real_fetcher = True
    return fetch


class _XbrlLikeDoc(dict):
    """Attribute view so the executor's provenance gate can bind the
    doc to its source (same pattern as edgar_xbrl)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def make_bea_fetcher(
    gate: Any, *, authorization: Any,
    dataset: str, table_name: str, frequency: str,
    year: str = "ALL",
    key_env: str = "BEA_API_KEY",
    transport: Callable[..., str] | None = None,
    now: Callable[[], dt.datetime] | None = None,
) -> Callable[[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """One authorized GET (GetData) for one full NIPA table (rows carry
    their own LineNumber/LineDescription — no line filter on the wire);
    the API key is read from the environment at CONSTRUCTION (a missing
    key refuses the wiring itself — the executor stays NO_FETCHER_WIRED
    and no wire intent ever burns budget on a key that is not there)."""
    key = os.environ.get(key_env)
    if not key:
        raise BeaRefused(
            f"KEY_MISSING: {key_env!r} not set in the environment "
            "(value-blind: the variable name may appear, the value never)")
    from apps.info_gateway.real_http import _bind, _fetch_guarded
    canonical_host, _path = _bind("bea_api", authorization)
    params: dict[str, str] = {
        "UserID": key,
        "method": "GetData",
        "DataSetName": dataset,
        "TableName": table_name,
        "Frequency": frequency,
        "Year": year,
        "ResultFormat": "JSON",
    }
    from urllib.parse import urlencode
    url = f"https://{canonical_host}{_BEA_PATH}?{urlencode(params)}"

    def fetch(params_map: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        def guarded_wire(wire_url: str, headers: Mapping[str, str]) -> str:
            gate.check(wire_url)
            import urllib.request
            request = urllib.request.Request(   # noqa: S310
                wire_url, headers=dict(headers), method="GET")
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")

        text = _fetch_guarded(gate, authorization, url,
                              transport or guarded_wire)
        rows = parse_bea_data(text)
        fetched_at = (now or (lambda: dt.datetime.now(dt.timezone.utc)))()
        doc: dict[str, Any] = {
            "dataset": dataset,
            "table_name": table_name,
            "frequency": frequency,
            "rows": rows,
            "fetched_at_utc": fetched_at.isoformat(),
            "vintage": "CURRENT_VINTAGE",
            "pit_restriction": PIT_RESTRICTION,
            "source_url": f"https://{canonical_host}{_BEA_PATH}",
            "retrieved_utc": fetched_at.isoformat(),
        }
        return [doc]

    fetch._is_r10_real_fetcher = True
    return fetch
