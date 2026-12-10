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
import re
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

_STREAM_AUTH_RECORD = "auth/stream_auth_a_rt_batch2_record.json"


class BackfillScopeRefused(ValueError):
    """The requested symbols are not covered by the signed record —
    or the record itself is missing/malformed. Fail closed."""


def authorized_symbols_or_refuse(requested: list[str],
                                 record_path) -> list[str]:
    """Validate requested symbols against the SIGNED stream authorization
    record on disk (directive A2, 2026-12-10: 补齐必须在 Batch-2 签批 REST
    范围内). Returns the deduplicated, order-preserved list; raises
    :class:`BackfillScopeRefused` before any wire intent when a symbol is
    outside the scope or the record cannot be trusted."""
    from pathlib import Path as _Path
    path = _Path(record_path)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        scope = record["scope"]
        signed = {str(s) for s in
                  tuple(scope.get("existing") or ())
                  + tuple(scope.get("added") or ())}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise BackfillScopeRefused(
            f"BACKFILL_SCOPE_RECORD_UNREADABLE: {exc}") from exc
    if not signed:
        raise BackfillScopeRefused("BACKFILL_SCOPE_RECORD_EMPTY")
    seen: set[str] = set()
    validated: list[str] = []
    for symbol in requested:
        if symbol not in signed:
            raise BackfillScopeRefused(
                f"SYMBOL_OUTSIDE_SIGNED_SCOPE: {symbol} not in "
                f"{sorted(signed)}")
        if symbol not in seen:
            seen.add(symbol)
            validated.append(symbol)
    return validated


def _bars_path_pattern(symbols: tuple[str, ...] | list[str]) -> str:
    """The wire-guard path pattern over EXACTLY the validated symbol set
    — the signed record is the single source of truth, never a
    hardcoded Batch-1 regex (found live 2026-12-10: the hardcoded
    SPY|QQQ pattern refused the Batch-2 ETFs the record authorizes)."""
    joined = "|".join(re.escape(s) for s in symbols)
    return rf"^/v2/stocks/({joined})/bars$"


class _LiveTransport:
    """The guarded GET transport against data.alpaca.markets only."""

    def __init__(self, symbols: tuple[str, ...] | list[str] = SYMBOLS) -> None:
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
            allowed_paths=(_bars_path_pattern(symbols),),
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
    parser.add_argument("--symbols", default="",
                        help="comma list; default SPY,QQQ — EVERY symbol "
                             "is validated against the signed Batch-2 "
                             "record on disk before any wire intent")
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
    try:
        symbols = authorized_symbols_or_refuse(
            [s.strip().upper() for s in args.symbols.split(",")
             if s.strip()] or list(SYMBOLS),
            state_root.resolve(_STREAM_AUTH_RECORD))
    except BackfillScopeRefused as exc:
        print(json.dumps({"backfill": f"REFUSED: {exc}"}))
        return 2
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
            _LiveTransport(symbols),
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
        for symbol in symbols:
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
