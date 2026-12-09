"""A4 minute backfill: session minute grid (ET/DST), gap detection, and
a budget-capped REST minute-bars client for AUTHORIZED gap repair.

Discipline mirrors ``HistoricalBarsClient`` (daily, M3.5 authorization —
untouched): guards at business entry, budget consumed at wire INTENT (a
failed send spends the authorized budget exactly like a success, so
retry loops cannot push unlimited failed requests past the cap),
page-token loop guard, schema echo checks. The daily REST envelope is
PERSISTED under the DevStateRoot (per-UTC-day counts) so the cap holds
across runs, and the wire rate is self-limited below the AUTH-A-RT
declared ceiling.

Honesty rules: backfilled bars carry ``ts_available_utc = receipt time``
and ``quality="BACKFILLED_REST"`` — recovered data is never backdated
into the live stream's availability story. Backfill appends ONLY the
missing slots; vendor over-delivery beyond missing slots is skipped and
counted (an identical bar under a later availability is a new delivery
fact we do not need — appending it would masquerade as a mass revision).
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping, Protocol

from apps.market_gateway.stream_collector import canonical_decimal
from apps.market_gateway.collection_session import STREAM_SYMBOL_UNIVERSE
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.calendar import SessionInfo
from trading_lab.data.dev_root import DevStateRoot

__all__ = [
    "AUTH_A_RT_DAILY_REST_CAP",
    "BackfillBudget",
    "BackfillRefused",
    "GapReport",
    "MinuteBackfillClient",
    "backfill_session",
    "detect_gaps",
    "expected_minute_slots",
]

#: AUTH-A-RT draft §4, self-imposed daily REST cap (request count per
#: UTC day, all symbols, incl. failed wire intents). Pinned in the draft.
AUTH_A_RT_DAILY_REST_CAP = 2000

_HOST = "data.alpaca.markets"
#: the signed AUTH-A-RT stream universe (Batch-1 + Batch-2, 2026-12-09) —
#: REST minute repairs may cover any symbol a signed record covers
SYMBOLS = STREAM_SYMBOL_UNIVERSE
_FEED = "iex"
_TIMEFRAME = "1Min"
_LEDGER_SCHEMA = "r10_backfill_ledger_v1"


class BackfillRefused(ValueError):
    """A backfill request violated a guard — refused before/without wire."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class BackfillTransport(Protocol):
    def get_json(self, *, host: str, path: str,
                 params: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class BackfillBudget:
    max_per_minute: int = 120          # AUTH-A-RT self-limit (≤ declared ceiling)
    daily_cap: int = AUTH_A_RT_DAILY_REST_CAP

    def __post_init__(self) -> None:
        if not 1 <= self.max_per_minute <= 120:
            raise ValueError(
                f"max_per_minute {self.max_per_minute} outside 1..120 "
                "(AUTH-A-RT declared self-limit)")
        if not 0 <= self.daily_cap <= AUTH_A_RT_DAILY_REST_CAP:
            raise ValueError(
                f"daily_cap {self.daily_cap} outside 0..{AUTH_A_RT_DAILY_REST_CAP}")


def expected_minute_slots(session: SessionInfo) -> tuple[dt.datetime, ...]:
    """Minute-open stamps ``[open_utc, close_utc)`` — derived in ET and
    converted, so DST transitions never shift the grid."""
    open_utc = session.open_utc()
    close_utc = session.close_utc()
    if open_utc is None or close_utc is None or close_utc <= open_utc:
        raise BackfillRefused("BAD_SESSION", "session has no usable open/close")
    total_minutes = int((close_utc - open_utc).total_seconds() // 60)
    return tuple(open_utc + dt.timedelta(minutes=k) for k in range(total_minutes))


@dataclass(frozen=True)
class GapReport:
    missing: dict[str, tuple[dt.datetime, ...]]
    covered_minutes: dict[str, int]
    expected_total: int


def detect_gaps(store: MinuteBarStore, session: SessionInfo,
                symbols: Iterable[str], *, asof_utc: dt.datetime) -> GapReport:
    """Expected minute slots with no admissible bar at ``asof_utc``."""
    expected = expected_minute_slots(session)
    expected_set = set(expected)
    visible: dict[str, set[dt.datetime]] = {s: set() for s in symbols}
    for bar in store.history_view(asof_utc):
        if bar.asset_id in visible and bar.interval == "1m" \
                and bar.ts_event_utc in expected_set:
            visible[bar.asset_id].add(bar.ts_event_utc)
    missing: dict[str, tuple[dt.datetime, ...]] = {}
    covered: dict[str, int] = {}
    for symbol in symbols:
        gap = tuple(slot for slot in expected
                    if slot not in visible[symbol])
        missing[symbol] = gap
        covered[symbol] = len(expected) - len(gap)
    return GapReport(missing=missing, covered_minutes=covered,
                     expected_total=len(expected))


@dataclass(frozen=True)
class _FetchResult:
    rows: tuple[dict[str, Any], ...]
    requests_spent: int


class _DailyLedger:
    """Persisted per-UTC-day wire-intent counts (write-through, reloaded
    from disk on EVERY read: overlapping client instances must share one
    envelope, never each their own stale copy)."""

    def __init__(self, state_root: DevStateRoot) -> None:
        self._path = state_root.resolve("stream/backfill_ledger.json")
        self._days: dict[str, int] = {}
        self._reload()

    def _reload(self) -> None:
        self._days = {}
        if not self._path.exists():
            return
        try:
            doc = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError,
                ValueError, TypeError) as exc:
            raise BackfillRefused(
                "LEDGER_CORRUPT",
                f"backfill ledger at {self._path} is not valid JSON: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != _LEDGER_SCHEMA:
            raise BackfillRefused(
                "LEDGER_CORRUPT",
                f"backfill ledger at {self._path} has an unrecognized schema "
                "— refusing to count against an unknown envelope")
        days = doc.get("days", {})
        if not isinstance(days, dict):
            raise BackfillRefused(
                "LEDGER_CORRUPT", "days block missing or malformed")
        for key, value in days.items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise BackfillRefused(
                    "LEDGER_CORRUPT",
                    f"day {key!r} count {value!r} is not a non-negative int")
        self._days = {str(k): int(v) for k, v in days.items()}

    def count(self, day: dt.date) -> int:
        self._reload()
        return self._days.get(day.isoformat(), 0)

    def bump(self, day: dt.date, n: int = 1) -> None:
        self._reload()
        key = day.isoformat()
        self._days[key] = self._days.get(key, 0) + n
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # atomic replace: a torn ledger must never exist on disk
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(
            {"schema": _LEDGER_SCHEMA, "days": self._days},
            sort_keys=True, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)


class MinuteBackfillClient:
    def __init__(
        self,
        transport: BackfillTransport,
        budget: BackfillBudget,
        state_root: DevStateRoot,
        *,
        clock: Callable[[], dt.datetime],
        sleep: Callable[[float], None],
        max_bars_per_page: int = 10000,
    ) -> None:
        self._transport = transport
        self._budget = budget
        self._ledger = _DailyLedger(state_root)
        self._clock = clock
        self._sleep = sleep
        self._page_limit = max_bars_per_page
        self._wire_times: deque[dt.datetime] = deque()
        self.requests_spent = 0

    # -- guards ---------------------------------------------------------------

    def fetch_minute_bars(self, *, symbol: str, start: dt.datetime,
                          end: dt.datetime,
                          received_at_utc: dt.datetime) -> _FetchResult:
        if symbol not in SYMBOLS:
            raise BackfillRefused(
                "SYMBOL_NOT_AUTHORIZED",
                f"{symbol!r} outside the signed AUTH-A-RT stream universe "
                f"({len(SYMBOLS)} symbols)")
        for name, stamp in (("start", start), ("end", end)):
            if stamp.tzinfo is None:
                raise BackfillRefused(
                    "NAIVE_TIMESTAMP",
                    f"{name} must be timezone-aware (PIT discipline)")
        if start >= end:
            raise BackfillRefused("BAD_WINDOW", f"start {start} >= end {end}")

        rows: list[dict[str, Any]] = []
        token: str | None = None
        seen_tokens: set[str] = set()
        requests = 0
        while True:
            # the daily envelope is checked FIRST: a refused request must
            # never sit through a rate-limit defer (or pollute the window)
            now = self._clock()
            if now.tzinfo is None:
                raise BackfillRefused(
                    "NAIVE_CLOCK",
                    "backfill clock must be timezone-aware — the daily "
                    "envelope is keyed by UTC day")
            day = now.astimezone(dt.timezone.utc).date()
            if self._ledger.count(day) >= self._budget.daily_cap:
                raise BackfillRefused(
                    "DAILY_BUDGET_EXHAUSTED",
                    f"{self._ledger.count(day)} wire intents already spent on "
                    f"{day.isoformat()}; cap is {self._budget.daily_cap}")
            self._enforce_rate_limit()
            params: dict[str, Any] = {
                "adjustment": "raw",
                "end": end.isoformat().replace("+00:00", "Z"),
                "feed": _FEED,
                "limit": str(self._page_limit),
                "start": start.isoformat().replace("+00:00", "Z"),
                "timeframe": _TIMEFRAME,
            }
            if token is not None:
                params["page_token"] = token
            path = f"/v2/stocks/{symbol}/bars"
            # budget accounting at wire INTENT — a failed send spends it
            self._ledger.bump(day)
            requests += 1
            self.requests_spent += 1
            payload = self._transport.get_json(host=_HOST, path=path,
                                               params=params)
            echo = payload.get("symbol")
            if echo != symbol:
                raise BackfillRefused(
                    "SYMBOL_MISMATCH",
                    f"response echo {echo!r} != requested {symbol!r}")
            bars = payload.get("bars")
            if not isinstance(bars, list) or not bars:
                raise BackfillRefused(
                    "EMPTY_PAGE",
                    f"page {requests} carried no bars — refusing, not padding")
            rows.extend(bars)
            token = payload.get("next_page_token")
            if token is None:
                break
            if not isinstance(token, str) or not token:
                raise BackfillRefused(
                    "MALFORMED_PAGE_TOKEN", "page token must be a non-empty string")
            if token in seen_tokens:
                raise BackfillRefused(
                    "PAGE_TOKEN_LOOP",
                    f"token {token!r} already followed — vendor is looping")
            seen_tokens.add(token)
        return _FetchResult(rows=tuple(rows), requests_spent=requests)

    def _enforce_rate_limit(self) -> None:
        """True sliding window: expire only entries older than 60 s and
        defer until the OLDEST in-window send leaves — never bulk-clear,
        which would let a late-window burst double the effective rate."""
        now = self._clock()
        while True:
            window_start = now - dt.timedelta(seconds=60)
            while self._wire_times and self._wire_times[0] <= window_start:
                self._wire_times.popleft()
            if len(self._wire_times) < self._budget.max_per_minute:
                self._wire_times.append(now)
                return
            wait_until = self._wire_times[0] + dt.timedelta(seconds=60)
            delay = (wait_until - now).total_seconds()
            if delay > 0:
                self._sleep(delay)
            now = self._clock()
            if now < wait_until:
                raise BackfillRefused(
                    "CLOCK_NOT_ADVANCING",
                    f"clock did not advance past {wait_until.isoformat()} "
                    "after a rate-limit defer — refusing to spin the wire")


@dataclass(frozen=True)
class BackfillReport:
    requests_spent: int
    bars_backfilled: int
    overdelivered_skipped: int
    duplicates: int
    still_missing: dict[str, int]


def backfill_session(store: MinuteBarStore, client: MinuteBackfillClient,
                     session: SessionInfo, symbols: Iterable[str], *,
                     received_at_utc: dt.datetime) -> BackfillReport:
    """Detect gaps for ``symbols`` in ``session`` and repair them within
    the client's budget. Idempotent: repaired gaps yield no further wire
    intents."""
    symbols = tuple(symbols)
    gaps = detect_gaps(store, session, symbols, asof_utc=received_at_utc)
    expected_set = set(expected_minute_slots(session))
    total_requests = 0
    total_backfilled = 0
    total_skipped = 0
    total_duplicates = 0
    for symbol in symbols:
        missing = gaps.missing[symbol]
        if not missing:
            continue
        missing_set = set(missing)
        # spend accounting via the client's cumulative counter: guard
        # refusals spend nothing (they raise before the wire intent),
        # failed transport attempts do — the delta sees both truly
        spent_before = client.requests_spent
        fetch = _fetch_with_one_retry(client, symbol=symbol, session=session,
                                      received_at_utc=received_at_utc)
        total_requests += client.requests_spent - spent_before
        for row in fetch.rows:
            slot = dt.datetime.fromisoformat(
                str(row["t"]).replace("Z", "+00:00"))
            if slot not in missing_set or slot not in expected_set:
                total_skipped += 1
                continue
            bar = MarketBar(
                asset_id=symbol,
                ts_event_utc=slot,
                ts_available_utc=received_at_utc,
                interval="1m",
                open=canonical_decimal(str(row["o"])),
                high=canonical_decimal(str(row["h"])),
                low=canonical_decimal(str(row["l"])),
                close=canonical_decimal(str(row["c"])),
                volume=canonical_decimal(str(row["v"])),
                source="alpaca_iex_rest",
                adjustment=AdjustmentKind.RAW,
                quality="BACKFILLED_REST",
            )
            result = store.append(bar)
            if result.status.value == "DUPLICATE":
                total_duplicates += 1
            else:
                total_backfilled += 1
    after = detect_gaps(store, session, symbols, asof_utc=received_at_utc)
    return BackfillReport(
        requests_spent=total_requests,
        bars_backfilled=total_backfilled,
        overdelivered_skipped=total_skipped,
        duplicates=total_duplicates,
        still_missing={s: len(after.missing[s]) for s in symbols},
    )


def _fetch_with_one_retry(client: MinuteBackfillClient, *, symbol: str,
                          session: SessionInfo,
                          received_at_utc: dt.datetime):
    """One deterministic retry on a transport-level failure: the failed
    wire intent has already consumed budget (counted at intent), the
    retry spends its own. A second failure propagates — never hide it."""
    try:
        return client.fetch_minute_bars(
            symbol=symbol, start=session.open_utc(), end=session.close_utc(),
            received_at_utc=received_at_utc)
    except OSError:
        return client.fetch_minute_bars(
            symbol=symbol, start=session.open_utc(), end=session.close_utc(),
            received_at_utc=received_at_utc)
