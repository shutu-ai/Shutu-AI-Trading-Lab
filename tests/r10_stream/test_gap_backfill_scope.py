"""Backfill symbol scope (R11 2026-12-10, directive A2): the gap
backfill script may only repair symbols inside the SIGNED stream
authorization record on disk (Batch-1 SPY/QQQ + Batch-2 18 ETFs).
Validation is fail-closed: a symbol outside the record, or a missing /
malformed record, refuses the run before any wire intent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_r10_gap_backfill import (
    BackfillScopeRefused,
    _bars_path_pattern,
    authorized_symbols_or_refuse,
)

_BATCH2_RECORD = {
    "schema": "auth_a_rt_batch2_record_v1",
    "batch": 2,
    "scope": {
        "existing": ["SPY", "QQQ"],
        "added": ["XLK", "GLD"],
        "feed": "iex",
        "timeframe": "1Min",
        "start": "2026-12-09",
        "end": "2027-03-08",
    },
}


def _record(root: Path, doc: object | None) -> Path:
    auth_dir = root / "auth"
    auth_dir.mkdir(parents=True, exist_ok=True)
    path = auth_dir / "stream_auth_a_rt_batch2_record.json"
    if doc is not None:
        path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_symbols_inside_signed_scope_pass(tmp_path: Path) -> None:
    record = _record(tmp_path, _BATCH2_RECORD)
    got = authorized_symbols_or_refuse(["SPY", "GLD", "XLK"], record)
    assert got == ["SPY", "GLD", "XLK"]


def test_symbol_outside_signed_scope_refused(tmp_path: Path) -> None:
    record = _record(tmp_path, _BATCH2_RECORD)
    with pytest.raises(BackfillScopeRefused) as excinfo:
        authorized_symbols_or_refuse(["SPY", "AAPL"], record)
    assert "AAPL" in str(excinfo.value)


def test_missing_record_refused_fail_closed(tmp_path: Path) -> None:
    record = tmp_path / "auth" / "stream_auth_a_rt_batch2_record.json"
    with pytest.raises(BackfillScopeRefused):
        authorized_symbols_or_refuse(["SPY"], record)


def test_malformed_record_refused_fail_closed(tmp_path: Path) -> None:
    record = _record(tmp_path, {"schema": "auth_a_rt_batch2_record_v1"})
    with pytest.raises(BackfillScopeRefused):
        authorized_symbols_or_refuse(["SPY"], record)


def test_duplicate_symbols_deduplicated(tmp_path: Path) -> None:
    record = _record(tmp_path, _BATCH2_RECORD)
    got = authorized_symbols_or_refuse(["QQQ", "QQQ", "XLK"], record)
    assert got == ["QQQ", "XLK"]


def test_transport_pattern_derived_from_validated_symbols() -> None:
    """The wire-guard path pattern must cover exactly the validated
    symbol set — the signed record is the single source of truth, not a
    hardcoded Batch-1 regex (found live 12-10: XLK bars refused because
    the pattern still said SPY|QQQ)."""
    import re
    pattern = re.compile(_bars_path_pattern(("SPY", "QQQ", "XLK")))
    assert pattern.match("/v2/stocks/XLK/bars")
    assert pattern.match("/v2/stocks/SPY/bars")
    assert not pattern.match("/v2/stocks/AAPL/bars")
    assert not pattern.match("/v2/stocks/XLK/trades")
