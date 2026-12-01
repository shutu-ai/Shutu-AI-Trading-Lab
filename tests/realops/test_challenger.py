"""R6 B线 tests: Champion–Challenger competition (learning_blend vs the
fixed 70/30 core-satellite incumbent) on the SAME window's daily return
streams, recorded to the challenger state JSON — status only, never an
auto-promotion. Temp dirs + synthetic data; zero network."""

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
    CHALLENGER_ID,
    COMPARISON_WINDOW_DAYS,
    INCUMBENT_ID,
    STATUS_CHALLENGER_LEADING,
    STATUS_INCUMBENT_LEADING,
    STATUS_INSUFFICIENT_DATA,
    STATE_SCHEMA,
    ChallengerStateError,
    evaluate_challenger,
    incumbent_daily_returns,
    run_challenger_evaluation,
    update_challenger_state,
)
from trading_lab.strategy_learning.daily_loop import VersionsStateError  # noqa: E402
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


def _closes(values: list[float], start: dt.date = dt.date(2024, 1, 1)
            ) -> list[tuple[dt.date, Decimal]]:
    return [(start + dt.timedelta(days=i), Decimal(str(round(v, 4))))
            for i, v in enumerate(values)]


TODAY = dt.date(2026, 12, 1)


# ---------------------------------------------------------------------------
# 1. the incumbent rule stream (fixed 70/30 core-satellite)
# ---------------------------------------------------------------------------


class TestIncumbentStream:
    def test_calm_uptrend_keeps_satellite_invested(self):
        closes = [100 * (1.002 ** i) * (1 + 0.004 * math.sin(i / 2.0))
                  for i in range(40)]
        spy = _closes(closes)
        qqq = _closes([50 * (1.0015 ** i) for i in range(40)])
        stream = incumbent_daily_returns(spy, qqq)
        assert stream, "no returns computed"
        dates = [d for d, _ in stream]
        assert dates[0] > spy[0][0]          # starts after the first close
        assert all(r != 0.0 for _, r in stream)
        # positive drift: cumulative return is positive
        assert sum(r for _, r in stream) > 0

    def test_high_vol_segment_puts_satellite_in_cash(self):
        # calm 25 days, then violent +/-6% alternation (20d vol >> 25%)
        closes = [100 * (1 + 0.001 * math.sin(i)) for i in range(25)]
        closes += [100 * (1 + 0.06 * (1 if i % 2 == 0 else -1))
                   for i in range(20)]
        spy = _closes(closes)
        qqq = _closes([50.0] * 45)   # flat QQQ: ret_qqq == 0 everywhere
        stream = dict(incumbent_daily_returns(spy, qqq))
        # calm segment (index 21..24: all-calm trailing window) — the
        # satellite is INVESTED: exposure = 0.35 + 0.30 = 0.65 of SPY
        for i in range(21, 25):
            d = spy[i][0]
            ret_spy = math.log(float(spy[i][1]) / float(spy[i - 1][1]))
            assert stream[d] == pytest.approx(0.65 * ret_spy, abs=1e-12), i
        # wild segment (index >= 26: >= 2 wild returns in the window,
        # trailing vol >> 25%) — the satellite is CASH: exposure 0.35
        for i in range(27, 44):
            d = spy[i][0]
            ret_spy = math.log(float(spy[i][1]) / float(spy[i - 1][1]))
            assert stream[d] == pytest.approx(0.35 * ret_spy, abs=1e-12), i

    def test_misaligned_dates_use_common_dates_only(self):
        spy = _closes([100, 101, 102, 103])
        qqq = [(dt.date(2024, 1, 2), Decimal("50")),
               (dt.date(2024, 1, 3), Decimal("51")),
               (dt.date(2024, 1, 4), Decimal("52"))]
        stream = incumbent_daily_returns(spy, qqq)
        assert [d for d, _ in stream] == [dt.date(2024, 1, 3),
                                          dt.date(2024, 1, 4)]


# ---------------------------------------------------------------------------
# 2. the comparison verdict
# ---------------------------------------------------------------------------


