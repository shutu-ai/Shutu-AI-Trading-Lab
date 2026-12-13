"""R6 B线 tests: Champion–Challenger competition (learning_blend vs the
fixed 70/30 core-satellite incumbent) on the SAME window's daily return
streams — UNIFIED METHODOLOGY (Phase 3): BOTH streams are ENGINE streams
(the same ``BacktestEngine`` + ``DEFAULT_COST`` + T+2 settlement, fees
included), produced by the same research-driver machinery. A comparison
is only legal when both sides carry the engine basis; anything else is
``NOT_COMPARABLE`` and can never yield a LEADING verdict. Temp dirs +
synthetic data; zero network."""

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

from trading_lab.business.research_execution import ResearchEngine  # noqa: E402
from trading_lab.backtest.engine import (  # noqa: E402
    DEFAULT_COST,
)
from trading_lab.business.research import CurveRecorder  # noqa: E402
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
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
from trading_lab.strategy_learning.challenger import (  # noqa: E402
    BASIS_ENGINE,
    BASIS_RULE_LEGACY,
    CHALLENGER_ID,
    COMPARISON_WINDOW_DAYS,
    INCUMBENT_ID,
    STATUS_CHALLENGER_LEADING,
    STATUS_INCUMBENT_LEADING,
    STATUS_INSUFFICIENT_DATA,
    STATUS_NOT_COMPARABLE,
    STATE_SCHEMA,
    ChallengerStateError,
    evaluate_challenger,
    incumbent_engine_stream,
    run_challenger_evaluation,
    update_challenger_state,
)
from trading_lab.strategy_learning.daily_loop import (  # noqa: E402
    RESEARCH_WINDOW_START,
    VersionsStateError,
    strategy_daily_returns,
)
from trading_lab.strategy_learning.incumbent_engine import (  # noqa: E402
    run_core_satellite_70_30,
)
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    LEARNING_METHOD,
    version_hash,
)

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _stream(start: dt.date, rets: list[float]) -> list[tuple[dt.date, float]]:
    return [(start + dt.timedelta(days=i), r)
            for i, r in enumerate(rets)]


TODAY = dt.date(2026, 12, 1)


# ---------------------------------------------------------------------------
# 1. the ENGINE-based incumbent: the fixed 70/30 core-satellite rule
#    driven through the same ResearchEngine + DEFAULT_COST (fees in)
# ---------------------------------------------------------------------------

N_SESSIONS = 260
SESSION_DATES = [dt.date(2024, 1, 2) + dt.timedelta(days=i)
                 for i in range(N_SESSIONS)]
SNAPSHOT_LAST_SESSION = SESSION_DATES[-1]
TRAIN_END = dt.date(2024, 6, 1)
BLEND_WEIGHTS = {"B1_buy_hold_50_50": 0.6, "long_trend_200": 0.2,
                 "vol_target_10": 0.2}
REGISTER_VERSION = version_hash(LEARNING_METHOD, TRAIN_END, BLEND_WEIGHTS)


def _spy_close(i: int) -> Decimal:
    v = 100 + 0.4 * i + 6.0 * math.sin(i / 3.1) + 2.0 * math.cos(i / 1.7)
    return Decimal(str(round(v, 4)))


def _qqq_close(i: int) -> Decimal:
    v = 50 + 0.3 * i + 3.0 * math.sin(i / 2.3)
    return Decimal(str(round(v, 4)))


def _bar(symbol: str, session: dt.date, close: Decimal) -> MarketBar:
    ts = dt.datetime.combine(session, dt.time(21, 0), tzinfo=UTC)
    return MarketBar(
        asset_id=symbol, ts_event_utc=ts,
        ts_available_utc=dt.datetime.combine(
            session + dt.timedelta(days=1), dt.time(13, 30), tzinfo=UTC),
        interval="1Day", open=close, high=close + Decimal("1.00"),
        low=close - Decimal("1.00"), close=close, volume=Decimal("1000000"),
        source=SOURCE_PROBE, adjustment=AdjustmentKind.RAW,
        quality=QUALITY_PIT_ASSUMED_NEXT_OPEN)


def _bars(spy_closer=_spy_close, qqq_closer=_qqq_close,
          n: int = N_SESSIONS) -> dict[str, list[MarketBar]]:
    return {
        "SPY": [_bar("SPY", d, spy_closer(i)) for i, d in
                enumerate(SESSION_DATES[:n])],
        "QQQ": [_bar("QQQ", d, qqq_closer(i)) for i, d in
                enumerate(SESSION_DATES[:n])],
    }


