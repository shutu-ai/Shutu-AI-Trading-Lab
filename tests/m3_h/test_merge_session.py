"""Minimal real-data merge entry (task REAL-OPERATION-FIRST-RUN-20261128-R1
B线): historical base snapshot + incremental current-window updates ->
one merged ``historical_research`` namespace the existing pipeline can
consume, with per-symbol session dedup, conflict refusal and gap
disclosure. NO NETWORK anywhere: every fixture is a hand-built
probe/live namespace whose bytes match the collector's layout
(``collection_manifest.json`` + ``SYM/bars.jsonl``), so the same loader
(``load_historical_snapshot``) validates fixtures and merge outputs.

Pinned contracts:

- happy path: base + disjoint update merge into a clean output; the
  merged namespace loads, row counts add up, session dates are the
  union, the manifest carries merged window/calendar/license/pit facts
  and full input provenance;
- identical duplicate sessions dedupe (counted, never silently
  duplicated); differing rows on the same session refuse with
  ``MERGE_CONFLICT`` and write NOTHING;
- probe and live transports never merge (cross-protocol contamination
  is refused, matching the feed session rule);
- symbol sets must match; a dirty target refuses; a tampered input
  (hash mismatch) refuses before anything is written;
- ``restricted_research_permitted`` intersects (true+false -> false);
- the merged output feeds ``build_snapshot_view`` unchanged, with
  admission truth recomputed by the loader (probe stays EXPLORATORY —
  a merge never upgrades evidence);
- deterministic bytes: same inputs -> byte-identical manifests.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.business.merge_session import (  # noqa: E402
    MERGE_REPORT_NAME,
    MERGE_TOOL_VERSION,
    MergeRefused,
    run_merge,
)
from trading_lab.business.data_source import build_snapshot_view  # noqa: E402
from trading_lab.business.snapshot_source import (  # noqa: E402
    MANIFEST_SCHEMA,
    SNAPSHOT_MANIFEST_NAME,
    load_historical_snapshot,
)
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
from trading_lab.security.canonical import canonical_json_bytes  # noqa: E402

UTC = dt.timezone.utc
CALENDAR_CONFIG = REPO_ROOT / "configs" / "current_calendar.yaml"


# ---------------------------------------------------------------------------
# fixture builders (collector-layout namespaces, zero network)
# ---------------------------------------------------------------------------


def _bar(symbol: str, session: dt.date, close: Decimal,
         source: str = "FAKE_TRANSPORT") -> MarketBar:
    """One daily bar: event = 16:00 ET close, available = next 09:30 ET
    (test-level next-open; internal validity is what matters here)."""
    event = dt.datetime(session.year, session.month, session.day,
                        21, 0, tzinfo=UTC)
    avail = event + dt.timedelta(hours=17, minutes=30)
    return MarketBar(
        asset_id=symbol, ts_event_utc=event, ts_available_utc=avail,
        interval="1Day",
        open=close - Decimal("1.00"), high=close + Decimal("0.50"),
        low=close - Decimal("1.50"), close=close,
        volume=Decimal("100000"), source=source,
        adjustment=AdjustmentKind.RAW, quality="PIT_ASSUMED_NEXT_OPEN",
    )


def _write_namespace(
    root: Path,
    *,
    symbols: dict[str, list[MarketBar]],
    transport_mode: str = "probe",
    transport_label: str = "FAKE_TRANSPORT",
    license_status: str = "LICENSE_UNVERIFIED",
    pit_level: str = "ASSUMED",
    admission_status: str = "NOT_RESEARCH_ADMITTED",
    restricted: bool = False,
    calendar_version: str = "nyse-2026-current-operator-v1",
    window: tuple[dt.date, dt.date] | None = None,
    manifest_name: str = SNAPSHOT_MANIFEST_NAME,
) -> Path:
    """Write one collector-layout namespace under ``root`` and return it."""
    ns = root / "historical_research"
    ns.mkdir(parents=True, exist_ok=True)
    sessions = sorted({b.ts_event_utc.astimezone(UTC).date()
                       for bars in symbols.values() for b in bars})
    if window is None:
        window = (min(sessions), max(sessions))
    manifest: dict[str, object] = {
        "schema": MANIFEST_SCHEMA,
        "status": "COLLECTED",
        "namespace": "historical_research",
        "window": {"start": window[0].isoformat(),
                   "end": window[1].isoformat()},
        "transport": {"mode": transport_mode, "label": transport_label,
                      "real_network_used": transport_mode == "live"},
        "calendar_supply": {"version": calendar_version, "hash": None,
                            "hash_frozen": None},
        "license": {"status": license_status},
        "pit": {"level": pit_level,
                "rule": "daily_close_available_next_open"},
        "admission": {"status": admission_status},
        "restricted_research_permitted": restricted,
        "symbols": {},
    }
    for symbol, bars in symbols.items():
        text = "".join(b.model_dump_json() + "\n" for b in bars)
        raw = text.encode("utf-8")
        sym_dir = ns / symbol
        sym_dir.mkdir(parents=True, exist_ok=True)
        (sym_dir / "bars.jsonl").write_bytes(raw)
        manifest["symbols"][symbol] = {
            "row_count": len(bars),
            "bars_sha256": hashlib.sha256(raw).hexdigest(),
        }
    (ns / manifest_name).write_bytes(canonical_json_bytes(manifest))
    return ns


@pytest.fixture()
def jan_base(tmp_path: Path) -> Path:
    """Probe base: SPY+QQQ on 2026-01-02 and 2026-01-05."""
    sessions = [dt.date(2026, 1, 2), dt.date(2026, 1, 5)]
    return _write_namespace(
        tmp_path / "base",
        symbols={s: [_bar(s, d, Decimal("600") + Decimal(d.day))
                     for d in sessions] for s in ("SPY", "QQQ")},
    )


@pytest.fixture()
def jan_update(tmp_path: Path) -> Path:
    """Probe update: SPY+QQQ on 2026-01-06 (disjoint from the base)."""
    sessions = [dt.date(2026, 1, 6)]
    return _write_namespace(
        tmp_path / "update",
        symbols={s: [_bar(s, d, Decimal("610") + Decimal(d.day))
                     for d in sessions] for s in ("SPY", "QQQ")},
        transport_label="FAKE_TRANSPORT_INCREMENTAL",
    )


# ---------------------------------------------------------------------------
# happy path / dedup / determinism
# ---------------------------------------------------------------------------


class TestMergeHappyPath:
    def test_disjoint_windows_merge_and_reload(self, tmp_path, jan_base,
                                               jan_update) -> None:
        out = tmp_path / "merged"
        outcome = run_merge(base=jan_base, updates=[jan_update],
                            output_dir=out, calendar_config=CALENDAR_CONFIG)
        assert outcome.output_dir == out
        bundle = load_historical_snapshot(out)
        assert bundle.session_dates == (
            dt.date(2026, 1, 2), dt.date(2026, 1, 5), dt.date(2026, 1, 6))
        for symbol, rows in bundle.bars.items():
            assert len(rows) == 3
        summary = bundle.manifest_summary
        assert summary["window"] == {"start": "2026-01-02",
                                     "end": "2026-01-06"}
        assert summary["transport"]["mode"] == "probe"
        assert summary["research_admitted"] is False          # never upgraded
        assert summary["symbols_declared"] == ["QQQ", "SPY"]
        report = json.loads((out / MERGE_REPORT_NAME).read_text("utf-8"))
        assert report["tool"] == MERGE_TOOL_VERSION
        assert report["conflicts"] == []
        assert all(sym["dedup_sessions"] == 0
                   for sym in report["per_symbol"].values())

    def test_identical_overlapping_sessions_dedupe(self, tmp_path,
                                                   jan_base) -> None:
        # update re-carries 2026-01-05 with byte-identical rows
        overlap = _write_namespace(
            tmp_path / "overlap",
            symbols={s: [_bar(s, dt.date(2026, 1, 5),
                              Decimal("600") + Decimal(5))] for s in ("SPY", "QQQ")},
            transport_label="FAKE_TRANSPORT_INCREMENTAL",
        )
        out = tmp_path / "merged"
        run_merge(base=jan_base, updates=[overlap], output_dir=out,
                  calendar_config=CALENDAR_CONFIG)
        bundle = load_historical_snapshot(out)
        for symbol, rows in bundle.bars.items():
            assert len(rows) == 2                     # deduped, not doubled
        report = json.loads((out / MERGE_REPORT_NAME).read_text("utf-8"))
        for symbol, stats in report["per_symbol"].items():
            assert stats["dedup_sessions"] == 1

    def test_manifest_bytes_deterministic_for_same_inputs(
            self, tmp_path, jan_base, jan_update) -> None:
        out_a, out_b = tmp_path / "a", tmp_path / "b"
        run_merge(base=jan_base, updates=[jan_update], output_dir=out_a)
        run_merge(base=jan_base, updates=[jan_update], output_dir=out_b)
        ma = (out_a / SNAPSHOT_MANIFEST_NAME).read_bytes()
        mb = (out_b / SNAPSHOT_MANIFEST_NAME).read_bytes()
        assert ma == mb


# ---------------------------------------------------------------------------
# refusals (fail closed, nothing written)
# ---------------------------------------------------------------------------


class TestMergeRefusals:
    def test_conflicting_session_refuses_and_writes_nothing(
            self, tmp_path, jan_base) -> None:
        conflict = _write_namespace(
            tmp_path / "conflict",
            symbols={s: [_bar(s, dt.date(2026, 1, 5),
                              Decimal("999.99"))] for s in ("SPY", "QQQ")},
            transport_label="FAKE_TRANSPORT_INCREMENTAL",
        )
        out = tmp_path / "merged"
        with pytest.raises(MergeRefused) as exc:
            run_merge(base=jan_base, updates=[conflict], output_dir=out)
        assert exc.value.reason == "MERGE_CONFLICT"
        assert "2026-01-05" in exc.value.detail
        assert not out.exists()

    def test_probe_and_live_never_merge(self, tmp_path, jan_base) -> None:
        live = _write_namespace(
            tmp_path / "live",
            symbols={s: [_bar(s, dt.date(2026, 1, 6), Decimal("610"),
                              source="alpaca_iex")] for s in ("SPY", "QQQ")},
            transport_mode="live", transport_label="alpaca_iex-live",
            license_status="LICENSE_VERIFIED_PER_OPERATOR_ATTESTATION",
        )
        with pytest.raises(MergeRefused) as exc:
            run_merge(base=jan_base, updates=[live],
                      output_dir=tmp_path / "merged")
        assert exc.value.reason == "CROSS_TRANSPORT_MERGE_REFUSED"

    def test_symbol_set_mismatch_refused(self, tmp_path, jan_base) -> None:
        spy_only = _write_namespace(
            tmp_path / "spy_only",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 6), Decimal("610"))]},
            transport_label="FAKE_TRANSPORT_INCREMENTAL",
        )
        with pytest.raises(MergeRefused) as exc:
            run_merge(base=jan_base, updates=[spy_only],
                      output_dir=tmp_path / "merged")
        assert exc.value.reason == "SYMBOL_SET_MISMATCH"

    def test_dirty_target_refused(self, tmp_path, jan_base, jan_update) -> None:
        out = tmp_path / "merged"
        out.mkdir()
        (out / "stale.txt").write_text("junk", encoding="utf-8")
        with pytest.raises(MergeRefused) as exc:
            run_merge(base=jan_base, updates=[jan_update], output_dir=out)
        assert exc.value.reason == "MERGE_TARGET_NOT_CLEAN"

    def test_tampered_input_refused(self, tmp_path, jan_base,
                                    jan_update) -> None:
        bars = jan_update / "SPY" / "bars.jsonl"
        raw = bars.read_bytes().replace(b'"volume":"100000"',
                                        b'"volume":"100001"')
        assert raw != bars.read_bytes()
        bars.write_bytes(raw)                     # manifest hash now stale
        with pytest.raises(MergeRefused) as exc:
            run_merge(base=jan_base, updates=[jan_update],
                      output_dir=tmp_path / "merged")
        assert exc.value.reason == "INPUT_INVALID"

    def test_restricted_permission_intersects(self, tmp_path) -> None:
        base = _write_namespace(
            tmp_path / "base",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 2), Decimal("600"))],
                     "QQQ": [_bar("QQQ", dt.date(2026, 1, 2), Decimal("500"))]},
            restricted=True,
        )
        update = _write_namespace(
            tmp_path / "update",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 5), Decimal("605"))],
                     "QQQ": [_bar("QQQ", dt.date(2026, 1, 5), Decimal("505"))]},
            restricted=False,
            transport_label="FAKE_TRANSPORT_INCREMENTAL",
        )
        out = tmp_path / "merged"
        run_merge(base=base, updates=[update], output_dir=out)
        manifest = json.loads(
            (out / SNAPSHOT_MANIFEST_NAME).read_text("utf-8"))
        assert manifest["restricted_research_permitted"] is False

    def test_update_producer_namespace_loads_and_merges(self, tmp_path) -> None:
        """The incremental update entry writes update_manifest.json (same
        schema) and may carry OPERATOR_STATED for the operator-supplied
        calendar license: the loader recognizes the producer alias, the
        status stays in-vocabulary, admission stays blocked, and the
        namespace merges like any other input."""
        from trading_lab.business.snapshot_source import (
            UPDATE_MANIFEST_NAME,
            load_historical_snapshot,
        )

        base = _write_namespace(
            tmp_path / "base",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 2), Decimal("600"))],
                     "QQQ": [_bar("QQQ", dt.date(2026, 1, 2), Decimal("500"))]},
        )
        update = _write_namespace(
            tmp_path / "update",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 5), Decimal("605"))],
                     "QQQ": [_bar("QQQ", dt.date(2026, 1, 5), Decimal("505"))]},
            license_status="OPERATOR_STATED",
            transport_label="FAKE_TRANSPORT_INCREMENTAL",
            manifest_name=UPDATE_MANIFEST_NAME,
        )
        # the real producer tags its own schema — mirror that here
        manifest_path = update / UPDATE_MANIFEST_NAME
        doc = json.loads(manifest_path.read_text("utf-8"))
        doc["schema"] = "update_manifest_v1"
        manifest_path.write_bytes(canonical_json_bytes(doc))
        bundle = load_historical_snapshot(update)
        assert bundle.research_admitted is False          # stated != verified
        assert "LICENSE_NOT_VERIFIED" in bundle.blockers
        out = tmp_path / "merged"
        run_merge(base=base, updates=[update], output_dir=out)
        merged = load_historical_snapshot(out)
        assert len(merged.session_dates) == 2
        assert merged.research_admitted is False
        manifest = json.loads(
            (out / SNAPSHOT_MANIFEST_NAME).read_text("utf-8"))
        # mixed unsigned labels merge to the conservative representative
        assert manifest["license"]["status"] == "LICENSE_UNVERIFIED"


# ---------------------------------------------------------------------------
# disclosure + downstream consumption
# ---------------------------------------------------------------------------


class TestDisclosureAndDownstream:
    def test_gap_disclosed_against_calendar_supply(self, tmp_path) -> None:
        # QQQ misses 2026-01-02: the merged report discloses the gap
        base = _write_namespace(
            tmp_path / "base",
            symbols={"SPY": [_bar("SPY", dt.date(2026, 1, 2), Decimal("600")),
                              _bar("SPY", dt.date(2026, 1, 5), Decimal("601"))],
                     "QQQ": [_bar("QQQ", dt.date(2026, 1, 5), Decimal("501"))]},
        )
        out = tmp_path / "merged"
        run_merge(base=base, updates=[], output_dir=out,
                  calendar_config=CALENDAR_CONFIG)
        report = json.loads((out / MERGE_REPORT_NAME).read_text("utf-8"))
        qqq = report["per_symbol"]["QQQ"]
        assert qqq["missing_sessions_within_calendar_coverage"] == [
            "2026-01-02"]
        spy = report["per_symbol"]["SPY"]
        assert spy["missing_sessions_within_calendar_coverage"] == []

    def test_merged_view_feeds_build_snapshot_view(self, tmp_path, jan_base,
                                                   jan_update) -> None:
        out = tmp_path / "merged"
        run_merge(base=jan_base, updates=[jan_update], output_dir=out)
        view = build_snapshot_view(out)
        assert view.source_mode == "historical"
        assert len(view.session_dates) == 3
        assert view.research_admitted is False
        assert "PROBE_TRANSPORT_SYNTHETIC_ONLY" in view.blockers
        assert view.research_tier == "EXPLORATORY"
