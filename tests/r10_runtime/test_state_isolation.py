"""D1 state isolation (2026-12-09): simulated sessions never write the
real state root.

The 12-08 acceptance walk bound the dev-tree DEFAULT state root (the
production runtime's live state) and drove injected-clock simulated
sessions through it — fabricated coverage summaries and a future
checkpoint watermark landed in production state. These tests pin the
structural fix: offline simulated-session entrypoints (the acceptance
wiring walk, the gate scenarios) REFUSE a public default bind
(``SANDBOX_REQUIRED``) before any write, while the production runtime —
the legitimate owner of the default root — keeps working unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import datetime as dt

from apps.market_gateway.adapter_gate_scenario import run_adapter_gate
from apps.market_gateway.stream_gate_scenario import run_two_session_gate
from apps.r10_runtime.acceptance import run_acceptance
from trading_lab.data.dev_root import DevRootError, DevStateRoot
from trading_lab.data.historical_calendar import VersionedMarketCalendar

UTC = dt.timezone.utc


def _fixture_calendar() -> VersionedMarketCalendar:
    from apps.market_gateway.stream_gate_scenario import build_supply
    return VersionedMarketCalendar.from_supply(build_supply())


def _creds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APCA_API_KEY_ID", "test-key-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")


def _signed_record(tmp_path: Path) -> Path:
    path = tmp_path / "stream_auth_record.json"
    path.write_text("""{
        "authorization_ref": "AUTH-A-RT-B1",
        "attested_by": "owner",
        "attested_at": "2026-12-08",
        "calendar_license_note": "isolation-test record",
        "scope": {"start": "2026-12-08", "end": "2027-03-08",
                  "symbols": ["SPY", "QQQ"], "feed": "iex",
                  "timeframe": "1Min"}
    }""", encoding="utf-8")
    return path


def _real_default_root() -> DevStateRoot:
    """A PUBLIC bind of the dev-tree default — the production runtime's
    own binding. Binding is read-only; the tests below assert the
    offline walks REFUSE it before any write."""
    return DevStateRoot.bind(str(REPO_ROOT / "artifacts" / "r10_state"))


def test_offline_walk_refuses_real_default_root(
        tmp_path, monkeypatch) -> None:
    _creds(monkeypatch)
    report = run_acceptance(
        minutes=15, state_root=_real_default_root(),
        authorization_record_path=_signed_record(tmp_path),
        force_offhours=True, dry_run=True, calendar=_fixture_calendar())
    assert report.status == "BLOCKED_ENV"
    assert any("SANDBOX_REQUIRED" in item for item in report.blocked_items)


def test_offline_walk_with_fixture_sandbox_proceeds(
        tmp_path, monkeypatch) -> None:
    _creds(monkeypatch)
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    sandbox = DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
    report = run_acceptance(
        minutes=15, state_root=sandbox,
        authorization_record_path=_signed_record(tmp_path),
        force_offhours=True, dry_run=True, calendar=_fixture_calendar())
    assert report.status == "DEV_READY"
    assert not report.blocked_items


def test_two_session_gate_refuses_real_default_root() -> None:
    with pytest.raises(DevRootError, match="SANDBOX_REQUIRED"):
        run_two_session_gate(_real_default_root())


def test_adapter_gate_refuses_real_default_root() -> None:
    with pytest.raises(DevRootError, match="SANDBOX_REQUIRED"):
        run_adapter_gate(_real_default_root())


def test_production_runtime_keeps_the_default_root() -> None:
    """The refusal is scoped to OFFLINE simulated-session walks: the
    production runtime is the legitimate owner of the dev-tree default
    root and binds it unchanged (this binding happens at every real
    launch)."""
    root = _real_default_root()
    assert root.is_default_root()
    assert root.isolation_fixture is False


def test_fixture_roots_are_not_the_default_root(tmp_path,
                                                monkeypatch) -> None:
    """A fixture sandbox is NOT the default root even though its layout
    mirrors it — the fixture mark (isolation_fixture=True) is what
    proves the sandbox, so fixture-relative defaults keep working in
    tests."""
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    sandbox = DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
    assert sandbox.is_default_root()          # layout mirror
    assert sandbox.isolation_fixture is True  # ...but carries the proof mark