def _run_incumbent(bars: dict[str, list[MarketBar]]) -> tuple[
        list[tuple[dt.date, float]], ResearchEngine, CurveRecorder]:
    eng = ResearchEngine(bars=bars, initial_cash=Decimal("100000"),
                         seed=0, dataset_hash="test", code_hash="test")
    eng.cost = DEFAULT_COST
    rec = CurveRecorder(eng)
    run_core_satellite_70_30(eng, rec)
    stamps = rec.stamps
    stream = []
    for (t0, e0, *_), (t1, e1, *_) in zip(stamps, stamps[1:]):
        if e0 > 0 and e1 > 0 and (t1.date() - t0.date()).days <= 31:
            stream.append((t1.date(), math.log(float(e1) / float(e0))))
    return stream, eng, rec


class TestIncumbentEngineDriver:
    def test_core_legs_bought_and_fees_paid(self):
        stream, eng, rec = _run_incumbent(_bars())
        positions = eng.account.positions
        assert positions.get("SPY", Decimal("0")) > 0
        assert positions.get("QQQ", Decimal("0")) > 0
        assert eng.account.fees_total > 0   # engine costs, never free
        assert len(rec.stamps) == N_SESSIONS   # contemporaneous curve
        assert stream   # daily log returns exist

    def test_calm_uptrend_keeps_the_satellite_invested(self):
        stream, eng, _ = _run_incumbent(_bars())
        # the fixture is a calm wiggly uptrend (20d vol well under 25%):
        # the satellite is INVESTED — SPY exposure is core+satellite
        # (about 65% of initial equity at buy), QQQ only core (35%)
        spy_qty, qqq_qty = eng.account.positions["SPY"], \
            eng.account.positions["QQQ"]
        last_spy, last_qqq = _spy_close(N_SESSIONS - 2), \
            _qqq_close(N_SESSIONS - 2)
        equity = eng.account.equity({"SPY": last_spy, "QQQ": last_qqq})
        spy_weight = spy_qty * last_spy / equity
        qqq_weight = qqq_qty * last_qqq / equity
        assert spy_weight > qqq_weight * Decimal("1.3")   # sat leg present
        assert spy_weight < Decimal("0.85")   # long-only, no leverage

    def test_high_vol_segment_sends_the_satellite_to_cash(self):
        # calm 60 sessions, then violent +/-6% alternation (20d vol >> 25%)
        def wild(i: int) -> Decimal:
            base = 100 * (1 + 0.001 * math.sin(i))
            return Decimal(str(round(
                base * (1 + 0.06 * (1 if i % 2 == 0 else -1))
                if i >= 60 else base, 4)))

        def flat(i: int) -> Decimal:
            return Decimal("50")

        stream, eng, _ = _run_incumbent(
            _bars(spy_closer=wild, qqq_closer=flat))
        final_spy = eng.account.positions["SPY"]
        # core 35% of 100k at ~100/share ≈ 350 shares; the satellite was
        # sold on the gate flip — the final SPY position is near the core
        assert final_spy < Decimal("450"), final_spy
        # and a sell actually filled for the satellite
        sells = [e for e in eng.events
                 if e.kind == "FILL" and e.symbol == "SPY"
                 and e.detail.endswith("side=sell")]
        assert sells, "satellite exit never filled"

    def test_stream_is_engine_caliber(self):
        """The incumbent stream is a BACKTEST-ENGINE equity curve (fees
        inside), not a cost-free rule stream: subtracting fee-free
        weighted log returns leaves a difference — the old legacy basis
        is gone."""
        bars = _bars()
        stream, eng, _ = _run_incumbent(bars)
        # reconstruct the legacy cost-free rule stream for contrast
        closes = [(b.ts_event_utc.date(), b.close) for b in bars["SPY"]]
        qqq = [(b.ts_event_utc.date(), b.close) for b in bars["QQQ"]]
        legacy = _legacy_rule_stream(closes, qqq)
        common = sorted({d for d, _ in stream} & {d for d, _ in legacy})
        assert common
        by_engine = dict(stream)
        by_legacy = dict(legacy)
        diff = sum(abs(by_engine[d] - by_legacy[d]) for d in common)
        assert diff > 0   # fees/costs really change the stream