class TestEvaluateChallenger:
    def test_challenger_leading_on_better_trailing_sharpe(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.002, -0.0005] * 12)
        incumbent = _stream(start, [-0.001, 0.0005] * 12)
        result = evaluate_challenger(challenger, incumbent, today=TODAY)
        assert result["status"] == STATUS_CHALLENGER_LEADING
        assert result["challenger_sharpe"] > result["incumbent_sharpe"]
        assert result["evaluation_days"] == COMPARISON_WINDOW_DAYS

    def test_incumbent_leading_on_better_trailing_sharpe(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [-0.001, 0.0002] * 12)
        incumbent = _stream(start, [0.0015, -0.0002] * 12)
        result = evaluate_challenger(challenger, incumbent, today=TODAY)
        assert result["status"] == STATUS_INCUMBENT_LEADING

    def test_tie_goes_to_the_incumbent(self):
        start = dt.date(2026, 1, 1)
        rets = [0.001, -0.0005] * 12
        result = evaluate_challenger(_stream(start, rets),
                                     _stream(start, rets), today=TODAY)
        assert result["status"] == STATUS_INCUMBENT_LEADING

    def test_short_history_is_insufficient_never_fabricated(self):
        start = dt.date(2026, 1, 1)
        challenger = _stream(start, [0.002] * (COMPARISON_WINDOW_DAYS - 1))
        incumbent = _stream(start, [-0.001] * (COMPARISON_WINDOW_DAYS - 1))
        result = evaluate_challenger(challenger, incumbent, today=TODAY)
        assert result["status"] == STATUS_INSUFFICIENT_DATA
        assert result["evaluation_days"] == COMPARISON_WINDOW_DAYS - 1
        assert result["challenger_sharpe"] is None
        assert result["incumbent_sharpe"] is None
        assert "COMPARISON_WINDOW_DAYS - 1" in result["reason"] or \
            str(COMPARISON_WINDOW_DAYS - 1) in result["reason"]

    def test_disjoint_dates_are_insufficient(self):
        result = evaluate_challenger(_stream(dt.date(2026, 1, 1), [0.001] * 25),
                                     _stream(dt.date(2027, 1, 1), [0.001] * 25),
                                     today=TODAY)
        assert result["status"] == STATUS_INSUFFICIENT_DATA

    def test_only_the_trailing_window_is_compared(self):
        start = dt.date(2026, 1, 1)
        # challenger terrible for 30 days, then a strong final stretch;
        # the verdict must come from the trailing 20 days ONLY
        challenger = _stream(start, [-0.002] * 30 + [0.002, 0.001] * 13)
        incumbent = _stream(start, [0.001, -0.0002] * 28)
        result = evaluate_challenger(challenger, incumbent, today=TODAY)
        assert result["status"] == STATUS_CHALLENGER_LEADING
        # the comparison window is the trailing 20 COMMON trading days
        common = sorted({d for d, _ in challenger}
                         & {d for d, _ in incumbent})
        assert result["comparison_window"][1] == common[-1].isoformat()
        assert result["comparison_window"][0] == common[-20].isoformat()


# ---------------------------------------------------------------------------
# 3. the state JSON (record only — promotion prohibited)
# ---------------------------------------------------------------------------


class TestChallengerState:
    def test_state_written_with_status_and_promotion_prohibition(
            self, tmp_path: Path):
        start = dt.date(2026, 1, 1)
        evaluation = evaluate_challenger(
            _stream(start, [0.002, -0.0005] * 12),
            _stream(start, [-0.001, 0.0005] * 12), today=TODAY)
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
        assert "no auto-promotion" in payload["promotion"].lower() or \
            "never" in payload["promotion"].lower() or \
            "operator" in payload["promotion"].lower()
        on_disk = json.loads(state_path.read_text(encoding="utf-8"))
        assert on_disk == payload
        assert len(payload["history"]) == 1

    def test_history_accumulates_and_is_capped(self, tmp_path: Path):
        start = dt.date(2026, 1, 1)
        state_path = tmp_path / "challenger.json"
        for i in range(4):
            evaluation = evaluate_challenger(
                _stream(start, [0.001 + i * 0.0001] * 25),
                _stream(start, [0.0005] * 25), today=TODAY)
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
# 4. the orchestrator over a real snapshot + version register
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
