"""Readiness-gate §3/§5 — offline REAL-PATH scenario proofs (Task 2).

The catch-up contract these tests pin:

- a catch-up decision runs at the BOUNDED asof of the target session
  (``scripts/next_trading_day.py --session``), so its information frame
  is the session's own frame: data through the previous session's close
  (next-open availability), late-fetched info events excluded by
  ``max(available, received) <= asof`` — no lookahead, no fabricated
  historical decision content;
- a mid-series backfill cycle (merge done, cycle crashed) is decidable
  natively: asof ET-date <= last snapshot session, the missed session
  gets its own cycle, and the prior pending fills at ITS fill-session
  open (never a later one, never twice);
- data not published => the cycle is CALENDAR_BLOCKED (no invented
  session), never a fabricated forward record;
- re-running a session is an idempotent replay; a corrupted ledger HALTs.

Zero network, zero LLM spend (MOCK analyzer), everything under tmp_path.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT, REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

#: child processes print UTF-8 honesty labels; decode deterministically
#: (this machine's ANSI codepage is GBK — never let text=True guess)
_SUBPROCESS_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}

from trading_lab.business.config import load_config  # noqa: E402
from trading_lab.business.daily import DailyWorkflow  # noqa: E402
from trading_lab.business.information import content_hash_of  # noqa: E402
from trading_lab.business.mockexec import RISK_BUDGET_ID  # noqa: E402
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
from trading_lab.business.types import DecisionOutput  # noqa: E402
from trading_lab.contracts import (  # noqa: E402
    AdjustmentKind,
    AllocationItem,
    MarketBar,
    TargetPortfolio,
)

UTC = dt.timezone.utc
PY = sys.executable


def _weekday_sessions() -> list[dt.date]:
    """NYSE-lookalike weekday series ending Fri 2026-12-04 (>= 270
    sessions so every scenario cycle has full MA-200 feature supply)."""
    end = dt.date(2026, 12, 4)
    out: list[dt.date] = []
    day = end
    while len(out) < 270:
        if day.weekday() < 5:
            out.append(day)
        day -= dt.timedelta(days=1)
    return list(reversed(out))


SESSIONS = _weekday_sessions()
SESSION_INDEX = {d: i for i, d in enumerate(SESSIONS)}


def _close(symbol: str, session: dt.date) -> Decimal:
    i = SESSION_INDEX[session]
    base = Decimal("100") if symbol == "SPY" else Decimal("50")
    return base + Decimal(str(0.4 * i)) + Decimal(str(round(3.0 * (1 if i % 7 else -1), 2)))


def _open_price(symbol: str, session: dt.date) -> Decimal:
    return _close(symbol, session) + Decimal("0.75")


def _write_snapshot(root: Path, *, through: dt.date) -> Path:
    """Collector-shaped probe snapshot with sessions through ``through``;
    each bar available at the NEXT session's 14:30Z (EST December shape;
    the final bar falls back to +1 calendar day)."""
    root.mkdir(parents=True, exist_ok=True)
    shown = [d for d in SESSIONS if d <= through]
    import hashlib
    symbols = {}
    for symbol in ("SPY", "QQQ"):
        directory = root / symbol
        directory.mkdir(exist_ok=True)
        rows = []
        for k, d in enumerate(shown):
            nxt = shown[k + 1] if k + 1 < len(shown) \
                else d + dt.timedelta(days=1)
            close = _close(symbol, d)
            op = _open_price(symbol, d)
            rows.append(MarketBar(
                asset_id=symbol,
                ts_event_utc=dt.datetime.combine(d, dt.time(21, 0), tzinfo=UTC),
                ts_available_utc=dt.datetime.combine(nxt, dt.time(14, 30), tzinfo=UTC),
                interval="1Day", open=op, high=close + 1,
                low=close - 1, close=close, volume=Decimal("1000000"),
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


def _bounded_asof(snapshot: Path, session: str) -> dt.datetime:
    """The REAL helper, run as a subprocess (same call the wrapper makes)."""
    proc = subprocess.run(
        [PY, str(REPO_ROOT / "scripts" / "next_trading_day.py"),
         "--snapshot-dir", str(snapshot),
         "--calendar-config",
         str(REPO_ROOT / "configs" / "current_calendar.yaml"),
         "--session", session],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=_SUBPROCESS_ENV, cwd=REPO_ROOT, timeout=120)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["target_session"] == session
    return dt.datetime.fromisoformat(out["decision_asof_utc"])


def _run_daily(snapshot: Path, asof: dt.datetime, state_dir: Path,
               out_dir: Path, *extra: str) -> tuple[int, str, dict | None]:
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
    return proc.returncode, proc.stdout + proc.stderr, summary


def _events_file(path: Path, *, early_id: str, late_id: str) -> Path:
    """Two well-formed events: one available well before any scenario
    asof, one fetched late (available AND received after a 12-03
    catch-up frame)."""
    def _row(event_id: str, avail: str, recv: str) -> str:
        content = f"{event_id}: synthetic Fed-style release for tests"
        return json.dumps({
            "event_id": event_id, "asset": "MACRO", "source": "TEST",
            "source_url": "https://example.invalid/e",
            "event_at_utc": avail, "published_at_utc": avail,
            "available_at_utc": avail, "received_at_utc": recv,
            "content": content,
            "content_hash": content_hash_of(content),
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_row(early_id, "2026-12-01T15:00:00+00:00",
                         "2026-12-01T16:00:00+00:00")
                    + "\n"
                    + _row(late_id, "2026-12-04T15:00:00+00:00",
                           "2026-12-05T09:00:00+00:00") + "\n",
                    encoding="utf-8")
    return path


def _seed_decision(asof: dt.datetime, account_id: str) -> DecisionOutput:
    """A hand-built 50/50 target (the documented test seam) so fills are
    deterministic regardless of the strategy pipeline's verdict."""
    target = TargetPortfolio(
        account_id=account_id,
        allocation=(AllocationItem(symbol="SPY", weight=Decimal("0.4")),
                    AllocationItem(symbol="QQQ", weight=Decimal("0.4"))),
        cash_weight=Decimal("0.2"), risk_budget_id=RISK_BUDGET_ID,
        timestamp=asof)
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id="test_seed_50_50", target=target,
        no_trade_reasons=(), candidate_scores={},
        rationale="readiness-gate scenario seed",
        decision_hash="seed-readiness-gate")


