"""C3 production wiring (R11 wave-2 §2.3): the ``run_business_mvp.py``
daily CLI must expose ``--r10-view-path`` and pass the R10 fused view
into the DailyWorkflow decision inputs — the bridge semantics themselves
are pinned in ``tests/business/test_r10_bridge.py`` and
``tests/business/test_daily.py``; THIS file pins the CLI layer:

- a BEARISH high-confidence view reaches a REAL CLI cycle and the veto
  appears in the record (consumption evidence, not just plumbing);
- the same chain without the flag shows no veto (byte-identical chain);
- a MISSING view file degrades honestly (cycle succeeds, no veto, the
  summary discloses the degradation — never a fabricated signal).

Offline: probe snapshots only, MOCK analyzer, zero network, zero LLM.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT, REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.contracts import (  # noqa: E402
    AdjustmentKind,
    MarketBar,
)
from trading_lab.business.snapshot_source import (  # noqa: E402
    ADMISSION_RESTRICTED,
    COLLECTED_STATUS,
    LICENSE_UNVERIFIED,
    MANIFEST_SCHEMA,
    NAMESPACE_MARKER,
    PIT_LEVEL_ASSUMED,
    SOURCE_PROBE,
    TRANSPORT_MODE_PROBE,
)

UTC = dt.timezone.utc
PY = sys.executable

_SUBPROCESS_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def _write_snapshot(root: Path, sessions: list[dt.date]) -> Path:
    """Collector-shaped probe snapshot (same shape as the realops
    harness writer): each bar available at the NEXT session's open."""
    import hashlib
    from decimal import Decimal

    root.mkdir(parents=True, exist_ok=True)
    shown = sessions
    index = {d: i for i, d in enumerate(shown)}
    symbols = {}
    for symbol in ("SPY", "QQQ"):
        directory = root / symbol
        directory.mkdir(exist_ok=True)
        base = Decimal("100") if symbol == "SPY" else Decimal("50")
        rows = []
        for k, d in enumerate(shown):
            nxt = shown[k + 1] if k + 1 < len(shown) \
                else d + dt.timedelta(days=1)
            close = base + Decimal(str(0.4 * index[d])) \
                + Decimal(str(round(3.0 * (1 if index[d] % 7 else -1), 2)))
            rows.append(MarketBar(
                asset_id=symbol,
                ts_event_utc=dt.datetime.combine(d, dt.time(21, 0), tzinfo=UTC),
                ts_available_utc=dt.datetime.combine(nxt, dt.time(14, 30),
                                                     tzinfo=UTC),
                interval="1Day", open=close + Decimal("0.75"),
                high=close + 1, low=close - 1, close=close,
                volume=Decimal("1000000"),
                source=SOURCE_PROBE, adjustment=AdjustmentKind.RAW,
                quality="PIT_ASSUMED_NEXT_OPEN"))
        bars_path = directory / "bars.jsonl"
        bars_path.write_text(
            "\n".join(b.model_dump_json() for b in rows) + "\n",
            encoding="utf-8")
        symbols[symbol] = {
            "row_count": len(rows),
            "bars_sha256": hashlib.sha256(
                bars_path.read_bytes()).hexdigest()}
    manifest = {
        "schema": MANIFEST_SCHEMA, "status": COLLECTED_STATUS,
        "namespace": NAMESPACE_MARKER,
        "window": {"start": shown[0].isoformat(),
                   "end": shown[-1].isoformat()},
        "transport": {"mode": TRANSPORT_MODE_PROBE, "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "NYSE-TEST-v1", "hash": "a" * 64,
                            "hash_frozen": "b" * 64},
        "symbols": symbols,
        "license": {"status": LICENSE_UNVERIFIED},
        "pit": {"level": PIT_LEVEL_ASSUMED,
                "rule": "daily_close_available_next_open"},
        "admission": {"status": ADMISSION_RESTRICTED},
    }
    (root / "collection_manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return root


def _run_cli(snapshot: Path, asof: dt.datetime, state_dir: Path,
             out_dir: Path, *extra: str) -> tuple[int, dict | None, str]:
    proc = subprocess.run(
        [PY, str(REPO_ROOT / "scripts" / "run_business_mvp.py"),
         "--mode", "daily", "--asof", asof.isoformat(),
         "--snapshot-dir", str(snapshot),
         "--state-dir", str(state_dir), "--output-dir", str(out_dir),
         *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=_SUBPROCESS_ENV, cwd=REPO_ROOT, timeout=300)
    summary = None
    summary_path = out_dir / "summary.json"
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    return proc.returncode, summary, proc.stdout + proc.stderr


def _sessions() -> list[dt.date]:
    return [dt.date(2026, 11, 30) + dt.timedelta(days=i)
            for i in range(5)]   # 11-30 .. 12-04 (weekday series)


def _bearish_view(path: Path, locked: dt.datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "assessment_id": "a" * 64,
        "locked_at": locked.isoformat(),
        "asset_impacts": [
            {"asset": "SPY", "direction": "BEARISH", "confidence": 0.9,
             "rationale": "test bearish read", "source_ids": ["fed_press"]},
        ],
    }), encoding="utf-8")
    return path


@pytest.fixture()
def snapshot(tmp_path: Path) -> Path:
    # >= 270 sessions so every cycle has full MA-200 feature supply
    end = dt.date(2026, 12, 4)
    out: list[dt.date] = []
    day = end
    while len(out) < 270:
        if day.weekday() < 5:
            out.append(day)
        day -= dt.timedelta(days=1)
    sessions = list(reversed(out))
    return _write_snapshot(tmp_path / "snap", sessions)


