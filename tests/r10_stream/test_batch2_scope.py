"""AUTH-A-RT Batch-2 scope: the signed 18-ETF watch-pool expansion.

Batch-1 (attested 2026-12-08): SPY, QQQ.
Batch-2 (operator-signed 2026-12-09T15:02:26Z, record
``stream_auth_a_rt_batch2_record.json``): 18 sector/asset-class ETFs on
the SAME WS connection — feed iex, 1Min, ceiling 30 subscriptions,
validity 2026-12-09 → 2027-03-08. Separation statement: the watch pool
is RESEARCH-ONLY; it never enters the trading pool (PAPER_WRITE=
NOT_AUTHORIZED, LIVE_TRADING=PROHIBITED).

Layering pinned here:
- the record parser accepts any DISTINCT subset of the signed stream
  universe (batch-1's 2-symbol record keeps parsing);
- the H1 historical binding keeps its FROZEN exact-universe/window
  contract and refuses a Batch-2 scope (layer separation);
- the adapter refuses anything outside the signed universe or above the
  30-subscription ceiling, fail-closed.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
    AlpacaDataStreamAdapter,
    _MAX_STREAM_SUBSCRIPTIONS,
    STREAM_SYMBOL_UNIVERSE,
)
from apps.market_gateway.collection_session import (
    AUTHORIZED_UNIVERSE,
    STREAM_SYMBOL_UNIVERSE as RECORD_UNIVERSE,
    parse_authorization_record,
    parse_stream_authorization_record,
)

BASE = dt.datetime(2026, 12, 9, 15, 0, 0, tzinfo=dt.timezone.utc)

#: the 18 added symbols EXACTLY as the signed Batch-2 record lists them
BATCH2_ADDED = (
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLB", "XLU",
    "XLRE", "GLD", "TLT", "HYG", "DBC", "UUP", "IWM", "EFA", "EEM",
)


def _batch2_record_payload() -> dict:
    return {
        "schema": "auth_a_rt_batch2_record_v1",
        "batch": 2,
        "approved_by": "运营者",
        "approved_at_utc": "2026-12-09T15:02:26.901115+00:00",
        "scope": {
            "existing": ["SPY", "QQQ"],
            "added": list(BATCH2_ADDED),
            "feed": "iex",
            "timeframe": "1Min",
            "start": "2026-12-09",
            "end": "2027-03-08",
            "subscription_total": 20,
            "limit": 30,
            "note": "与 Batch 1 同 WS 连接的订阅扩展，不新开连接",
        },
        "separation": "观察池仅研究用途；永不进入交易池/订单权限",
        "activation": "符号扩展实现落地并经独立重启后生效；在此之前 DEV_READY",
    }


def test_signed_universe_is_the_twenty_symbols() -> None:
    assert len(STREAM_SYMBOL_UNIVERSE) == 20
    assert {"SPY", "QQQ"} <= STREAM_SYMBOL_UNIVERSE
    assert set(BATCH2_ADDED) <= STREAM_SYMBOL_UNIVERSE


def test_batch2_record_parses_with_twenty_symbols(tmp_path: Path) -> None:
    record = parse_stream_authorization_record(_batch2_record_payload())
    assert len(record.license.scope.symbols) == 20
    assert set(record.license.scope.symbols) == (
        {"SPY", "QQQ"} | set(BATCH2_ADDED))
    # the operator's approval facts carry over verbatim
    assert "Batch-2" in record.license.authorization_ref
    assert record.license.attested_at == "2026-12-09"
    # the ceiling is the code-pinned constant, never the echoed total
    assert len(record.license.scope.symbols) <= 30


def test_batch2_record_refuses_missing_approval_facts() -> None:
    payload = _batch2_record_payload()
    payload["approved_by"] = ""
    with pytest.raises(Exception, match="AUTHORIZATION_RECORD_INVALID"):
        parse_stream_authorization_record(payload)


def test_batch1_record_still_parses_two_symbols() -> None:
    record = parse_authorization_record({
        "authorization_ref": "AUTH-A-RT-B1",
        "attested_by": "owner",
        "attested_at": "2026-12-08",
        "calendar_license_note": "batch-1 stream authorization",
        "scope": {"start": "2026-12-08", "end": "2027-03-08",
                  "symbols": ["SPY", "QQQ"], "feed": "iex",
                  "timeframe": "1Min"},
    })
    assert record.license.scope.symbols == ("SPY", "QQQ")


def test_record_refuses_symbol_outside_signed_universe() -> None:
    payload = _batch2_record_payload()
    payload["scope"] = {
        "start": "2026-12-09", "end": "2027-03-08",
        "symbols": ["SPY", "QQQ", "AAPL"],   # AAPL: never signed
        "feed": "iex", "timeframe": "1Min",
    }
    with pytest.raises(Exception, match="AUTHORIZATION_RECORD_INVALID|BAD_SCOPE"):
        parse_authorization_record(payload)


def test_h1_frozen_binding_still_refuses_batch2_scope() -> None:
    """Layer separation: the R10 stream record universe widened, but the
    M3.5 H1 historical contract stays frozen at SPY+QQQ with its own
    window — a Batch-2 record never leaks into it."""
    record = parse_stream_authorization_record(_batch2_record_payload())
    from apps.market_gateway.collection_session import _validate_facts_scope
    with pytest.raises(Exception):
        _validate_facts_scope(record.license.scope, context="h1")
    # and the H1 V0.2 universe constant itself is untouched
    assert AUTHORIZED_UNIVERSE == frozenset({"SPY", "QQQ"})
    assert RECORD_UNIVERSE == STREAM_SYMBOL_UNIVERSE


def test_adapter_accepts_batch2_scope_over_record(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    from trading_lab.data.dev_root import DevStateRoot
    root = DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
    record = parse_stream_authorization_record(_batch2_record_payload())
    scope = record.license.scope
    auth = AdapterAuthorization(
        record, symbols=tuple(scope.symbols), feed=str(scope.feed),
        valid_from=dt.datetime.combine(scope.start, dt.time.min,
                                       tzinfo=dt.timezone.utc),
        valid_until=dt.datetime.combine(scope.end, dt.time.min,
                                        tzinfo=dt.timezone.utc),
        revoked=False)
    auth.validate(BASE)   # must not raise


def test_adapter_refuses_outside_universe(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    from trading_lab.data.dev_root import DevStateRoot
    root = DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)
    record = parse_stream_authorization_record(_batch2_record_payload())
    scope = record.license.scope
    auth = AdapterAuthorization(
        record, symbols=tuple(scope.symbols), feed=str(scope.feed),
        valid_from=dt.datetime.combine(scope.start, dt.time.min,
                                       tzinfo=dt.timezone.utc),
        valid_until=dt.datetime.combine(scope.end, dt.time.min,
                                        tzinfo=dt.timezone.utc),
        revoked=False)
    with pytest.raises(AdapterRefused, match="SCOPE_VIOLATION"):
        AlpacaDataStreamAdapter(
            auth, root, sdk_stream_factory=lambda: object(),
            symbols=("SPY", "QQQ", "AAPL"),   # AAPL never signed
            _now=lambda: BASE)


def test_subscription_ceiling_thirty() -> None:
    assert _MAX_STREAM_SUBSCRIPTIONS == 30
    assert len(STREAM_SYMBOL_UNIVERSE) <= _MAX_STREAM_SUBSCRIPTIONS
