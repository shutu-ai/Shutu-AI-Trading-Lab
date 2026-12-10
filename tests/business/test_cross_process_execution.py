"""Cross-process execution continuity (R11 wave-2, found live 12-10).

The production daily chain runs ONE subprocess per session: each cycle
re-opens the persistent account from ``daily_state.json``. The runner's
``export_state`` persisted ``intent_seq`` and ``session_index`` (so
intent ids never collide with the persisted OMS journal) but NOT the
FAKE BROKER's event counter — a resumed process re-minted
``EVT-1-FILL``/``EVT-2-FILL``, the durable OMS journal (correctly)
refused the duplicate fill events, and the drain crashed with
``OMS refused fill`` the SECOND night that filled. Production had never
filled before 12-10 (fill_log empty), so the defect was latent: the
crash would fire exactly once fills span two nightly processes.

Pinned contract: fills that span processes stay collision-free — a
sequence of consecutive-session CLI cycles EXECUTES and DRAINS across
process boundaries with a strictly-growing journal and conservation
intact."""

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
    """Collector-shaped probe snapshot; bars available next open."""
    import hashlib
    from decimal import Decimal

    root.mkdir(parents=True, exist_ok=True)
    index = {d: i for i, d in enumerate(sessions)}
    symbols = {}
    for symbol in ("SPY", "QQQ"):
        directory = root / symbol
        directory.mkdir(exist_ok=True)
        base = Decimal("100") if symbol == "SPY" else Decimal("50")
        rows = []
        for k, d in enumerate(sessions):
            nxt = sessions[k + 1] if k + 1 < len(sessions) \
                else d + dt.timedelta(days=1)
            close = base + Decimal(str(0.4 * index[d])) \
                + Decimal(str(round(3.0 * (1 if index[d] % 7 else -1), 2)))
            rows.append(MarketBar(
                asset_id=symbol,
                ts_event_utc=dt.datetime.combine(d, dt.time(21, 0),
                                                 tzinfo=UTC),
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
        "window": {"start": sessions[0].isoformat(),
                   "end": sessions[-1].isoformat()},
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
             out_dir: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [PY, str(REPO_ROOT / "scripts" / "run_business_mvp.py"),
         "--mode", "daily", "--asof", asof.isoformat(),
         "--snapshot-dir", str(snapshot),
         "--state-dir", str(state_dir), "--output-dir", str(out_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=_SUBPROCESS_ENV, cwd=REPO_ROOT, timeout=300)
    return proc.returncode, proc.stdout + proc.stderr


def test_fills_spanning_processes_never_collide(tmp_path):
    """Three consecutive sessions in THREE separate processes: session 2
    drains session 1's pending into the account's FIRST fills; session 3
    drains again — the second filling process must not re-mint broker
    event ids the durable journal has already recorded."""
    end = dt.date(2026, 12, 4)
    days: list[dt.date] = []
    day = end
    while len(days) < 270:
        if day.weekday() < 5:
            days.append(day)
        day -= dt.timedelta(days=1)
    sessions = list(reversed(days))
    snapshot = _write_snapshot(tmp_path / "snap", sessions)

    state = tmp_path / "state"
    total_fills = 0
    for k, session in enumerate(sessions[-3:]):
        asof = dt.datetime.combine(session, dt.time(14, 30), tzinfo=UTC)
        rc, out = _run_cli(snapshot, asof, state, tmp_path / f"out{k}")
        assert rc == 0, f"cycle {k} ({session}) failed:\n{out[-800:]}"
        state_doc = json.loads(
            (state / "daily_state.json").read_text(encoding="utf-8"))
        fills = state_doc["exec"]["fill_log"]
        if k >= 1:
            # cycle 0 only DECIDES; cycles 1.. drain the prior pending
            # into fills — the journal must strictly grow
            assert len(fills) > total_fills, \
                f"cycle {k} must FILL (journal grew): {len(fills)} vs " \
                f"{total_fills}"
        total_fills = len(fills)

    state_doc = json.loads(
        (state / "daily_state.json").read_text(encoding="utf-8"))
    assert len(state_doc["exec"]["fill_log"]) >= 2, \
        "both drain cycles produced fills (per-cycle growth asserted above)"
    # the ledger's own conservation was checked at each cycle's close
    # (a broken account HALTs the next cycle before anything runs).


def test_prefill_state_without_broker_seq_refuses_to_guess(tmp_path):
    """Review M-1: a PRE-FIX state file that already carried fills must
    refuse to resume (the counter is unknowable; a guessed 0 re-mints
    EVT ids the durable journal refuses and wedges the book on every
    retry) — a loud operator decision beats a silent wedge."""
    from trading_lab.business.config import load_config

    end = dt.date(2026, 12, 4)
    days: list[dt.date] = []
    day = end
    while len(days) < 270:
        if day.weekday() < 5:
            days.append(day)
        day -= dt.timedelta(days=1)
    sessions = list(reversed(days))
    snapshot = _write_snapshot(tmp_path / "snap", sessions)
    config = load_config(REPO_ROOT / "configs" / "business_mvp_demo.yaml")
    state = tmp_path / "state"

    from trading_lab.business.daily import DailyWorkflow
    wf = DailyWorkflow.open(config=config, snapshot_dir=snapshot,
                            state_dir=state)
    wf.close()
    state_file = state / "daily_state.json"
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    # a CONSISTENT pre-fix fill: conservation + positions + outcome count
    # all reconcile, so the failure lands exactly on the counter guard
    from decimal import Decimal
    from trading_lab.business.mockexec import MOCK_COMMISSION_PER_FILL
    raw["exec"]["fill_log"] = [{"side": "buy", "notional": "1.00",
                                "symbol": "SPY", "qty": "1"}]
    cash = Decimal(str(raw["exec"]["cash"])) - Decimal("1.00") \
        - Decimal(str(MOCK_COMMISSION_PER_FILL))
    raw["exec"]["cash"] = str(cash)
    raw["exec"]["positions"] = {"SPY": "1"}
    raw["completed_cycles"] = [{"execution": [
        {"outcomes": [{"state": "FILLED"}]}]}]
    raw["exec"].pop("broker_event_seq", None)
    state_file.write_text(json.dumps(raw, sort_keys=True),
                          encoding="utf-8")

    with pytest.raises(RuntimeError, match="broker_event_seq"):
        DailyWorkflow.open(config=config, snapshot_dir=snapshot,
                           state_dir=state)