# ---------------------------------------------------------------------------
# Scenario 1: normal same-day run — PIT frame, real CLI entry
# ---------------------------------------------------------------------------


def test_normal_same_day_frame_pit_strict(tmp_path):
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 4))
    asof = dt.datetime(2026, 12, 4, 21, 20, tzinfo=UTC)
    rc, out, summary = _run_daily(snap, asof, tmp_path / "state",
                                  tmp_path / "out")
    assert rc == 0, out
    rec = summary["record"]
    assert rec["session_date"] == "2026-12-04"
    # next-open availability: the 12-04 close is NOT yet information —
    # the decision frame ends at the 12-03 close
    cut = rec["data"]["data_cut_utc"]["SPY"]
    assert cut == "2026-12-03T21:00:00+00:00"
    assert summary["timing"]["data_available_through_utc"]["SPY"] == cut
    assert rec["decision_status"] in ("PENDING", "NO_TRADE")
    assert rec["decision_status"] != "EXECUTED", "no same-stamp fill"


# ---------------------------------------------------------------------------
# Scenario 2: Saturday catch-up for 2026-12-03 — bounded frame
# ---------------------------------------------------------------------------


def test_weekend_catchup_bounded_frame(tmp_path):
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 3))
    bounded = _bounded_asof(snap, "2026-12-03")
    assert bounded == dt.datetime(2026, 12, 3, 14, 30, tzinfo=UTC)

    rc, out, summary = _run_daily(snap, bounded, tmp_path / "state",
                                  tmp_path / "out")
    assert rc == 0, out
    rec = summary["record"]
    assert rec["session_date"] == "2026-12-03", \
        "the catch-up cycle resolves the TARGET session"
    cut = rec["data"]["data_cut_utc"]["SPY"]
    assert cut == "2026-12-02T21:00:00+00:00", \
        "12-03 close not admitted at the bounded frame (available 12-04 open)"
    assert rec["decision_status"] in ("PENDING", "NO_TRADE")

    # frame stability: a later same-ET-date instant sees the same data
    rc2, out2, later = _run_daily(
        snap, dt.datetime(2026, 12, 3, 21, 20, tzinfo=UTC),
        tmp_path / "state2", tmp_path / "out2")
    assert rc2 == 0, out2
    assert later["record"]["session_date"] == "2026-12-03"
    assert later["record"]["data"]["data_cut_utc"]["SPY"] == cut, \
        "same-session instants share one information frame"


def test_catchup_excludes_late_fetched_info_events(tmp_path):
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 3))
    events = _events_file(tmp_path / "info" / "events.jsonl",
                          early_id="evt-early-1201",
                          late_id="evt-late-1204")
    bounded = _bounded_asof(snap, "2026-12-03")
    rc, out, summary = _run_daily(snap, bounded, tmp_path / "state",
                                  tmp_path / "out",
                                  "--info-file", str(events))
    assert rc == 0, out
    rec = summary["record"]
    assert rec["info_events"] == ["evt-early-1201"], \
        "an event available+received AFTER the bounded frame is excluded"
    assert rec["info_status"] == "USABLE_EVENTS:1"


# ---------------------------------------------------------------------------
# Scenario 3/4: missed-session backfill + pending drain at the right open
# (in-process real workflow; the deterministic-decision test seam)
# ---------------------------------------------------------------------------


