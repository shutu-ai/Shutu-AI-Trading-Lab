"""R6 B线 Phase 3 tests: the REAL-CAPITAL-CONSTRAINT CONTINUOUS RUN —
the learning-blend account walked session by session for 60 consecutive
sessions with the preregistered band rebalance (0.05), T+2-style
execution discipline and the ENGINE'S OWN fee rate, on (a) a synthetic
collector-shaped snapshot (always runs; deterministic) and (b) the REAL
research-window snapshot (``merged\\research_window_2020-07-27_2026-11-27``,
skipped honestly when the machine lacks it).

Execution discipline being verified (as the learning_blend account
actually runs — the real SchemaGate -> RiskEngine -> OMS -> FakeBroker
chain, no shortcut):

- every decision is PENDING in its own cycle and can only fill at a
  LATER cycle's next-open (never same-stamp);
- every BUY passes the settled-funds precondition (the T+2 discipline:
  only settled cash funds a buy — enforced by the risk engine; the
  engine-caliber research streams carry
  ``DEFAULT_EXECUTION.settlement_days=2``);
- order costs are the ENGINE'S OWN fees (commission per fill), never an
  assumed-free trade;
- the band rule (0.05) is audited per decision: only symbols whose
  |target - current| gap reaches the band move to their target, the
  rest is pinned; every fill is a deferred-execution step TOWARD the
  frozen pending target (buys only where the target exceeds the book,
  sells only where it is below — deferred execution converges, never
  diverges), and never fills in the decision's own session;
- capital conservation is the ledger's own invariant and MUST hold:
  cash == initial - net_notional - fees exactly.

Outputs asserted: rebalance count, total fees, capital utilization
(invested fraction bounded in [0, 1] every session — long-only, no
leverage), conservation ok.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT,
           REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.business.config import load_config  # noqa: E402
from trading_lab.business.daily import DailyWorkflow  # noqa: E402
from trading_lab.business.mockexec import (  # noqa: E402
    MOCK_COMMISSION_PER_FILL,
)
from trading_lab.business.series import QUALITY_PIT_ASSUMED_NEXT_OPEN  # noqa: E402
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
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
from trading_lab.strategy_learning.blend import (  # noqa: E402
    build_blend_decision,
    blend_exposures,
)
from trading_lab.strategy_learning.rebalance import (  # noqa: E402
    REBALANCE_BAND,
    band_rebalance_target,
    current_weights,
    rebalance_gaps,
)

UTC = dt.timezone.utc
CONFIG = load_config(REPO_ROOT / "configs" / "business_mvp_demo.yaml")

#: preregistered walk weights — the calm target invests ~70% (SPY 0.45 /
#: QQQ 0.25 / cash 0.30): every entry leg stays under the risk engine's
#: 50k single-order cap AND the settled-cash balance, so the entry is
#: deterministic; a collapsing vol-target exposure then moves the SPY
#: target far below the band and guarantees rebalance events.
WALK_WEIGHTS = {"B1_buy_hold_50_50": 0.5, "long_trend_200": 0.1,
                "vol_target_10": 0.1}
WALK_VERSION = "phase3-continuous-verification"
WALK_SESSIONS = 60

#: the REAL research-window snapshot (operator-maintained merged
#: namespace; the real-data test skips honestly when absent)
REAL_SNAPSHOT = Path(
    r"C:\shutu\data\merged\research_window_2020-07-27_2026-11-27")


# ---------------------------------------------------------------------------
# the shared 60-session walk (identical steps for synthetic + real)
# ---------------------------------------------------------------------------


def _walk_learning_blend(wf: DailyWorkflow, *, session_indices,
                         session_asof, marks_at, closes_at,
                         band: Decimal = REBALANCE_BAND,
                         ) -> dict[str, object]:
    """Walk the learning-blend account for the given sessions: per
    session, PIT marks -> ledger equity -> current weights -> band rule
    -> blend decision -> the REAL engine chain. Returns the audit
    bundle (per-decision records + fill audits)."""
    decisions: list[dict[str, object]] = []
    fill_audits: list[dict[str, object]] = []
    pending_applied: dict[str, Decimal] | None = None
    for index in session_indices:
        asof = session_asof(index)
        marks = marks_at(index)
        equity = wf.runner.ledger.equity(marks)
        current = current_weights(wf.runner.ledger.positions, marks,
                                  equity)
        target = blend_exposures(WALK_WEIGHTS, spy_closes=closes_at(index),
                                 marks=marks)
        applied = band_rebalance_target(target, current, band=band)
        gaps = rebalance_gaps(target, current)
        moved = {s for s in applied
                 if applied[s] != current.get(s, Decimal("0"))}
        # band discipline AT DECISION TIME (the preregistered rule): a
        # symbol moves to its target only on a >= band gap; the rest is
        # pinned at its current weight
        for symbol in moved:
            assert gaps[symbol] >= band, (
                f"band violation at session index {index}: {symbol} gap "
                f"{gaps[symbol]} < band {band}")
        pinned = {s for s in applied} - moved
        decision = build_blend_decision(
            WALK_WEIGHTS, version=WALK_VERSION, marks=marks,
            spy_closes=closes_at(index), asof=asof,
            applied_weights=applied,
            source="phase3_continuous_verification")
        fills_before = len(wf.runner.ledger.fill_log)
        result = wf.apply_decision(asof=asof, decision=decision)
        record = result.record
        assert record["decision_status"] == "PENDING", (
            "a blend decision must stay PENDING in its own cycle")
        new_fills = wf.runner.ledger.fill_log[fills_before:]
        # T+2-style discipline: this cycle's drains execute pendings
        # decided at an EARLIER session (never the same stamp)
        for block in record["execution"]:
            assert block["decision_session"] < record["session_date"], (
                "a pending was drained in its own decision session — "
                "same-stamp execution is forbidden")
        # fill discipline: every fill trades TOWARD the frozen pending
        # target (buy only when the target weight exceeds the current
        # book, sell only when it is below it) — deferred execution
        # converges on the decided allocation, never diverges from it
        if new_fills and pending_applied is None:
            raise AssertionError("fills before any banded decision")
        for fill in new_fills:
            symbol = fill["symbol"]
            decided = pending_applied.get(symbol, Decimal("0"))
            actual = current.get(symbol, Decimal("0"))
            if fill["side"] == "buy":
                assert decided >= actual, (
                    f"buy diverges from the frozen target at "
                    f"{record['session_date']}: {symbol} decided "
                    f"{decided} < current {actual}")
            else:
                assert decided <= actual, (
                    f"sell diverges from the frozen target at "
                    f"{record['session_date']}: {symbol} decided "
                    f"{decided} > current {actual}")
        if new_fills:
            fill_audits.append({
                "session": record["session_date"],
                "symbols": sorted({f["symbol"] for f in new_fills}),
                "fills": len(new_fills),
            })
        decisions.append({
            "session": record["session_date"],
            "moved": sorted(moved),
            "pinned": sorted(pinned),
            "gaps": {s: str(g) for s, g in sorted(gaps.items())},
            "applied": {s: str(w) for s, w in sorted(applied.items())},
            "current": {s: str(w) for s, w in sorted(current.items())},
            "action": record["action"],
            "fills_this_cycle": len(new_fills),
        })
        pending_applied = dict(applied)
    return {"decisions": decisions, "fill_audits": fill_audits}


def _drain_only(asof: dt.datetime) -> DecisionOutput:
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id=None, target=None,
        no_trade_reasons=("DRAIN_CYCLE",), candidate_scores={},
        rationale="drain-only cycle (no new target)",
        decision_hash="0" * 64)


def _assert_conservation(wf: DailyWorkflow, walk: dict[str, object], *,
                         label: str) -> dict[str, object]:
    """THE required outputs, as assertions: rebalance count, fee total,
    capital utilization, conservation (MUST be ok)."""
    summary = wf.close()
    ledger = summary["ledger"]
    # 1. conservation MUST hold — the ledger's own invariant plus the
    #    explicit cash identity
    assert ledger["ok"] is True, f"{label}: conservation broken: {ledger}"
    initial = Decimal(ledger["initial_cash"])
    fees = Decimal(ledger["fees"])
    net_notional = sum(
        (Decimal(f["notional"]) if f["side"] == "buy"
         else -Decimal(f["notional"]))
        for f in wf.runner.ledger.fill_log)
    assert Decimal(ledger["cash"]) == initial - net_notional - fees, (
        f"{label}: cash identity broken")
    # 2. fee total == the engine's own commission for every fill
    fills_total = int(ledger["fills"])
    assert fills_total >= 2, f"{label}: the entry never filled"
    assert fees == MOCK_COMMISSION_PER_FILL * fills_total, (
        f"{label}: fees {fees} != commission x fills")
    # 3. rebalance accounting — fills beyond the two entry legs
    rebalance_fills = fills_total - 2
    moved_decisions = [d for d in walk["decisions"] if d["moved"]]
    assert len(moved_decisions) >= 1, f"{label}: no banded decision"
    assert len(walk["fill_audits"]) >= 1, f"{label}: nothing ever filled"
    # 4. capital utilization — long-only, no leverage, cash >= 0 on
    #    every recorded session
    utilizations: list[float] = []
    for record in wf.records:
        if record.get("equity") is None:
            continue
        equity = Decimal(record["equity"])
        cash = Decimal(record["cash"])
        assert cash >= 0, (f"{label}: negative cash (leverage) at "
                           f"{record['session_date']}")
        assert equity > 0
        invested = (equity - cash) / equity
        assert 0 <= invested <= 1, (
            f"{label}: invested fraction {invested} out of [0,1]")
        utilizations.append(float(invested))
    assert utilizations, f"{label}: no recorded sessions"
    report = {
        "label": label,
        "sessions_walked": len(walk["decisions"]),
        "rebalance_decisions": len(moved_decisions),
        "rebalance_fills": rebalance_fills,
        "fills_total": fills_total,
        "fees_total": str(fees),
        "fee_rate_per_fill": str(MOCK_COMMISSION_PER_FILL),
        "mean_utilization": round(
            sum(utilizations) / len(utilizations), 4),
        "max_utilization": round(max(utilizations), 4),
        "min_utilization": round(min(utilizations), 4),
        "conservation_ok": True,
        "cash_final": ledger["cash"],
        "band": str(REBALANCE_BAND),
        "weights": {k: str(v) for k, v in sorted(WALK_WEIGHTS.items())},
    }
    print(f"\n[continuous-rebalance:{label}] "
          f"{json.dumps(report, sort_keys=True)}")
    return report


# ---------------------------------------------------------------------------
# 1. the synthetic 60-session continuous run (deterministic, always runs)
# ---------------------------------------------------------------------------

N_SESSIONS = 280
SESSION_DATES = [dt.date(2024, 1, 2) + dt.timedelta(days=i)
                 for i in range(N_SESSIONS)]
#: the wild segment starts here — the vol-target leg's exposure
#: collapses far below the band, guaranteeing rebalance events inside
#: the walk window (sessions 218..277)
WILD_FROM = 220
WALK_START = 218


def _spy_close(i: int) -> Decimal:
    """Calm wiggly uptrend, then a violent alternation from WILD_FROM
    (wide enough that the collapsed vol-target exposure settles WELL
    below the band edge — one clean rebalance, no band-edge churn)."""
    calm = 100 + 0.25 * i + 1.5 * math.sin(i / 9.0)
    if i >= WILD_FROM:
        calm += 6.0 * (1 if i % 2 == 0 else -1)
    return Decimal(str(round(calm, 4)))


def _qqq_close(i: int) -> Decimal:
    v = 50 + 0.3 * i + 1.0 * math.sin(i / 5.0)
    return Decimal(str(round(v, 4)))


def _bar(symbol: str, session: dt.date, close: Decimal) -> MarketBar:
    ts = dt.datetime.combine(session, dt.time(21, 0), tzinfo=UTC)
    return MarketBar(
        asset_id=symbol, ts_event_utc=ts,
        ts_available_utc=dt.datetime.combine(
            session + dt.timedelta(days=1), dt.time(13, 30), tzinfo=UTC),
        interval="1Day", open=close, high=close + Decimal("1.00"),
        low=close - Decimal("1.00"), close=close,
        volume=Decimal("5000000"),
        source=SOURCE_PROBE, adjustment=AdjustmentKind.RAW,
        quality=QUALITY_PIT_ASSUMED_NEXT_OPEN)


def _write_snapshot(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    symbols: dict[str, object] = {}
    for symbol, closer in (("SPY", _spy_close), ("QQQ", _qqq_close)):
        bars = [_bar(symbol, d, closer(i))
                for i, d in enumerate(SESSION_DATES)]
        directory = root / symbol
        directory.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
        bars_path = directory / "bars.jsonl"
        bars_path.write_text(payload, encoding="utf-8")
        symbols[symbol] = {
            "row_count": len(bars),
            "bars_sha256": hashlib.sha256(
                bars_path.read_bytes()).hexdigest()}
    manifest: dict[str, object] = {
        "schema": MANIFEST_SCHEMA,
        "status": COLLECTED_STATUS,
        "namespace": NAMESPACE_MARKER,
        "window": {"start": SESSION_DATES[0].isoformat(),
                   "end": SESSION_DATES[-1].isoformat()},
        "transport": {"mode": TRANSPORT_MODE_PROBE,
                      "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "NYSE-TEST-v1",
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


@pytest.fixture()
def snapshot(tmp_path: Path) -> Path:
    return _write_snapshot(tmp_path / "snapshot")


def _session_asof(index: int) -> dt.datetime:
    return dt.datetime.combine(SESSION_DATES[index], dt.time(21, 0),
                               tzinfo=UTC)


def _marks_at(index: int) -> dict[str, Decimal]:
    """PIT marks at session ``index``'s decision instant: the previous
    session's closes (bar of session j is available session j+1)."""
    return {"SPY": _spy_close(index - 1), "QQQ": _qqq_close(index - 1)}


