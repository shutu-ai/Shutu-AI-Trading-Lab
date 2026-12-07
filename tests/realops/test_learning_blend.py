"""R6 B线 tests: the learning-blend shadow account.

Covers the blend target construction (strategy weights -> symbol
exposures -> DecisionOutput), the causal application stream, and the
``scripts/run_learning_shadow.py`` entry (exit-code contract, honest
untrained output, real DailyWorkflow execution through an independent
state dir). Temp dirs + synthetic collector-shaped snapshots; zero
network, zero A-line modification.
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
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT,
           REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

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
from trading_lab.strategy_learning.blend import (  # noqa: E402
    LEARNING_BLEND_ID,
    TREND_MA_DAYS,
    active_version_for,
    build_blend_decision,
    blend_exposures,
    causal_blend_stream,
    strategy_exposure,
)
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    LEARNING_METHOD,
    version_hash,
)

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# synthetic collector-shaped probe snapshot (offline fixture data) —
# enough sessions for the MA-200 leg (>= TREND_MA_DAYS PIT closes)
# ---------------------------------------------------------------------------

N_SESSIONS = 260
SESSION_DATES = [dt.date(2024, 1, 2) + dt.timedelta(days=i)
                 for i in range(N_SESSIONS)]
SNAPSHOT_LAST_SESSION = SESSION_DATES[-1]


def _spy_close(i: int) -> Decimal:
    import math
    v = 100 + 0.4 * i + 6.0 * math.sin(i / 3.1) + 2.0 * math.cos(i / 1.7)
    return Decimal(str(round(v, 4)))


def _qqq_close(i: int) -> Decimal:
    import math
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


def _marks(asof: dt.datetime) -> dict[str, Decimal]:
    """PIT marks at ``asof``: the last bar whose availability has truly
    arrived (bar of session i is available session i+1 13:30 UTC)."""
    by_symbol: dict[str, dict[dt.date, Decimal]] = {
        "SPY": {d: _spy_close(i) for i, d in enumerate(SESSION_DATES)},
        "QQQ": {d: _qqq_close(i) for i, d in enumerate(SESSION_DATES)},
    }
    out: dict[str, Decimal] = {}
    for sym, closes in by_symbol.items():
        avail = [d for d in closes
                 if dt.datetime.combine(
                     d + dt.timedelta(days=1), dt.time(13, 30),
                     tzinfo=UTC) <= asof]
        if avail:
            out[sym] = closes[avail[-1]]
    return out


def _spy_closes_upto(asof: dt.datetime) -> list[Decimal]:
    out: list[Decimal] = []
    for i, d in enumerate(SESSION_DATES):
        if dt.datetime.combine(
                d + dt.timedelta(days=1), dt.time(13, 30),
                tzinfo=UTC) <= asof:
            out.append(_spy_close(i))
    return out


ASOF = dt.datetime.combine(SESSION_DATES[250], dt.time(21, 0), tzinfo=UTC)

BLEND_WEIGHTS = {"B1_buy_hold_50_50": 0.5,
                 "long_trend_200": 0.25, "vol_target_10": 0.25}


# ---------------------------------------------------------------------------
# 1. strategy exposures
# ---------------------------------------------------------------------------


class TestStrategyExposure:
    def test_b1_is_fixed_50_50(self, snapshot: Path):
        expo = strategy_exposure(
            "B1_buy_hold_50_50", spy_closes=_spy_closes_upto(ASOF),
            marks=_marks(ASOF))
        assert expo == {"SPY": Decimal("0.5"), "QQQ": Decimal("0.5")}

    def test_long_trend_in_uptrend_is_fully_invested(self, snapshot: Path):
        expo = strategy_exposure(
            "long_trend_200", spy_closes=_spy_closes_upto(ASOF),
            marks=_marks(ASOF))
        assert expo == {"SPY": Decimal("1")}   # fixture is a wiggly uptrend

    def test_long_trend_below_ma_is_cash(self):
        closes = [Decimal(str(200 - i)) for i in range(TREND_MA_DAYS + 5)]
        expo = strategy_exposure("long_trend_200", spy_closes=closes,
                                 marks={"SPY": closes[-1],
                                        "QQQ": Decimal("1")})
        assert expo == {}   # downtrend: no exposure, weight goes to cash

    def test_long_trend_insufficient_history_fails_closed(self):
        with pytest.raises(ValueError, match="BLEND_REFUSED"):
            strategy_exposure("long_trend_200",
                              spy_closes=[Decimal("100")] * 100,
                              marks={"SPY": Decimal("100"),
                                     "QQQ": Decimal("1")})

    def test_vol_target_in_band(self, snapshot: Path):
        expo = strategy_exposure(
            "vol_target_10", spy_closes=_spy_closes_upto(ASOF),
            marks=_marks(ASOF))
        assert set(expo) == {"SPY"}
        assert Decimal("0") < expo["SPY"] <= Decimal("1")

    def test_unknown_strategy_and_missing_marks_refused(self, snapshot: Path):
        marks = {"SPY": Decimal("100"), "QQQ": Decimal("50")}
        with pytest.raises(ValueError, match="unknown strategy"):
            strategy_exposure("not_a_strategy", spy_closes=[], marks=marks)
        with pytest.raises(ValueError, match="BLEND_REFUSED"):
            strategy_exposure("B1_buy_hold_50_50", spy_closes=[], marks={})


# ---------------------------------------------------------------------------
# 2. blend exposures + decision construction
# ---------------------------------------------------------------------------


class TestBlendExposuresAndDecision:
    def test_exposures_are_weighted_sum(self, snapshot: Path):
        expo = blend_exposures(BLEND_WEIGHTS, spy_closes=_spy_closes_upto(
            ASOF), marks=_marks(ASOF))
        b1 = strategy_exposure("B1_buy_hold_50_50",
                               spy_closes=_spy_closes_upto(ASOF),
                               marks=_marks(ASOF))
        vt = strategy_exposure("vol_target_10",
                               spy_closes=_spy_closes_upto(ASOF),
                               marks=_marks(ASOF))
        assert expo["QQQ"] == Decimal("0.5") * b1["QQQ"]
        assert expo["SPY"] == (Decimal("0.5") * b1["SPY"]
                               + Decimal("0.25") * Decimal("1")
                               + Decimal("0.25") * vt["SPY"])

    def test_decision_carries_version_source_and_weights(
            self, snapshot: Path):
        decision = build_blend_decision(
            BLEND_WEIGHTS, version="abc123", marks=_marks(ASOF),
            spy_closes=_spy_closes_upto(ASOF), asof=ASOF,
            source="forward_daily")
        assert decision.chosen_strategy_id == LEARNING_BLEND_ID
        assert "abc123" in decision.rationale
        assert "forward_daily" in decision.rationale
        assert "B1_buy_hold_50_50" in decision.rationale
        assert decision.target is not None
        assert decision.target.account_id == f"SHADOW-{LEARNING_BLEND_ID}"
        invested = sum((a.weight for a in decision.target.allocation),
                       Decimal(0))
        assert invested + decision.target.cash_weight == Decimal(1)
        assert decision.decision_hash   # canonical digest present
        again = build_blend_decision(
            BLEND_WEIGHTS, version="abc123", marks=_marks(ASOF),
            spy_closes=_spy_closes_upto(ASOF), asof=ASOF,
            source="forward_daily")
        assert again.decision_hash == decision.decision_hash  # deterministic

    def test_applied_weights_override_target_legs(self, snapshot: Path):
        marks = _marks(ASOF)
        pure = build_blend_decision(
            BLEND_WEIGHTS, version="v", marks=marks,
            spy_closes=_spy_closes_upto(ASOF), asof=ASOF)
        banded = build_blend_decision(
            BLEND_WEIGHTS, version="v", marks=marks,
            spy_closes=_spy_closes_upto(ASOF), asof=ASOF,
            applied_weights={"SPY": Decimal("0.30"),
                             "QQQ": Decimal("0.50")})
        pure_legs = {a.symbol: a.weight for a in pure.target.allocation}
        banded_legs = {a.symbol: a.weight for a in banded.target.allocation}
        assert banded_legs["SPY"] == Decimal("0.30") != pure_legs["SPY"]
        assert banded_legs["QQQ"] == Decimal("0.50") != pure_legs["QQQ"]
        # the pure blend weights are still disclosed in the rationale
        assert "B1_buy_hold_50_50" in banded.rationale

    def test_leverage_refused(self, snapshot: Path):
        with pytest.raises(ValueError, match="leverage|cash"):
            build_blend_decision(
                BLEND_WEIGHTS, version="v", marks=_marks(ASOF),
                spy_closes=_spy_closes_upto(ASOF), asof=ASOF,
                applied_weights={"SPY": Decimal("0.9"),
                                 "QQQ": Decimal("0.9")})

    def test_target_sums_to_exactly_one_with_subquantum_legs(
            self, snapshot: Path):
        """2026-12-07 production failure replay: legs finer than the
        engine's 1e-8 weight quantum must be quantized at construction
        (the contract rebalance.py already declares), so freezing the
        decision into a pending and rebuilding it at the next open
        cannot round cash UP past an exact sum of 1 — the unquantized
        chain produced sum 1.000000004 and TargetPortfolio refused it
        (blend sessions 2026-12-02/12-03, INFRA_FAILURE exit 5)."""
        messy = {"SPY": Decimal("0.5611983641234"),
                 "QQQ": Decimal("0.17461250004")}
        decision = build_blend_decision(
            BLEND_WEIGHTS, version="v", marks=_marks(ASOF),
            spy_closes=_spy_closes_upto(ASOF), asof=ASOF,
            applied_weights=messy)
        legs = {a.symbol: a.weight for a in decision.target.allocation}
        invested = sum(legs.values(), Decimal(0))
        assert invested + decision.target.cash_weight == Decimal(1)
        assert decision.target.cash_weight >= 0
        quantum = Decimal("0.00000001")
        for w in legs.values():
            scaled = w / quantum
            assert scaled == scaled.to_integral_value()


# ---------------------------------------------------------------------------
# 3. causal application stream
# ---------------------------------------------------------------------------


class TestCausalStream:
    VERSIONS = [
        {"version": "v1", "train_end": "2024-03-01",
         "weights": {"B1_buy_hold_50_50": 1.0}},
        {"version": "v2", "train_end": "2024-03-15",
         "weights": {"B1_buy_hold_50_50": 0.5, "long_trend_200": 0.5}},
    ]
    STREAMS = {
        "B1_buy_hold_50_50": [(dt.date(2024, 3, 1), 0.001),
                              (dt.date(2024, 3, 10), 0.002),
                              (dt.date(2024, 3, 20), -0.001)],
        "long_trend_200": [(dt.date(2024, 3, 1), 0.003),
                           (dt.date(2024, 3, 10), -0.002),
                           (dt.date(2024, 3, 20), 0.004)],
    }

    def test_dates_before_first_train_end_are_skipped(self):
        stream = causal_blend_stream(self.STREAMS, self.VERSIONS)
        dates = [d for d, _ in stream]
        assert dt.date(2024, 3, 1) not in dates   # no version active yet
        assert dt.date(2024, 3, 10) in dates
        assert dt.date(2024, 3, 20) in dates

    def test_active_version_is_the_latest_strictly_before(self):
        assert active_version_for(
            self.VERSIONS, dt.date(2024, 3, 10))["version"] == "v1"
        assert active_version_for(
            self.VERSIONS, dt.date(2024, 3, 20))["version"] == "v2"
        assert active_version_for(self.VERSIONS,
                                  dt.date(2024, 2, 1)) is None

    def test_blend_uses_the_active_version_weights(self):
        stream = dict(causal_blend_stream(self.STREAMS, self.VERSIONS))
        # 2024-03-10: v1 active (B1 only) -> 0.002
        assert stream[dt.date(2024, 3, 10)] == pytest.approx(0.002)
        # 2024-03-20: v2 active -> 0.5*-0.001 + 0.5*0.004
        assert stream[dt.date(2024, 3, 20)] == pytest.approx(0.0015)

    def test_empty_register_gives_empty_stream(self):
        assert causal_blend_stream(self.STREAMS, []) == []


# ---------------------------------------------------------------------------
# 4. scripts/run_learning_shadow.py — the CLI entry
# ---------------------------------------------------------------------------

VERSION_TRAIN_END = dt.date(2024, 6, 1)
REGISTER_VERSION = version_hash(LEARNING_METHOD, VERSION_TRAIN_END,
                                BLEND_WEIGHTS)


def _write_register(versions_path: Path, *, entries: list[dict] | None = None
                    ) -> None:
    entries = entries if entries is not None else [{
        "version": REGISTER_VERSION,
        "method": LEARNING_METHOD,
        "train_end": VERSION_TRAIN_END.isoformat(),
        "data_cutoff": VERSION_TRAIN_END.isoformat(),
        "weights": BLEND_WEIGHTS,
        "applied_days": 20,
        "source": "historical_replay",
        "created_at": "2026-12-01T00:00:00+00:00",
    }]
    versions_path.parent.mkdir(parents=True, exist_ok=True)
    versions_path.write_text(json.dumps({
        "schema": "learning_versions_v1",
        "learning_method": LEARNING_METHOD,
        "versions": entries,
        "last_train_end": entries[-1]["train_end"],
        "last_version": entries[-1]["version"],
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class TestRunLearningShadow:
    def _argv(self, snapshot: Path, tmp_path: Path, versions_path: Path
              ) -> list[str]:
        # EVERY production-defaulted sink is redirected: --challenger-state
        # and --degradation-state both default to C:\shutu ledgers — the
        # 2026-12-01..04 pollution came exactly from omitting the latter
        # (TEST_PRODUCTION_ISOLATION_GATE).
        return ["--snapshot-dir", str(snapshot),
                "--asof", ASOF.isoformat(),
                "--versions-file", str(versions_path),
                "--state-root", str(tmp_path / "state" / "shadow"),
                "--output-root", str(tmp_path / "runs"),
                "--challenger-state", str(tmp_path / "challenger.json"),
                "--degradation-state",
                str(tmp_path / "learning" / "degradation_daily.json"),
                "--today", SNAPSHOT_LAST_SESSION.isoformat()]

    def test_untrained_writes_nothing_and_exits_zero(
            self, snapshot: Path, tmp_path: Path, capsys):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        code = main(self._argv(snapshot, tmp_path, versions_path))
        assert code == 0
        out = capsys.readouterr().out
        assert "NO_REGISTERED_VERSION" in out
        assert not (tmp_path / "state" / "shadow" / "learning_blend").exists()
        assert not (tmp_path / "runs" / "learning_blend.json").exists()

    def test_trained_run_applies_through_independent_state_dir(
            self, snapshot: Path, tmp_path: Path, capsys):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        code = main(self._argv(snapshot, tmp_path, versions_path))
        assert code == 0
        out = capsys.readouterr().out
        assert "learning_blend" in out
        # the account's own state dir (independent DailyWorkflow state)
        state_dir = tmp_path / "state" / "shadow" / "learning_blend"
        assert (state_dir / "daily_state.json").is_file()
        # aggregate output honestly discloses version, source and ledger
        aggregate = json.loads(
            (tmp_path / "runs" / "learning_blend.json").read_text(
                encoding="utf-8"))
        assert aggregate["version"] == REGISTER_VERSION
        assert aggregate["source"] == "historical_replay"
        assert aggregate["ledger_ok"] is True
        assert aggregate["decision"]["strategy_id"] == LEARNING_BLEND_ID
        assert REGISTER_VERSION in aggregate["decision"]["rationale"]
        # per-day summary file also written
        day_dir = tmp_path / "runs" / "learning_blend" / \
            ASOF.date().isoformat()
        assert (day_dir / "learning_shadow_summary.json").is_file()

    def test_decision_is_pending_never_same_stamp_fill(
            self, snapshot: Path, tmp_path: Path):
        """The blend decision made at ``asof`` stays PENDING (no
        same-stamp execution) — ordinary deferred semantics."""
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        assert main(self._argv(snapshot, tmp_path, versions_path)) == 0
        aggregate = json.loads(
            (tmp_path / "runs" / "learning_blend.json").read_text(
                encoding="utf-8"))
        assert aggregate["action"] == "PENDING"

    def test_second_run_is_idempotent_same_session(
            self, snapshot: Path, tmp_path: Path):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        assert main(self._argv(snapshot, tmp_path, versions_path)) == 0
        first = (tmp_path / "runs" / "learning_blend.json").read_text(
            encoding="utf-8")
        assert main(self._argv(snapshot, tmp_path, versions_path)) == 0
        aggregate = json.loads(
            (tmp_path / "runs" / "learning_blend.json").read_text(
                encoding="utf-8"))
        assert aggregate["idempotent_replay"] is True
        assert first   # output still honest on the replay

    def test_daily_degradation_mounted_fail_soft_and_recorded(
            self, snapshot: Path, tmp_path: Path, capsys):
        """R6 Phase 3: the run also drives the DAILY degradation
        watchdog (decoupled from the learning cycle). With one markable
        session the verdict is honestly NOT_EVALUABLE — recorded to the
        daily file, never fabricated into OK; a watchdog failure is
        fail-soft and never fails the shadow account."""
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        degradation_state = tmp_path / "learning" / "degradation_daily.json"
        argv = self._argv(snapshot, tmp_path, versions_path)
        argv += ["--degradation-state", str(degradation_state)]
        assert main(argv) == 0
        aggregate = json.loads(
            (tmp_path / "runs" / "learning_blend.json").read_text(
                encoding="utf-8"))
        daily = aggregate["degradation_daily"]
        assert daily["status"] == "NOT_EVALUABLE"
        assert "EMPTY_SHADOW_STREAM" in daily["reason"]
        on_disk = json.loads(degradation_state.read_text(encoding="utf-8"))
        assert on_disk["schema"] == "learning_degradation_daily_v1"
        assert on_disk["entries"][0]["evaluated_at"]

    def test_daily_degradation_skippable(
            self, snapshot: Path, tmp_path: Path, capsys):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        degradation_state = tmp_path / "learning" / "degradation_daily.json"
        argv = self._argv(snapshot, tmp_path, versions_path)
        argv += ["--skip-degradation"]
        assert main(argv) == 0
        aggregate = json.loads(
            (tmp_path / "runs" / "learning_blend.json").read_text(
                encoding="utf-8"))
        assert aggregate["degradation_daily"] == {"skipped": True}
        assert not degradation_state.exists()

    def test_challenger_receives_repo_root_by_default(
            self, snapshot: Path, tmp_path: Path,
            monkeypatch: pytest.MonkeyPatch):
        """2026-12-07 production failure: the wrapper never passes
        --repo-root, so run_challenger_evaluation received
        ``repo_root=None`` and died on ``os.fspath(NoneType)`` —
        masked only by the fail-soft handler, so every blend session's
        challenger update silently failed. The script must default to
        its own REPO_ROOT."""
        import run_learning_shadow as rls
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        captured: dict[str, object] = {}
        monkeypatch.setattr(
            rls, "run_challenger_evaluation",
            lambda **kw: (captured.update(kw),
                          {"status": "INSUFFICIENT_DATA"})[1])
        argv = self._argv(snapshot, tmp_path, versions_path)
        argv += ["--skip-degradation"]
        rls.main(argv)
        assert captured.get("repo_root") == rls.REPO_ROOT
        assert captured.get("today") == SNAPSHOT_LAST_SESSION

    def test_corrupt_register_is_infra_failure(
            self, snapshot: Path, tmp_path: Path):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        versions_path.parent.mkdir(parents=True, exist_ok=True)
        versions_path.write_text("{corrupt", encoding="utf-8")
        assert main(self._argv(snapshot, tmp_path, versions_path)) == 5

    def test_missing_mark_refused_as_infra(
            self, snapshot: Path, tmp_path: Path):
        from run_learning_shadow import main
        versions_path = tmp_path / "learning" / "versions.json"
        _write_register(versions_path)
        argv = self._argv(snapshot, tmp_path, versions_path)
        idx = argv.index("--asof")
        argv[idx + 1] = dt.datetime.combine(
            SESSION_DATES[0], dt.time(0, 0), tzinfo=UTC).isoformat()
        # asof before any bar availability: no SPY/QQQ marks -> fail closed
        assert main(argv) == 5