def test_cli_wires_r10_view_into_real_decision(tmp_path, snapshot):
    """A BEARISH fused view reaches the REAL CLI decision chain and
    ACTUALLY CHANGES the decision: the equity strategy the plain chain
    chooses is veto-blocked and the wired chain falls back to the cash
    baseline at the same session, with the assessment visible in the
    regime labels — the directive's strongest consumption level
    ("AI participation changed the decision"), not just plumbing."""
    # locked 1h before the 12-03 open: the 24h validity window covers
    # exactly that cycle — plain chain chooses ma_cross_trend there
    view = _bearish_view(tmp_path / "r10" / "assessment_latest.json",
                         locked=dt.datetime(2026, 12, 3, 13, 30, tzinfo=UTC))

    asofs = [dt.datetime.combine(d, dt.time(14, 30), tzinfo=UTC)
             for d in _sessions()]
    live_index = 3   # 2026-12-03
    wired_recs = []
    plain_recs = []
    for k, asof in enumerate(asofs):
        rc_wired, sum_wired, out_wired = _run_cli(
            snapshot, asof, tmp_path / "state_wired",
            tmp_path / "out_wired" / str(k),
            "--r10-view-path", str(view))
        assert rc_wired == 0, out_wired
        rc_plain, sum_plain, out_plain = _run_cli(
            snapshot, asof, tmp_path / "state_plain",
            tmp_path / "out_plain" / str(k))
        assert rc_plain == 0, out_plain
        wired_recs.append(sum_wired["record"])
        plain_recs.append(sum_plain["record"])

    for folder, status in (("out_wired", "ACCEPTED"), ("out_plain", "NOT_CONFIGURED")):
        html = tmp_path / folder / str(live_index) / "report.html"
        assert f"<td>{status}</td>" in html.read_text(encoding="utf-8")
    live = wired_recs[live_index]
    receipt = live["r10_receipt"]
    assert receipt["cycle_id"] == live["cycle_id"]
    assert receipt["decision_asof"] == live["asof_utc"]
    assert receipt["decision_hash"]
    assert receipt["status"] == "ACCEPTED"
    assert receipt["assessment_id"] == "a" * 64
    assert receipt["locked_at"] == "2026-12-03T13:30:00+00:00"
    assert receipt["impacts"] == [{
        "assessment_id": "a" * 64 + "-SPY", "asset": "SPY",
        "direction": "BEARISH", "confidence": 0.9}]
    assert "fed_press" not in json.dumps(receipt)
    assert plain_recs[live_index]["r10_receipt"]["status"] == "NOT_CONFIGURED"
    assert wired_recs[0]["r10_receipt"]["status"] == "FUTURE"
    assert wired_recs[4]["r10_receipt"]["status"] == "EXPIRED"
    assert plain_recs[live_index]["chosen_strategy"] == "ma_cross_trend", \
        "precondition: the plain chain proposes equity at the live session"
    assert wired_recs[live_index]["chosen_strategy"] == "cash_baseline", \
        "the bridged BEARISH view veto-blocks equity and the decision " \
        "falls back to cash — AI participation changed the decision"
    assert sum_wired.get("r10_view", {}).get("status") == "WIRED", \
        "the summary discloses the wired R10 view"


def test_cli_missing_view_degrades_honestly(tmp_path, snapshot):
    """A missing view file bridges NOTHING: the cycle succeeds with no
    veto and the summary discloses the degraded R10 input."""
    asof = dt.datetime(2026, 12, 4, 14, 30, tzinfo=UTC)
    missing = tmp_path / "r10" / "not_there.json"
    rc, summary, out = _run_cli(
        snapshot, asof, tmp_path / "state", tmp_path / "out",
        "--r10-view-path", str(missing))
    assert rc == 0, out
    assert "INFO_VETO" not in json.dumps(summary["record"])
    assert summary["r10_view"]["status"] == "FILE_MISSING_DEGRADED"
    assert summary["record"]["r10_receipt"]["status"] == "MISSING"


def test_no_input_equivalence_and_replay(tmp_path, snapshot):
    asof = dt.datetime(2026, 12, 4, 14, 30, tzinfo=UTC)
    view = _bearish_view(tmp_path / "r10" / "assessment_latest.json",
                         asof - dt.timedelta(hours=24))
    def run(name, out, *args):
        rc, summary, log = _run_cli(snapshot, asof, tmp_path / name,
                                    tmp_path / out, *args)
        assert rc == 0, log
        return summary["record"]

    args = ("--r10-view-path", str(view))
    expired = run("wired", "first", *args)
    plain = run("plain", "second")
    doc = json.loads(view.read_text("utf-8"))
    doc["locked_at"] = asof.isoformat()
    view.write_text(json.dumps(doc), encoding="utf-8")
    assert run("wired", "replayed", *args) == expired
    doc["asset_impacts"][0].update(direction="NEUTRAL", confidence=0)
    view.write_text(json.dumps(doc), encoding="utf-8")
    zero = run("zero", "third", *args)
    receipts = [r.pop("r10_receipt") for r in (expired, plain, zero)]
    assert [r["status"] for r in receipts] == [
        "EXPIRED", "NOT_CONFIGURED", "ZERO_VOTES"]
    assert len({r["decision_hash"] for r in receipts}) == 1
    assert expired == plain == zero