def _legacy_rule_stream(spy, qqq) -> list[tuple[dt.date, float]]:
    """The DELETED legacy cost-free rule stream, reconstructed inline for
    the contrast assertion only (production carries it no more)."""
    spy_by = {d: c for d, c in spy}
    qqq_by = {d: c for d, c in qqq}
    common = sorted(set(spy_by) & set(qqq_by))
    out = []
    for i in range(1, len(common)):
        date, prev = common[i], common[i - 1]
        ret_spy = math.log(float(spy_by[date]) / float(spy_by[prev]))
        ret_qqq = math.log(float(qqq_by[date]) / float(qqq_by[prev]))
        window = [spy_by[d] for d in common[max(0, i - 20):i + 1]]
        if len(window) >= 21:
            rets = [math.log(float(b) / float(a))
                    for a, b in zip(window, window[1:])]
            mean = sum(rets) / len(rets)
            var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
            vol = math.sqrt(var) * math.sqrt(252.0)
        else:
            vol = None
        invested = vol is not None and vol <= 0.25
        w = 0.65 if invested else 0.35
        out.append((date, w * ret_spy + 0.35 * ret_qqq))
    return out


# ---------------------------------------------------------------------------
# 2. the comparison verdict — engine basis gating
# ---------------------------------------------------------------------------


class TestEvaluateChallenger:
    def test_challenger_leading_on_better_trailing_sharpe(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.002, -0.0005] * 12)
        incumbent = _stream(start, [-0.001, 0.0005] * 12)
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_ENGINE, today=TODAY)
        assert result["status"] == STATUS_CHALLENGER_LEADING
        assert result["challenger_sharpe"] > result["incumbent_sharpe"]
        assert result["evaluation_days"] == COMPARISON_WINDOW_DAYS

    def test_incumbent_leading_on_better_trailing_sharpe(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [-0.001, 0.0002] * 12)
        incumbent = _stream(start, [0.0015, -0.0002] * 12)
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_ENGINE, today=TODAY)
        assert result["status"] == STATUS_INCUMBENT_LEADING

    def test_tie_goes_to_the_incumbent(self):
        start = dt.date(2026, 1, 1)
        rets = [0.001, -0.0005] * 12
        result = evaluate_challenger(
            _stream(start, rets), _stream(start, rets),
            challenger_basis=BASIS_ENGINE, incumbent_basis=BASIS_ENGINE,
            today=TODAY)
        assert result["status"] == STATUS_INCUMBENT_LEADING

    def test_short_history_is_insufficient_never_fabricated(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.002] * (COMPARISON_WINDOW_DAYS - 1))
        incumbent = _stream(start, [-0.001] * (COMPARISON_WINDOW_DAYS - 1))
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_ENGINE, today=TODAY)
        assert result["status"] == STATUS_INSUFFICIENT_DATA
        assert result["evaluation_days"] == COMPARISON_WINDOW_DAYS - 1
        assert result["challenger_sharpe"] is None
        assert result["incumbent_sharpe"] is None

    def test_disjoint_dates_are_insufficient(self):
        result = evaluate_challenger(
            _stream(dt.date(2026, 1, 1), [0.001] * 25),
            _stream(dt.date(2027, 1, 1), [0.001] * 25),
            challenger_basis=BASIS_ENGINE, incumbent_basis=BASIS_ENGINE,
            today=TODAY)
        assert result["status"] == STATUS_INSUFFICIENT_DATA

    def test_only_the_trailing_window_is_compared(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [-0.002] * 30 + [0.002, 0.001] * 13)
        incumbent = _stream(start, [0.001, -0.0002] * 28)
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_ENGINE, today=TODAY)
        assert result["status"] == STATUS_CHALLENGER_LEADING
        common = sorted({d for d, _ in challenger}
                         & {d for d, _ in incumbent})
        assert result["comparison_window"][1] == common[-1].isoformat()
        assert result["comparison_window"][0] == common[-20].isoformat()

    def test_future_dates_beyond_the_clock_are_refused(self):
        challenger = _stream(dt.date(2027, 1, 1), [0.001] * 25)
        incumbent = _stream(dt.date(2027, 1, 1), [0.0005] * 25)
        with pytest.raises(ValueError, match="beyond the declared date"):
            evaluate_challenger(challenger, incumbent,
                                challenger_basis=BASIS_ENGINE,
                                incumbent_basis=BASIS_ENGINE, today=TODAY)


