"""REALTIME_FIRST_CONNECTION_GATE harness (directive §6): the short
(15–30 min, in-session) real-connection acceptance — DEV_READY until the
operator supplies credentials + the signed AUTH-A-RT record. The
precondition chain refuses BEFORE any connection and itemizes exactly
what is missing (BLOCKED_ENV, never guessed). An offline wiring walk is
labeled DEV_READY — REAL_CONNECTION_VERIFIED requires real bars through
the real factory.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from apps.r10_runtime.acceptance import (
    AcceptanceReport,
    run_acceptance,
)
from apps.market_gateway.adapter_gate_scenario import build_supply
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.historical_calendar import VersionedMarketCalendar

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 8)


def _root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _calendar() -> VersionedMarketCalendar:
    return VersionedMarketCalendar.from_supply(build_supply())


def _record_path(tmp_path: Path) -> Path:
    path = tmp_path / "auth_a_rt_record.json"
    path.write_text(json.dumps({
        "authorization_ref": "AUTH-A-RT-B1",
        "attested_by": "owner",
        "attested_at": "2026-12-08",
        "calendar_license_note": "batch-1 stream authorization",
        "restricted_research_permitted": True,
        "scope": {"start": "2026-12-08", "end": "2027-03-08",
                  "symbols": ["SPY", "QQQ"], "feed": "iex",
                  "timeframe": "1Min"},
    }), encoding="utf-8")
    return path


class _OfflineWiring:
    """A deterministic offline wiring walk: one bar per symbol, honest
    receipt instants. Stands in for the real factory in dry-run mode."""

    def __init__(self) -> None:
        self.connect_attempts = 0

    def walk(self, *, minutes: int, state_root: DevStateRoot,
             now: dt.datetime) -> dict[str, Any]:
        self.connect_attempts += 1
        base = now.replace(second=0, microsecond=0)
        bars: dict[str, list[dict[str, Any]]] = {}
        for symbol in ("SPY", "QQQ"):
            bars[symbol] = [{
                "symbol": symbol,
                "t": (base + dt.timedelta(minutes=1)).isoformat(),
                "received_at": (base + dt.timedelta(minutes=2)).isoformat(),
                "latency_s": 60.0,
                "close": "600.20",
            }]
        return {
            "connect_events": ["authenticated", "subscribed:SPY,QQQ"],
            "bars": bars,
            "receipt_symbols": ["SPY", "QQQ"],
            "missing_slots": {"SPY": 0, "QQQ": 0},
            "close_clean": True,
            "factory": "OFFLINE_WIRING_WALK",
        }


# ---- precondition chain ----

def test_precondition_chain_itemizes_missing(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=cal,
        credentials_env=("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"),
        authorization_record_path=None)
    assert report.status == "BLOCKED_ENV"
    assert any("APCA_API_KEY_ID" in item for item in report.blocked_items)
    assert any("APCA_API_SECRET_KEY" in item for item in report.blocked_items)
    assert any("authorization_record" in item for item in report.blocked_items)


def test_missing_record_only_when_creds_present(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=cal,
        authorization_record_path=None)
    assert report.status == "BLOCKED_ENV"
    assert report.blocked_items == (
        "authorization_record: no signed record supplied",)


def test_corrupt_record_refused(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=cal,
        authorization_record_path=bad)
    assert report.status == "BLOCKED_ENV"
    assert any("authorization_record" in item for item in report.blocked_items)


# ---- window rules ----

def test_minutes_clamped() -> None:
    report_low = AcceptanceReport.clamp_minutes(5)
    report_high = AcceptanceReport.clamp_minutes(99)
    assert report_low == 15 and report_high == 30


def test_offhours_refusal_and_forced_label(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    saturday = dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC)   # a Saturday
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)
    refused = run_acceptance(
        minutes=20, state_root=root, now=saturday, calendar=cal,
        authorization_record_path=record, wiring=None)
    assert refused.status == "REFUSED_OFFHOURS"
    forced = run_acceptance(
        minutes=20, state_root=root, now=saturday, calendar=cal,
        authorization_record_path=record, wiring=_OfflineWiring(),
        force_offhours=True, dry_run=True)
    assert forced.offhours_label == "OFFHOURS_WINDOW"


# ---- offline wiring walk: DEV_READY, never REAL_CONNECTION_VERIFIED ----

def test_dev_ready_wiring_walk(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)
    wiring = _OfflineWiring()
    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=cal,
        authorization_record_path=record, wiring=wiring, dry_run=True)
    assert report.status == "DEV_READY"
    assert report.bars_per_symbol == {"SPY": 1, "QQQ": 1}
    assert report.close_clean is True
    assert wiring.connect_attempts == 1
    # evidence file written from the actual run under the state root
    evidence_dir = root.resolve("evidence")
    candidates = list(evidence_dir.glob(
        "REALTIME_FIRST_CONNECTION_GATE_evidence_*.md"))
    assert candidates, "evidence md must be generated from the run"
    text = candidates[0].read_text(encoding="utf-8")
    assert "- status: **DEV_READY**" in text   # the STATUS line, not a note


def test_real_connection_label_requires_bars(tmp_path, monkeypatch) -> None:
    """A walk that produced ZERO bars must never claim verified."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)

    class _Mute:
        def walk(self, *, minutes, state_root, now):
            return {"connect_events": ["authenticated"], "bars": {},
                    "receipt_symbols": [], "missing_slots": {},
                    "close_clean": True, "factory": "OFFLINE_WIRING_WALK"}

    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=cal,
        authorization_record_path=record, wiring=_Mute(), dry_run=True)
    assert report.status == "DEV_READY"   # never VERIFIED without bars


