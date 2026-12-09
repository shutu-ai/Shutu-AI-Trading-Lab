"""BLS public-data wire (2026-12-09 ruling §4): CPI (CUUR0000SA0),
total nonfarm payrolls (CES0000000001), unemployment (LNS14000000),
hourly earnings (CES0500000003) — public domain government statistics
via the keyless BLS v1 JSON API, behind the deployment HttpGate +
structured source authorization (20/day per directive §4).

Live probe: 200 on 2026-12-07; Akamai 403 from this egress on
2026-12-09 (GET and POST) — intermittent egress flap, recorded in the
phase-3 evidence; the runtime's module isolation + failure cadence
gating keep a blocked source cheap and honest.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

__all__ = ["parse_bls_series", "make_bls_fetcher"]

_BLS_POST_URL = "https://api.bls.gov/public/api/v1/timeseries/data/"


def parse_bls_series(json_text: str) -> list[dict[str, Any]]:
    """One parsed v1 doc → per-series row bundles (structured numbers
    and labels only — BLS public domain)."""
    doc = json.loads(json_text)
    status = str(doc.get("status", ""))
    if status != "REQUEST_SUCCEEDED":
        raise ValueError(
            f"REQUEST_NOT_SUCCEEDED: BLS v1 returned status={status!r}")
    out: list[dict[str, Any]] = []
    for series in (doc.get("Results") or {}).get("series") or []:
        rows = [
            {"year": str(e.get("year")), "period": str(e.get("period")),
             "value": str(e.get("value"))}
            for e in series.get("data") or []
        ]
        out.append({"series_id": str(series.get("seriesID", "")),
                    "rows": rows})
    return out


def make_bls_fetcher(
    gate: Any, *, authorization: Any,
    series_ids: tuple[str, ...],
    transport: Callable[..., str] | None = None,
) -> Callable[[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """One authorized POST (multi-series v1 doc), same gate/binding
    discipline as the other real fetchers."""
    from apps.info_gateway.real_http import _bind, _fetch_guarded, _USER_AGENT
    canonical_host, _path = _bind("bls_bd", authorization)
    url = f"https://{canonical_host}/public/api/v1/timeseries/data/"

    def fetch(params: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        body = json.dumps({
            "seriesid": list(series_ids),
            "startyear": str(int(params.get("startyear", 2022))),
            "endyear": str(int(params.get("endyear", 2026))),
        }).encode("utf-8")

        def guarded_wire(wire_url: str, headers: Mapping[str, str]) -> str:
            gate.check(wire_url)
            import urllib.request
            request = urllib.request.Request(   # noqa: S310
                wire_url, data=body,
                headers={**dict(headers), "Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")

        text = _fetch_guarded(gate, authorization, url,
                              transport or guarded_wire)
        return parse_bls_series(text)

    fetch._is_r10_real_fetcher = True
    return fetch