class TestBasisGating:
    """两流必须同为引擎口径才允许比较；口径不可比 -> NOT_COMPARABLE，
    且禁止任何 LEADING 结论（零分母诚实原则）。"""

    def test_legacy_incumbent_basis_is_not_comparable(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.002, -0.0005] * 12)
        incumbent = _stream(start, [-0.001, 0.0005] * 12)
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_RULE_LEGACY, today=TODAY)
        assert result["status"] == STATUS_NOT_COMPARABLE
        assert BASIS_RULE_LEGACY in str(result["reason"])
        assert result["challenger_sharpe"] is None
        assert result["incumbent_sharpe"] is None
        assert result["comparison_window"] is None

    def test_non_engine_challenger_basis_is_not_comparable(self):
        start = dt.date(2026, 1, 1)
        result = evaluate_challenger(
            _stream(start, [0.001] * 25), _stream(start, [0.0005] * 25),
            challenger_basis="paper_rule_v0",
            incumbent_basis=BASIS_ENGINE, today=TODAY)
        assert result["status"] == STATUS_NOT_COMPARABLE
        assert "paper_rule_v0" in str(result["reason"])

    def test_not_comparable_never_yields_a_leading_verdict(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.01] * 25)     # wildly "better"
        incumbent = _stream(start, [-0.01] * 25)
        result = evaluate_challenger(
            challenger, incumbent, challenger_basis=BASIS_RULE_LEGACY,
            incumbent_basis=BASIS_RULE_LEGACY, today=TODAY)
        assert result["status"] == STATUS_NOT_COMPARABLE
        assert result["status"] not in (STATUS_CHALLENGER_LEADING,
                                        STATUS_INCUMBENT_LEADING)

    def test_engine_basis_is_the_only_comparable_basis(self):
        assert BASIS_ENGINE != BASIS_RULE_LEGACY
        assert BASIS_ENGINE.startswith("engine")


# ---------------------------------------------------------------------------
# 3. the incumbent ENGINE stream over the snapshot window (same
#    machinery as the challenger's library streams)
# ---------------------------------------------------------------------------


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
                   "end": SNAPSHOT_LAST_SESSION.isoformat()},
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


class TestIncumbentEngineStream:
    def test_same_window_same_machinery_as_library_streams(
            self, snapshot: Path, tmp_path: Path):
        """The incumbent stream comes from the SAME
        ``strategy_daily_returns`` run as the challenger's library
        streams — one snapshot, one window, one engine configuration."""
        incumbent_stream, contract, window_end = incumbent_engine_stream(
            snapshot_dir=snapshot, repo_root=REPO_ROOT)
        library_streams, contract2, window_end2 = strategy_daily_returns(
            snapshot, repo_root=REPO_ROOT)
        assert window_end == window_end2
        assert contract["dataset_hash"] == contract2["dataset_hash"]
        assert incumbent_stream
        dates = [d for d, _ in incumbent_stream]
        assert dates[-1] <= window_end
        assert RESEARCH_WINDOW_START <= dates[0]
        # same trading calendar as the library streams' union
        union = sorted({d for s in library_streams.values()
                        for d, _ in s})
        assert set(dates) <= set(union)


# ---------------------------------------------------------------------------
# 4. the state JSON (record only — promotion prohibited)
# ---------------------------------------------------------------------------