# ---- review fix 9: no trusted calendar → BLOCKED_ENV, never a fixture ----

def test_no_calendar_is_blocked_env(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)
    report = run_acceptance(
        minutes=20, state_root=root, now=now, calendar=None,
        authorization_record_path=record, wiring=_OfflineWiring(),
        dry_run=True)
    assert report.status == "BLOCKED_ENV"
    assert any("calendar" in item for item in report.blocked_items)


# ---- review fix 10: a forced off-hours window can NEVER claim verified ----

def test_forced_offhours_never_claims_verified(tmp_path, monkeypatch) -> None:
    """REAL path (injected factory) + forced off-hours + bars arriving →
    still DEV_READY: directive §6 requires the window inside a session."""
    root = _root(tmp_path, monkeypatch)
    saturday = dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)
    report = run_acceptance(
        minutes=15, state_root=root, now=saturday,
        calendar=_calendar(), authorization_record_path=record,
        stream_factory=_WindowTransport, sleep_fn=lambda s: None,
        poll_interval_s=1.0, max_steps=5,
        force_offhours=True)
    assert report.offhours_label == "OFFHOURS_WINDOW"
    assert report.bars_per_symbol == {"SPY": 1, "QQQ": 1}   # bars arrived
    assert report.status == "DEV_READY"   # even with bars: never VERIFIED


# ---- review fix 4: the REAL path paces the window and reports honestly ----

class _WindowTransport:
    """A stream transport with the full round-1 conversation: status
    authenticated → (subscribe) → one bar per symbol, then idle."""

    def __init__(self) -> None:
        self.phase = 0
        self.delivered = {"SPY": False, "QQQ": False}

    def subscribe(self, symbols, feed) -> None:
        self.phase = 1

    def poll(self):
        from apps.market_gateway.stream_transport import StreamMessage
        now = dt.datetime.now(dt.timezone.utc)
        if self.phase == 0:
            return StreamMessage(kind="status",
                                 payload={"state": "authenticated"},
                                 received_at=now)
        for symbol, done in self.delivered.items():
            if not done:
                self.delivered[symbol] = True
                ts = dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC)
                return StreamMessage(
                    kind="bar", received_at=now,
                    payload={"symbol": symbol,
                             "timestamp": "2026-12-08T14:31:00Z",
                             "open": "600.00", "high": "600.30",
                             "low": "599.70", "close": "600.20",
                             "volume": "12500"})
        return None

    def close(self) -> None:
        pass


def test_real_path_paces_window_and_reports_honestly(
        tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    now = cal.session(DAY1).open_utc() + dt.timedelta(minutes=5)
    monkeypatch.setenv("APCA_API_KEY_ID", "test-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    record = _record_path(tmp_path)
    sleeps: list[float] = []

    report = run_acceptance(
        minutes=15, state_root=root, now=now, calendar=cal,
        authorization_record_path=record,
        stream_factory=_WindowTransport,
        sleep_fn=sleeps.append,
        poll_interval_s=1.0,
        max_steps=5,   # bounded steps instead of a 15-min wall clock
    )
    assert report.status == "DEV_READY"   # injected factory is not REAL
    assert report.factory_label == "INJECTED_FACTORY"
    assert report.bars_per_symbol == {"SPY": 1, "QQQ": 1}
    assert report.close_clean is True     # derived from the stop reason
    assert sleeps, "the window must be paced (no busy-poll)"
    assert report.missing_slots == {"SPY": 14, "QQQ": 14}   # 15-min window