def test_backfill_cycles_drain_pending_at_its_own_fill_session(tmp_path):
    config = load_config(REPO_ROOT / "configs" / "business_mvp_demo.yaml")
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 4))
    state = tmp_path / "state"
    wf = DailyWorkflow.open(config=config, snapshot_dir=snap, state_dir=state)
    account = config.mock_execution.account_id

    # session 12-02 decided (in time) with a deterministic target
    asof_1202 = dt.datetime(2026, 12, 2, 14, 30, tzinfo=UTC)
    seeded = wf.apply_decision(asof=asof_1202,
                               decision=_seed_decision(asof_1202, account))
    assert seeded.record["decision_status"] == "PENDING"

    # THE GAP: merge produced 12-03 and 12-04, but the 12-03 cycle never
    # ran. The catch-up loop decides OLDEST FIRST — 12-03 before 12-04.
    asof_1203 = _bounded_asof(snap, "2026-12-03")
    c3 = wf.run_daily_cycle(asof=asof_1203)
    asof_1204 = _bounded_asof(snap, "2026-12-04")
    c4 = wf.run_daily_cycle(asof=asof_1204)

    assert c3.record["session_date"] == "2026-12-03"
    assert c4.record["session_date"] == "2026-12-04"

    blocks = {b["pending_cycle_id"]: b
              for r in (seeded.record, c3.record, c4.record)
              for b in r.get("execution", [])}
    seeded_blocks = [b for b in blocks.values()
                     if b["pending_cycle_id"] == seeded.record["cycle_id"]]
    assert len(seeded_blocks) == 1, "the seeded pending is drained once"
    block = seeded_blocks[0]
    assert block["decision_session"] == "2026-12-02"
    assert block["fill_session"] == "2026-12-03", \
        "a 12-02 pending fills at the 12-03 open — never a later session"
    fills = [o for o in block["outcomes"]
             if o["state"] in ("FILLED", "PARTIALLY_FILLED")]
    assert fills, "the seeded target produces real fills"
    for o in fills:
        symbol = "SPY" if o["intent_id"].startswith(("SPY",)) or True else None
        # fill price is the fill-session's OPEN (next-open rule)
        assert Decimal(o["fill_price"]) in (
            _open_price("SPY", dt.date(2026, 12, 3)),
            _open_price("QQQ", dt.date(2026, 12, 3))), o

    summary_close = wf.close()
    assert summary_close["halted"] is None
    assert summary_close["ledger"]["ok"], \
        "account conservation holds across the backfill sequence"


# ---------------------------------------------------------------------------
# Scenario 5: data not published — CALENDAR_BLOCKED, never fabricated
# ---------------------------------------------------------------------------


def test_data_not_published_is_calendar_blocked_never_fabricated(tmp_path):
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 2))
    # the bounded 12-03 frame against a snapshot whose supply ends 12-02
    # (the update stage would have aborted upstream; the cycle stage's own
    # guarantee is: no invented session, honest record, exit 0)
    bounded = dt.datetime(2026, 12, 3, 14, 30, tzinfo=UTC)
    rc, out, summary = _run_daily(snap, bounded, tmp_path / "state",
                                  tmp_path / "out")
    assert rc == 0, out
    rec = summary["record"]
    assert rec["action"] == "CALENDAR_BLOCKED"
    assert rec["session_date"] is None, "no session is invented"
    assert any(r.startswith("CALENDAR_COVERAGE_BLOCKED")
               for r in rec["reasons"])
    assert rec["data"]["last_snapshot_session"] == "2026-12-02"
    assert rec["decision_status"] == "NONE"


# ---------------------------------------------------------------------------
# Scenario 7: idempotent replay + corruption HALT (CLI, real entry)
# ---------------------------------------------------------------------------


def test_idempotent_replay_then_halt_on_corruption(tmp_path):
    snap = _write_snapshot(tmp_path / "snap", through=dt.date(2026, 12, 3))
    state = tmp_path / "state"
    bounded = _bounded_asof(snap, "2026-12-03")
    rc1, out1, s1 = _run_daily(snap, bounded, state, tmp_path / "out1")
    assert rc1 == 0, out1
    cycle_id = s1["record"]["cycle_id"]

    rc2, out2, s2 = _run_daily(snap, bounded, state, tmp_path / "out2")
    assert rc2 == 0, out2
    assert s2["idempotent_replay"] is True, "re-run of a decided session"
    assert s2["record"]["cycle_id"] == cycle_id

    # corrupted ledger: conservation breaks -> HALT, exit 4, latched
    state_file = state / "daily_state.json"
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    raw["exec"]["cash"] = "999999.00000000"
    state_file.write_text(json.dumps(raw, sort_keys=True), encoding="utf-8")
    rc3, out3, _ = _run_daily(snap, bounded, state, tmp_path / "out3")
    assert rc3 == 4, f"corruption must HALT (got rc={rc3}): {out3}"
    assert "HALT" in out3