class TestChallengerState:
    def test_state_written_with_status_and_promotion_prohibition(
            self, tmp_path: Path):
        start = dt.date(2026, 1, 1)
        evaluation = evaluate_challenger(
            _stream(start, [0.002, -0.0005] * 12),
            _stream(start, [-0.001, 0.0005] * 12),
            challenger_basis=BASIS_ENGINE, incumbent_basis=BASIS_ENGINE,
            today=TODAY)
        state_path = tmp_path / "challenger.json"
        payload = update_challenger_state(
            evaluation, state_path=state_path, today=TODAY,
            challenger_version="abcdef0123456789")
        assert payload["schema"] == STATE_SCHEMA
        assert payload["status"] == STATUS_CHALLENGER_LEADING
        assert payload["challenger"]["id"] == CHALLENGER_ID
        assert payload["challenger"]["version"] == "abcdef0123456789"
        assert payload["incumbent"]["id"] == INCUMBENT_ID
        assert "PROMOTION" in payload["promotion"].upper()
        on_disk = json.loads(state_path.read_text(encoding="utf-8"))
        assert on_disk == payload
        # the unified methodology is disclosed in the state itself
        assert payload["bases"]["challenger"] == BASIS_ENGINE
        assert payload["bases"]["incumbent"] == BASIS_ENGINE
        assert len(payload["history"]) == 1

    def test_not_comparable_recorded_in_the_state(self, tmp_path: Path):
        start = dt.date(2026, 1, 1)
        evaluation = evaluate_challenger(
            _stream(start, [0.001] * 25), _stream(start, [0.0005] * 25),
            challenger_basis=BASIS_ENGINE,
            incumbent_basis=BASIS_RULE_LEGACY, today=TODAY)
        payload = update_challenger_state(
            evaluation, state_path=tmp_path / "challenger.json",
            today=TODAY)
        assert payload["status"] == STATUS_NOT_COMPARABLE
        assert payload["incumbent"]["sharpe"] is None

    def test_history_accumulates_and_is_capped(self, tmp_path: Path):
        start = dt.date(2026, 1, 1)
        state_path = tmp_path / "challenger.json"
        for i in range(4):
            evaluation = evaluate_challenger(
                _stream(start, [0.001 + i * 0.0001] * 25),
                _stream(start, [0.0005] * 25),
                challenger_basis=BASIS_ENGINE,
                incumbent_basis=BASIS_ENGINE, today=TODAY)
            payload = update_challenger_state(
                evaluation, state_path=state_path, today=TODAY,
                history_cap=2)
        assert len(payload["history"]) == 2   # capped, newest kept
        assert payload["as_of"] == TODAY.isoformat()

    def test_corrupt_state_file_fails_closed(self, tmp_path: Path):
        state_path = tmp_path / "challenger.json"
        state_path.write_text("{corrupt", encoding="utf-8")
        with pytest.raises(ChallengerStateError):
            update_challenger_state(
                {"status": STATUS_INSUFFICIENT_DATA,
                 "challenger_sharpe": None, "incumbent_sharpe": None,
                 "evaluation_days": 0,
                 "reason": "x", "comparison_window": None,
                 "window_days": COMPARISON_WINDOW_DAYS},
                state_path=state_path, today=TODAY)


# ---------------------------------------------------------------------------
# 5. the orchestrator over a real snapshot + version register
# ---------------------------------------------------------------------------


def _write_register(versions_path: Path, *, entries: list[dict]) -> None:
    versions_path.parent.mkdir(parents=True, exist_ok=True)
    versions_path.write_text(json.dumps({
        "schema": "learning_versions_v1",
        "learning_method": LEARNING_METHOD,
        "versions": entries,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _entry(train_end: dt.date = TRAIN_END) -> dict:
    return {"version": version_hash(LEARNING_METHOD, train_end,
                                    BLEND_WEIGHTS),
            "method": LEARNING_METHOD,
            "train_end": train_end.isoformat(),
            "weights": BLEND_WEIGHTS,
            "applied_days": 100,
            "source": "historical_replay"}


class TestRunChallengerEvaluation:
    def test_trained_register_produces_status_and_state_file(
            self, snapshot: Path, tmp_path: Path):
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path, entries=[_entry()])
        state_path = tmp_path / "learning" / "challenger.json"
        payload = run_challenger_evaluation(
            snapshot_dir=snapshot, versions_path=versions_path,
            state_path=state_path, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert payload["schema"] == STATE_SCHEMA
        assert payload["status"] in (STATUS_CHALLENGER_LEADING,
                                     STATUS_INCUMBENT_LEADING)
        assert payload["challenger"]["version"] == REGISTER_VERSION
        assert payload["evaluation_days"] == COMPARISON_WINDOW_DAYS
        assert payload["bases"]["challenger"] == BASIS_ENGINE
        assert payload["bases"]["incumbent"] == BASIS_ENGINE
        assert payload["bases"]["legacy_basis_not_comparable"] \
            == BASIS_RULE_LEGACY
        assert payload["incumbent"]["sharpe"] is not None
        assert state_path.is_file()

    def test_untrained_register_is_insufficient_never_fabricated(
            self, snapshot: Path, tmp_path: Path):
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path, entries=[])
        state_path = tmp_path / "learning" / "challenger.json"
        payload = run_challenger_evaluation(
            snapshot_dir=snapshot, versions_path=versions_path,
            state_path=state_path, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert payload["status"] == STATUS_INSUFFICIENT_DATA
        assert payload["challenger"]["version"] is None
        assert "NO_CHALLENGER_VERSION" in payload["reason"]

    def test_snapshot_beyond_the_clock_is_refused(
            self, snapshot: Path, tmp_path: Path):
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path, entries=[_entry()])
        with pytest.raises(VersionsStateError):
            run_challenger_evaluation(
                snapshot_dir=snapshot, versions_path=versions_path,
                state_path=tmp_path / "challenger.json",
                today=SNAPSHOT_LAST_SESSION - dt.timedelta(days=10),
                repo_root=REPO_ROOT)
