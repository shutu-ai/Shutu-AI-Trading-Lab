"""A4 minute backfill: ET/DST session grid, gap detection, budget-capped
REST client (budget-before-wire, persisted daily ledger), rate limit.

All transport work runs on a scripted fake — no network. The client
mirrors the HistoricalBarsClient discipline: guards at business entry,
budget consumed at wire INTENT (failed sends count), page-token loop
guard, schema echo checks.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Mapping

import pytest

from apps.market_gateway.minute_backfill import (
    AUTH_A_RT_DAILY_REST_CAP,
    BackfillBudget,
    BackfillRefused,
    MinuteBackfillClient,
    backfill_session,
    detect_gaps,
    expected_minute_slots,
)
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.calendar import MarketCalendar, SessionInfo

CAL = MarketCalendar(holidays=set())
SESSION_OCT30 = CAL.session(dt.date(2026, 10, 30))   # EDT full day
SESSION_NOV2 = CAL.session(dt.date(2026, 11, 2))     # EST full day
HALF_DAY = SessionInfo(date=dt.date(2026, 12, 24), is_trading_day=True,
                       is_half_day=True, open_et=dt.time(9, 30),
                       close_et=dt.time(13, 0))
RECEIPT = dt.datetime(2026, 10, 30, 21, 30, 0, tzinfo=dt.timezone.utc)


class FakeClock:
    def __init__(self) -> None:
        self._now = RECEIPT

    def now(self) -> dt.datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += dt.timedelta(seconds=seconds)


class FakeTransport:
    def __init__(self, pages: list[Mapping[str, Any]] | None = None,
                 fail_first_with: Exception | None = None) -> None:
        self._pages = list(pages or [])
        self._fail_first = fail_first_with
        self.calls: list[Mapping[str, Any]] = []

    def get_json(self, *, host: str, path: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        self.calls.append(dict(params))
        if self._fail_first is not None:
            exc = self._fail_first
            self._fail_first = None
            raise exc
        if not self._pages:
            raise AssertionError("transport consulted beyond scripted pages")
        return self._pages.pop(0)


def _bar_row(symbol: str, minute_open: dt.datetime) -> dict[str, str]:
    base = Decimal("600.00") + Decimal(
        (minute_open - SESSION_OCT30.open_utc()).total_seconds() / 60
    ) * Decimal("0.01")
    return {"t": minute_open.isoformat().replace("+00:00", "Z"),
            "o": str(base), "h": str(base + Decimal("0.05")),
            "l": str(base - Decimal("0.05")), "c": str(base + Decimal("0.02")),
            "v": "12500"}


def _live_bar(symbol: str, minute_open: dt.datetime, row: Mapping[str, str]) -> MarketBar:
    return MarketBar(
        asset_id=symbol, ts_event_utc=minute_open,
        ts_available_utc=minute_open + dt.timedelta(minutes=1),
        interval="1m",
        open=Decimal(str(row["o"])), high=Decimal(str(row["h"])),
        low=Decimal(str(row["l"])), close=Decimal(str(row["c"])),
        volume=Decimal(str(row["v"])),
        source="alpaca_iex", adjustment=AdjustmentKind.RAW, quality="OK")


def _full_session_store(symbols: tuple[str, ...], session,
                        skip: dict[str, set[int]] | None = None) -> MinuteBarStore:
    store = MinuteBarStore()
    skip = skip or {}
    for slot in expected_minute_slots(session):
        idx = int((slot - session.open_utc()).total_seconds() // 60)
        for symbol in symbols:
            if idx in skip.get(symbol, set()):
                continue
            store.append(_live_bar(symbol, slot, _bar_row(symbol, slot)))
    return store


def test_grid_counts_regular_half_day_and_dst() -> None:
    full_oct = expected_minute_slots(SESSION_OCT30)
    full_nov = expected_minute_slots(SESSION_NOV2)
    assert len(full_oct) == 390
    assert len(full_nov) == 390
    # DST: Oct 30 is EDT (UTC-4) → 13:30 UTC open; Nov 2 is EST (UTC-5) → 14:30 UTC
    assert full_oct[0] == dt.datetime(2026, 10, 30, 13, 30, tzinfo=dt.timezone.utc)
    assert full_nov[0] == dt.datetime(2026, 11, 2, 14, 30, tzinfo=dt.timezone.utc)
    assert full_oct[-1] == dt.datetime(2026, 10, 30, 19, 59, tzinfo=dt.timezone.utc)
    # half day: 09:30–13:00 ET = 210 minute slots (12/24 is EST, UTC-5)
    half_slots = expected_minute_slots(HALF_DAY)
    assert len(half_slots) == 210
    assert half_slots[-1] == dt.datetime(2026, 12, 24, 17, 59, tzinfo=dt.timezone.utc)


def test_gap_detection_finds_missing_minutes() -> None:
    store = _full_session_store(("SPY", "QQQ"), SESSION_OCT30,
                                skip={"SPY": {100, 200}})
    asof = dt.datetime(2026, 10, 30, 21, 0, tzinfo=dt.timezone.utc)
    report = detect_gaps(store, SESSION_OCT30, ("SPY", "QQQ"), asof_utc=asof)
    open_utc = SESSION_OCT30.open_utc()
    assert report.missing["SPY"] == (
        open_utc + dt.timedelta(minutes=100), open_utc + dt.timedelta(minutes=200))
    assert report.missing["QQQ"] == ()
    assert report.covered_minutes == {"SPY": 388, "QQQ": 390}
    assert report.expected_total == 390


def _client(transport: FakeTransport, state_root, clock: FakeClock,
            sleeps: list[float] | None = None,
            *, max_bars_per_page: int = 10000) -> MinuteBackfillClient:
    return MinuteBackfillClient(
        transport, BackfillBudget(max_per_minute=120,
                                  daily_cap=AUTH_A_RT_DAILY_REST_CAP),
        state_root, clock=clock.now,
        sleep=(lambda s: (sleeps.append(s), clock.advance(s)) if sleeps is not None
               else clock.advance(s)),
        max_bars_per_page=max_bars_per_page)


def test_backfill_repairs_gap_with_backfilled_quality(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    store = _full_session_store(("SPY",), SESSION_OCT30, skip={"SPY": {7, 8}})
    missing = [SESSION_OCT30.open_utc() + dt.timedelta(minutes=m) for m in (7, 8)]
    pages = [{"symbol": "SPY",
              "bars": [_bar_row("SPY", slot) for slot in missing],
              "next_page_token": None}]
    transport = FakeTransport(pages)
    client = _client(transport, state_root, FakeClock())
    report = backfill_session(store, client, SESSION_OCT30, ("SPY",),
                              received_at_utc=RECEIPT)
    assert report.requests_spent == 1
    assert report.bars_backfilled == 2
    assert report.still_missing == {"SPY": 0}
    repaired = [b for b in store.history_view(RECEIPT)
                if b.ts_event_utc in missing]
    assert len(repaired) == 2
    assert all(b.quality == "BACKFILLED_REST" for b in repaired)
    assert all(b.ts_available_utc == RECEIPT for b in repaired)
    # window discipline hit the wire
    assert transport.calls[0]["feed"] == "iex"
    assert transport.calls[0]["timeframe"] == "1Min"


def test_backfill_overlap_skips_overdelivery_and_is_idempotent(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    store = _full_session_store(("SPY",), SESSION_OCT30, skip={"SPY": {0, 1}})
    # vendor over-delivers: the response covers the WHOLE session
    full_rows = [_bar_row("SPY", slot) for slot in expected_minute_slots(SESSION_OCT30)]
    pages = [{"symbol": "SPY", "bars": full_rows, "next_page_token": None}]
    transport = FakeTransport(pages)
    client = _client(transport, state_root, FakeClock())
    audit_before = len(store.load_all())
    report = backfill_session(store, client, SESSION_OCT30, ("SPY",),
                              received_at_utc=RECEIPT)
    assert report.bars_backfilled == 2
    assert report.overdelivered_skipped == 388
    assert len(store.load_all()) == audit_before + 2   # no store churn
    # idempotence: gaps now empty → second run sends NOTHING
    report2 = backfill_session(store, client, SESSION_OCT30, ("SPY",),
                               received_at_utc=RECEIPT + dt.timedelta(minutes=1))
    assert report2.requests_spent == 0
    assert len(transport.calls) == 1


def test_failed_wire_consumes_budget(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    store = _full_session_store(("SPY",), SESSION_OCT30, skip={"SPY": {5}})
    transport = FakeTransport(
        fail_first_with=OSError("connection reset"),
        pages=[{"symbol": "SPY",
                "bars": [_bar_row("SPY", SESSION_OCT30.open_utc()
                                  + dt.timedelta(minutes=5))],
                "next_page_token": None}])
    client = _client(transport, state_root, FakeClock())
    report = backfill_session(store, client, SESSION_OCT30, ("SPY",),
                              received_at_utc=RECEIPT)
    assert report.requests_spent == 2      # failed intent + successful retry
    ledger = json.loads(
        state_root.resolve("stream/backfill_ledger.json").read_text(encoding="utf-8"))
    assert ledger["days"][RECEIPT.date().isoformat()] == 2


def test_daily_cap_refuses_before_wire(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    ledger_path = state_root.resolve("stream/backfill_ledger.json")
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(json.dumps({
        "schema": "r10_backfill_ledger_v1",
        "days": {RECEIPT.date().isoformat(): AUTH_A_RT_DAILY_REST_CAP},
    }), encoding="utf-8")
    transport = FakeTransport()
    client = _client(transport, state_root, FakeClock())
    store = _full_session_store(("SPY",), SESSION_OCT30, skip={"SPY": {5}})
    with pytest.raises(BackfillRefused, match="DAILY_BUDGET_EXHAUSTED"):
        backfill_session(store, client, SESSION_OCT30, ("SPY",),
                         received_at_utc=RECEIPT)
    assert transport.calls == []


def test_rate_limit_defers_121st_request(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    store = _full_session_store(("SPY",), SESSION_OCT30,
                                skip={"SPY": set(range(121))})
    missing = [SESSION_OCT30.open_utc() + dt.timedelta(minutes=m)
               for m in range(121)]
    pages: list[dict[str, Any]] = []
    for i, slot in enumerate(missing):
        pages.append({"symbol": "SPY", "bars": [_bar_row("SPY", slot)],
                      "next_page_token": None if i == len(missing) - 1
                      else f"tok{i}"})
    transport = FakeTransport(pages)
    clock = FakeClock()
    sleeps: list[float] = []
    client = _client(transport, state_root, clock, sleeps, max_bars_per_page=1)
    report = backfill_session(store, client, SESSION_OCT30, ("SPY",),
                              received_at_utc=RECEIPT + dt.timedelta(minutes=5))
    assert report.requests_spent == 121
    assert sleeps == [60.0]   # exactly one window defer
    assert report.still_missing == {"SPY": 0}


def test_unauthorized_symbol_refused_at_business_entry(
        tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    transport = FakeTransport()
    client = _client(transport, state_root, FakeClock())
    store = MinuteBarStore()
    with pytest.raises(BackfillRefused, match="SYMBOL_NOT_AUTHORIZED"):
        client.fetch_minute_bars(symbol="AAPL", start=RECEIPT - dt.timedelta(hours=1),
                                 end=RECEIPT, received_at_utc=RECEIPT)
    assert transport.calls == []


def test_page_token_loop_refused(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_root = _root(tmp_path, monkeypatch)
    store = _full_session_store(("SPY",), SESSION_OCT30, skip={"SPY": {5}})
    token_page = {"symbol": "SPY",
                  "bars": [_bar_row("SPY", SESSION_OCT30.open_utc()
                                    + dt.timedelta(minutes=5))],
                  "next_page_token": "loop"}
    transport = FakeTransport(pages=[dict(token_page), dict(token_page)])
    client = _client(transport, state_root, FakeClock())
    with pytest.raises(BackfillRefused, match="PAGE_TOKEN_LOOP"):
        backfill_session(store, client, SESSION_OCT30, ("SPY",),
                         received_at_utc=RECEIPT)


def _root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    from trading_lab.data.dev_root import DevStateRoot

    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True, exist_ok=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