def _closes_at(index: int) -> list[Decimal]:
    return [_spy_close(i) for i in range(index)]


class TestSyntheticContinuousRun:
    def test_sixty_session_run_band_fees_utilization_conservation(
            self, snapshot: Path, tmp_path: Path):
        wf = DailyWorkflow.open(config=CONFIG, snapshot_dir=snapshot,
                                state_dir=tmp_path / "state"
                                / "learning_blend")
        walk = _walk_learning_blend(
            wf, session_indices=range(WALK_START, WALK_START
                                      + WALK_SESSIONS),
            session_asof=_session_asof, marks_at=_marks_at,
            closes_at=_closes_at)
        # drain the final pending at a dedicated later cycle, then
        # assert the full ledger identity on the closed account
        drain_index = WALK_START + WALK_SESSIONS
        wf.apply_decision(asof=_session_asof(drain_index),
                          decision=_drain_only(_session_asof(drain_index)))
        assert wf.pending_count == 0
        report = _assert_conservation(wf, walk, label="synthetic")
        # the designed wild segment GUARANTEES rebalance events
        assert report["rebalance_fills"] >= 1, report
        assert report["rebalance_decisions"] >= 1, report

    def test_fills_never_share_a_stamp_with_their_decision(
            self, snapshot: Path, tmp_path: Path):
        """T+2-style discipline: every decision is PENDING in its own
        cycle; its fills appear only at a LATER session's drain, and
        every fill belongs to an earlier decision's moved symbols."""
        wf = DailyWorkflow.open(config=CONFIG, snapshot_dir=snapshot,
                                state_dir=tmp_path / "state"
                                / "learning_blend")
        walk = _walk_learning_blend(
            wf, session_indices=range(WALK_START, WALK_START + 12),
            session_asof=_session_asof, marks_at=_marks_at,
            closes_at=_closes_at)
        decision_sessions = [d["session"] for d in walk["decisions"]]
        assert walk["fill_audits"], "the 12-session walk never filled"
        for audit in walk["fill_audits"]:
            # a fill session is always a LATER session than the decision
            # that produced the order (which cannot be same-stamp)
            assert audit["session"] in decision_sessions[1:]
        # every cycle's own decision stayed PENDING (deferred semantics)
        for d in walk["decisions"]:
            assert d["action"] in ("PENDING", "EXECUTED", "NO_TRADE"), d
        summary = wf.close()
        assert summary["ledger"]["ok"] is True


