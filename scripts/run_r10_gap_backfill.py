"""Authorized REST gap backfill for a session window (2026-12-09 batch §4).

Repairs a DECLARED missing window of one session's SPY/QQQ minute bars
into ``stream/bars/<date>.jsonl`` after a realtime outage — e.g. the
2026-12-09 open-to-recovery segment lost to the D2 silent starvation.

Discipline (authorization §4 — 补采结果不得冒充实时接收证据):
- rows carry ``source=alpaca_iex_rest_backfill`` and
  ``quality=BACKFILLED_REST`` — never the realtime source tag;
- ``ts_available_utc`` is the REAL fetch receipt instant (when we could
  first use the bar), not the vendor event time;
- minutes already on file (realtime or earlier repair) are skipped and
  counted — idempotent, never a mass revision;
- wire intents go through the persisted daily envelope
  (``stream/backfill_ledger.json``, shared with any other backfill);
- minutes the vendor does not return (no IEX trades in that minute) are
  recorded as vendor-absent — never padded, never fabricated.

Credentials come from the environment (launcher discipline: the caller
dot-sources ``C:\\shutu\\secrets\\alpaca.env.ps1`` first). Values are
never read, logged or echoed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from apps.market_gateway.http_client import (  # noqa: E402
    GuardedGetClient,
    market_data_headers,
)
from apps.market_gateway.minute_backfill import (  # noqa: E402
    AUTH_A_RT_DAILY_REST_CAP,
    BackfillBudget,
    BackfillRefused,
    MinuteBackfillClient,
)
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402

SYMBOLS = ("SPY", "QQQ")


class _LiveTransport:
    """The guarded GET transport against data.alpaca.markets only."""

    def __init__(self) -> None:
        import os
        key = os.environ.get("APCA_API_KEY_ID")
        secret = os.environ.get("APCA_API_SECRET_KEY")
        if not key or not secret:
            raise SystemExit(
                json.dumps({"backfill": "BLOCKED_ENV",
                            "item": "alpaca credentials absent"}))
        self._headers = market_data_headers(key, secret)
        self._client = GuardedGetClient(
            allowed_hosts=("data.alpaca.markets",),
            allowed_paths=(r"^/v2/stocks/(SPY|QQQ)/bars$",),
            timeout_seconds=30.0)

    def get_json(self, *, host: str, path: str,
                 params: dict[str, Any]) -> dict[str, Any]:
        return self._client.get_json(host=host, path=path, params=params,
                                     headers=self._headers)


def _parse_utc(raw: str, name: str) -> dt.datetime:
    try:
        parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError as exc:
        raise SystemExit(json.dumps(
            {"backfill": "BAD_ARG", "item": f"{name}: {raw!r} ({exc})"}))
    if parsed.tzinfo is None:
        raise SystemExit(json.dumps(
            {"backfill": "NAIVE_TIMESTAMP", "item": name}))
    return parsed.astimezone(dt.timezone.utc)


def _expected_minutes(start: dt.datetime, end: dt.datetime) -> int:
    return max(0, int((end - start).total_seconds() // 60))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default=str(
        REPO_ROOT / "artifacts" / "r10_state"))
    parser.add_argument("--date", required=True, help="session date YYYY-MM-DD")
    parser.add_argument("--start-utc", required=True,
                        help="window start (aware ISO-8601, inclusive)")
    parser.add_argument("--end-utc", required=True,
                        help="window end (aware ISO-8601, exclusive)")
    args = parser.parse_args()

    start = _parse_utc(args.start_utc, "--start-utc")
    end = _parse_utc(args.end_utc, "--end-utc")
    now = dt.datetime.now(dt.timezone.utc)
    if start >= end:
        raise SystemExit(json.dumps({"backfill": "BAD_WINDOW"}))
    if end > now:
        raise SystemExit(json.dumps(
            {"backfill": "FUTURE_WINDOW",
             "detail": "a backfill window must already have happened"}))

    state_root = DevStateRoot.bind(args.state_root)
    out = state_root.resolve(f"stream/bars/{args.date}.jsonl")

    def _slot(row_ts: str) -> str:
        """Slot identity = the parsed INSTANT (offset-form normalized):
        realtime rows carry +00:00 while REST rows carry -04:00 for the
        same minute — string comparison would double-count the slot
        (found live 2026-12-09: QQQ 16:08 arrived both ways)."""
        try:
            return dt.datetime.fromisoformat(
                str(row_ts).replace("Z", "+00:00")).astimezone(
                dt.timezone.utc).isoformat()
        except ValueError:
            return str(row_ts)

    existing: set[tuple[str, str]] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            existing.add((row["asset_id"], _slot(row["ts_event_utc"])))

    try:
        client = MinuteBackfillClient(
            _LiveTransport(),
            BackfillBudget(max_per_minute=120,
                           daily_cap=AUTH_A_RT_DAILY_REST_CAP),
            state_root,
            clock=lambda: dt.datetime.now(dt.timezone.utc),
            sleep=lambda s: None)
    except BackfillRefused as exc:
        print(json.dumps({"backfill": f"REFUSED: {exc}"}))
        return 2

    expected_minutes = _expected_minutes(start, end)
    report: dict[str, Any] = {
        "session_date": args.date,
        "window_utc": [start.isoformat(), end.isoformat()],
        "expected_minutes_per_symbol": expected_minutes,
        "authorized_note": "2026-12-09 batch directive §4 (D4 REST gap "
                           "repair, realtime-vs-backfill provenance kept)",
    }
    total_new = 0
    try:
        for symbol in SYMBOLS:
            received_at = dt.datetime.now(dt.timezone.utc)
            fetch = client.fetch_minute_bars(
                symbol=symbol, start=start, end=end,
                received_at_utc=received_at)
            new = 0
            skipped_existing = 0
            with out.open("a", encoding="utf-8") as fh:
                for row in fetch.rows:
                    ts = str(row.get("t", ""))
                    if (symbol, _slot(ts)) in existing:
                        skipped_existing += 1
                        continue
                    existing.add((symbol, _slot(ts)))
                    fh.write(json.dumps({
                        "asset_id": symbol,
                        "ts_event_utc": ts,
                        # honest availability: the fetch receipt, never the
                        # vendor event time (backfill never masquerades as
                        # realtime reception)
                        "ts_available_utc": received_at.isoformat(),
                        "interval": "1Min",
                        "open": str(row.get("o")), "high": str(row.get("h")),
                        "low": str(row.get("l")), "close": str(row.get("c")),
                        "volume": str(row.get("v")),
                        "source": "alpaca_iex_rest_backfill",
                        "adjustment": "RAW",
                        "quality": "BACKFILLED_REST",
                    }, sort_keys=True) + "\n")
                    new += 1
            vendor_absent = max(0, expected_minutes - len(fetch.rows))
            report[symbol] = {
                "rows_fetched": len(fetch.rows),
                "new_rows_written": new,
                "skipped_already_on_file": skipped_existing,
                "vendor_absent_minutes": vendor_absent,
                "requests_spent": fetch.requests_spent,
            }
            total_new += new
    except BackfillRefused as exc:
        report["refused"] = f"{exc.reason}: {exc}"
        print(json.dumps(report, sort_keys=True))
        return 2
    report["total_new_rows"] = total_new
    report["daily_wire_intents_spent"] = client._ledger.count(
        now.astimezone(dt.timezone.utc).date())
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
