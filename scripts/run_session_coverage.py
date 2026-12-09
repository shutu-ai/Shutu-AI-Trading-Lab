"""Full-session coverage verification (batch directive §9, one-shot).

Computes, per symbol, the REAL minute-level coverage of one session
from the runtime's persisted bars file — three strictly separated
columns (实时 / 补采 / 缺口) plus an authorized REST cross-check that
classifies each still-missing minute as vendor-absent (no IEX trades
that minute — no bar exists anywhere) or missed (a vendor bar exists
that we never received). 补采后的完整度永不冒充实时覆盖率.

Run AFTER the session close (21:00Z):
  powershell -Command ". C:\\shutu\\secrets\\alpaca.env.ps1; & <venv-python> scripts/run_session_coverage.py --date 2026-12-09"
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

HOST = "data.alpaca.markets"


def _session_bounds(day: str) -> tuple[dt.datetime, dt.datetime]:
    """Regular US-equity session in UTC: 09:30–16:00 ET, DST-correct for
    December (EST = UTC-5)."""
    d = dt.date.fromisoformat(day)
    open_utc = dt.datetime.combine(d, dt.time(14, 30), tzinfo=dt.timezone.utc)
    close_utc = dt.datetime.combine(d, dt.time(21, 0), tzinfo=dt.timezone.utc)
    return open_utc, close_utc


def _slots(open_utc: dt.datetime, close_utc: dt.datetime) -> list[str]:
    total = int((close_utc - open_utc).total_seconds() // 60)
    return [(open_utc + dt.timedelta(minutes=k)).isoformat()
            for k in range(total)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--state-root", default=str(
        REPO_ROOT / "artifacts" / "r10_state"))
    parser.add_argument("--vendor-cross-check", action="store_true",
                        help="classify missing minutes against the vendor "
                             "(1 REST request per symbol with missing slots)")
    parser.add_argument("--symbols", default="",
        help="comma list (default: every symbol present in the file)")
    args = parser.parse_args()

    open_utc, close_utc = _session_bounds(args.date)
    slots = _slots(open_utc, close_utc)
    slot_set = set(slots)
    path = (Path(args.state_root) / "stream" / "bars"
            / f"{args.date}.jsonl")
    realtime: dict[str, set[str]] = defaultdict(set)
    backfill: dict[str, set[str]] = defaultdict(set)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        ts = dt.datetime.fromisoformat(
            str(row["ts_event_utc"]).replace("Z", "+00:00")
        ).astimezone(dt.timezone.utc).isoformat()
        if ts not in slot_set:
            continue   # outside the regular-session grid (e.g. premarket)
        bucket = realtime if row.get("source") == "alpaca_iex" else backfill
        bucket[row["asset_id"]].add(ts)

    symbols = (sorted(set(realtime) | set(backfill))
               if not args.symbols else args.symbols.split(","))
    report: dict[str, Any] = {
        "session_date": args.date,
        "window_utc": [open_utc.isoformat(), close_utc.isoformat()],
        "expected_minutes_per_symbol": len(slots),
        "symbols": {},
    }
    missing_all: dict[str, list[str]] = {}
    for symbol in symbols:
        rt = realtime.get(symbol, set())
        bf = backfill.get(symbol, set())
        merged = rt | bf
        missing = [s for s in slots if s not in merged]
        missing_all[symbol] = missing
        report["symbols"][symbol] = {
            "realtime_minutes": len(rt),
            "backfill_minutes": len(bf),
            "merged_minutes": len(merged),
            "missing_minutes": len(missing),
            "realtime_coverage": round(len(rt) / len(slots), 4),
            "merged_coverage": round(len(merged) / len(slots), 4),
            "note": "realtime_coverage ≠ merged_coverage — 补采不冒充实时",
        }

    if args.vendor_cross_check:
        import os
        key = os.environ.get("APCA_API_KEY_ID")
        secret = os.environ.get("APCA_API_SECRET_KEY")
        if not key or not secret:
            report["vendor_cross_check"] = "SKIPPED: credentials absent"
        else:
            from apps.market_gateway.http_client import (
                GuardedGetClient, market_data_headers)
            headers = market_data_headers(key, secret)
            client = GuardedGetClient(
                allowed_hosts=(HOST,),
                allowed_paths=(r"^/v2/stocks/(SPY|QQQ|[A-Z]{1,5})/bars$",),
                timeout_seconds=30.0)
            vendor: dict[str, Any] = {}
            for symbol, missing in missing_all.items():
                if not missing:
                    vendor[symbol] = {"missed": 0, "vendor_absent": 0}
                    continue
                params = {
                    "adjustment": "raw", "feed": "iex",
                    "start": open_utc.isoformat().replace("+00:00", "Z"),
                    "end": close_utc.isoformat().replace("+00:00", "Z"),
                    "timeframe": "1Min", "limit": "10000",
                }
                url = (f"https://{HOST}/v2/stocks/{symbol}/bars?"
                       + urllib.parse.urlencode(params))
                client.validate_request(HOST, f"/v2/stocks/{symbol}/bars",
                                        headers=headers)
                request = urllib.request.Request(
                    url, headers=dict(headers), method="GET")
                with urllib.request.urlopen(request, timeout=30) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                vendor_slots = {
                    dt.datetime.fromisoformat(
                        str(b["t"]).replace("Z", "+00:00"))
                    .astimezone(dt.timezone.utc).isoformat()
                    for b in payload.get("bars", [])}
                missed = [m for m in missing if m in vendor_slots]
                vendor[symbol] = {
                    "missed": len(missed),
                    "vendor_absent": len(missing) - len(missed),
                    "missed_samples": missed[:5],
                }
            report["vendor_cross_check"] = vendor

    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=1))
    out = Path(args.state_root) / "stream" / f"coverage_full_session_{args.date}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True,
                              indent=1), encoding="utf-8")
    print(f"written: {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