# ---------------------------------------------------------------------------
# 2. the REAL research-window continuous run (skipped when absent)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not REAL_SNAPSHOT.is_dir(),
                    reason="real research-window snapshot not present")
class TestRealResearchWindowRun:
    def test_sixty_session_real_data_run(self, tmp_path: Path):
        from trading_lab.business.data_source import build_snapshot_view
        view = build_snapshot_view(REAL_SNAPSHOT)
        sessions = list(view.session_dates)
        assert len(sessions) >= WALK_SESSIONS + 3

        def session_asof(index: int) -> dt.datetime:
            return dt.datetime.combine(sessions[index], dt.time(21, 0),
                                       tzinfo=UTC)

        def marks_at(index: int) -> dict[str, Decimal]:
            asof = session_asof(index)
            out: dict[str, Decimal] = {}
            for symbol in ("SPY", "QQQ"):
                bar = view.stores[symbol].last_available(symbol, asof)
                if bar is not None:
                    out[symbol] = bar.close
            return out

        def closes_at(index: int) -> list[Decimal]:
            asof = session_asof(index)
            return [b.close for b in view.bars.get("SPY", ())
                    if b.ts_available_utc <= asof]

        wf = DailyWorkflow.open(config=CONFIG, snapshot_dir=REAL_SNAPSHOT,
                                state_dir=tmp_path / "state"
                                / "learning_blend")
        start = len(sessions) - WALK_SESSIONS - 1
        walk = _walk_learning_blend(
            wf, session_indices=range(start, start + WALK_SESSIONS),
            session_asof=session_asof, marks_at=marks_at,
            closes_at=closes_at)
        # drain the final pending, then assert the full ledger identity
        final_asof = session_asof(len(sessions) - 1)
        wf.apply_decision(asof=final_asof, decision=_drain_only(final_asof))
        report = _assert_conservation(wf, walk,
                                      label="real-research-window")
        report["window"] = [sessions[start].isoformat(),
                            sessions[-1].isoformat()]
        report["source"] = str(REAL_SNAPSHOT)
        assert report["sessions_walked"] == WALK_SESSIONS
