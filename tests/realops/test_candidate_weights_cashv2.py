"""R6 candidate weights under the Cash V2 caliber (2026-12-13 directive §3):

- the candidate derivation runs the SAME causal inverse-vol replay over
  the SAME library-strategy streams (now ResearchEngine Cash V2) but
  writes a CANDIDATE document — production ``versions.json`` is only ever
  READ (hash must be unchanged) and promotion stays behind the operator
  sign-off gate;
- no LLM, no production blending, no challenger-state writes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from trading_lab.business.snapshot_source import (
    ADMISSION_RESTRICTED, COLLECTED_STATUS, LICENSE_UNVERIFIED,
    MANIFEST_SCHEMA, NAMESPACE_MARKER, PIT_LEVEL_ASSUMED, SOURCE_PROBE,
    TRANSPORT_MODE_PROBE)
from trading_lab.contracts import AdjustmentKind, MarketBar
from trading_lab.strategy_learning.daily_loop import strategy_daily_returns

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from derive_candidate_weights_cashv2 import build_candidate_doc, main  # noqa: E402

UTC = dt.timezone.utc
SESSION_DATES = [dt.date(2024, 1, d) for d in (2, 3, 4, 5, 8, 9, 10, 11,
                                               12, 15, 16, 17)]
SPY_CLOSES = [Decimal(c) for c in
              ("100.00", "101.00", "102.00", "103.00", "104.00", "105.00",
               "106.00", "107.00", "104.00", "101.00", "98.00", "95.00")]


def _bar(symbol: str, index: int, close: Decimal) -> MarketBar:
    session_date = SESSION_DATES[index - 1]
    return MarketBar(
        asset_id=symbol,
        ts_event_utc=dt.datetime.combine(session_date, dt.time(21, 0),
                                         tzinfo=UTC),
        ts_available_utc=dt.datetime.combine(
            session_date + dt.timedelta(days=1), dt.time(13, 30),
            tzinfo=UTC),
        interval="1Day", open=close, high=close + Decimal("1.00"),
        low=close - Decimal("1.00"), close=close,
        volume=Decimal("1000000"), source=SOURCE_PROBE,
        adjustment=AdjustmentKind.RAW,
        quality="PIT_ASSUMED_NEXT_OPEN",
    )


def _write_snapshot(root: Path) -> Path:
    specs = {
        "SPY": [_bar("SPY", i, c) for i, c in enumerate(SPY_CLOSES, 1)],
        "QQQ": [_bar("QQQ", i, Decimal("2%02d.00" % i))
                for i in range(1, len(SESSION_DATES) + 1)],
    }
    root.mkdir(parents=True, exist_ok=True)
    all_dates = [b.ts_event_utc.date() for bars in specs.values()
                 for b in bars]
    symbols: dict[str, object] = {}
    for symbol, bars in specs.items():
        directory = root / symbol
        directory.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
        bars_path = directory / "bars.jsonl"
        bars_path.write_text(payload, encoding="utf-8")
        symbols[symbol] = {"row_count": len(bars),
                           "bars_sha256": hashlib.sha256(
                               bars_path.read_bytes()).hexdigest()}
    manifest: dict[str, object] = {
        "schema": MANIFEST_SCHEMA, "status": COLLECTED_STATUS,
        "namespace": NAMESPACE_MARKER,
        "window": {"start": min(all_dates).isoformat(),
                   "end": max(all_dates).isoformat()},
        "transport": {"mode": TRANSPORT_MODE_PROBE, "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "NYSE-2017-2025-TEST-v1",
                            "hash": "a" * 64, "hash_frozen": "b" * 64},
        "symbols": symbols,
        "license": {"status": LICENSE_UNVERIFIED},
        "pit": {"level": PIT_LEVEL_ASSUMED,
                "rule": "daily_close_available_next_open"},
        "admission": {"status": ADMISSION_RESTRICTED},
    }
    (root / "collection_manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return root


class TestBuildCandidateDoc:
    def test_schema_basis_and_promotion_gate(self):
        replay = {"version_count": 3, "versions": [{"version": "abc"}],
                  "verdict": "INCREMENT"}
        doc = build_candidate_doc(
            replay_result=replay, train_end=dt.date(2026, 11, 27),
            basis_contract_sha="c" * 64,
            production_last_version="496489236af3a3eb",
            production_file_sha="d" * 64)
        assert doc["schema"] == "learning_versions_v1"
        assert doc["status"] == "CANDIDATE_NOT_IN_PRODUCTION"
        assert doc["basis"] == "engine_default_cost_cash_v2"
        assert doc["learning_method"] == "inverse_vol_weights"
        assert doc["train_end"] == "2026-11-27"
        assert doc["production_reference"]["last_version"] == \
            "496489236af3a3eb"
        assert doc["production_reference"]["file_sha256_at_read"] == "d" * 64
        assert "PROHIBITED" in doc["promotion"]
        assert doc["replay"]["version_count"] == 3


class TestMainReadOnlyProduction:
    def test_derivation_writes_candidate_only(self, tmp_path):
        snapshot = _write_snapshot(tmp_path / "snapshot")
        prod = tmp_path / "versions.json"
        prod_payload = json.dumps({"last_version": "496489236af3a3eb",
                                   "versions": []})
        prod.write_text(prod_payload, encoding="utf-8")
        prod_sha = hashlib.sha256(prod.read_bytes()).hexdigest()
        out_dir = tmp_path / "out"
        rc = main(["--snapshot-dir", str(snapshot),
                   "--output-dir", str(out_dir),
                   "--production-versions", str(prod)])
        assert rc == 0
        assert hashlib.sha256(prod.read_bytes()).hexdigest() == prod_sha, \
            "production versions.json must be byte-identical (READ ONLY)"
        candidates = list(out_dir.glob("versions_candidate_cashv2_*.json"))
        assert len(candidates) == 1
        doc = json.loads(candidates[0].read_text(encoding="utf-8"))
        assert doc["status"] == "CANDIDATE_NOT_IN_PRODUCTION"
        assert doc["basis"] == "engine_default_cost_cash_v2"
        assert doc["production_reference"]["last_version"] == \
            "496489236af3a3eb"
        # a 12-session window cannot reach the preregistered 60-day
        # trailing window — zero versions is the honest result
        assert doc["replay"]["version_count"] == 0
        assert doc["replay"]["learning_status"] == "LEARNING_NOT_STARTED"
        # streams ran through the unified Cash V2 builder
        streams, _contract, window_end = strategy_daily_returns(
            snapshot, repo_root=REPO)
        assert set(streams) == {"B1_buy_hold_50_50", "long_trend_200",
                                "vol_target_10"}
        assert window_end == dt.date(2024, 1, 17)
