"""BEA live metadata probe (2026-12-09 batch §6, one-shot): verifies the
real API contract BEFORE the runtime pins any series.

Sequence: GetParameterList (NIPA) → candidate-table GetData probes for
the directive's priority series. Output = the pinned table/line mapping
with provenance (URL + retrieval instant), written to stdout for the
wiring evidence. READ-ONLY; 2-8 wire intents against the bea_api record.

Run (key from the environment, launcher discipline):
  powershell -Command ". C:\\shutu\\secrets\\bea.env.ps1; & <venv-python> scripts/probe_bea_api.py"
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from apps.info_gateway.real_http import HttpGate  # noqa: E402
from apps.info_gateway.bea_fetcher import parse_bea_data  # noqa: E402

HOST = "apps.bea.gov"
PATH = "/api/data"
GATE = HttpGate({HOST: (PATH,)})


def _get(params: dict[str, str]) -> dict:
    key = os.environ.get("BEA_API_KEY")
    if not key:
        print(json.dumps({"probe": "BLOCKED_ENV", "item": "BEA_API_KEY"}))
        raise SystemExit(2)
    query = dict(params, UserID=key, ResultFormat="JSON")
    url = f"https://{HOST}{PATH}?{urllib.parse.urlencode(query)}"
    GATE.check(url)
    request = urllib.request.Request(url, headers={"User-Agent": "ShutuTradingLab/0.3"}, method="GET")
    with urllib.request.urlopen(request, timeout=30) as response:
        text = response.read().decode("utf-8")
    return json.loads(text)


def main() -> int:
    stamp = dt.datetime.now(dt.timezone.utc).isoformat()
    report: dict[str, object] = {"probe": "BEA_METADATA", "at_utc": stamp}
    # 1) the NIPA parameter list — official metadata, proves the wire
    meta = _get({"method": "GetParameterList", "DataSetName": "NIPA"})
    meta_result = meta.get("BEAAPI_Result")
    params = meta_result[0].get("ParameterList", {}).get("Parameter", []) \
        if isinstance(meta_result, list) and meta_result else []
    report["nipa_parameters"] = [p.get("ParameterName") for p in params]
    report["get_parameter_list"] = "OK" if params else "EMPTY"

    # 2) candidate tables for the directive's priority series — line
    #    labels come back in the Data rows; the PIN is decided from these
    #    labels, never from memory
    for label, table, frequency in (
            ("gdp_current", "T10101", "Q"),
            ("real_related", "T10106", "Q"),
            ("pce_price", "T20304", "Q"),
            ("personal_income", "T20100", "Q")):
        try:
            doc = _get({"method": "GetData", "DataSetName": "NIPA",
                        "TableName": table, "Frequency": frequency,
                        "Year": "2024,2025,2026"})
            rows = parse_bea_data(json.dumps(doc))
            report[label] = {
                "table": table,
                "rows_sample": len(rows),
                "first_row": rows[0] if rows else None,
                "line_numbers": sorted({str(r.get("LineNUmber", ""))
                                        for r in rows})[:8],
            }
        except Exception as exc:
            # A4 (2026-12-10): exception text may embed the keyed URL —
            # redact the key value (without printing it) before the
            # report reaches stdout/session transcripts
            key = os.environ.get("BEA_API_KEY") or ""
            detail = str(exc)[:200]
            if key:
                detail = detail.replace(key, "[REDACTED]")
            report[label] = {"table": table, "refused": detail}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
