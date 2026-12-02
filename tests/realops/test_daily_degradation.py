"""R6 B线 Phase 3 tests: DAILY degradation detection — every trading day
the CURRENT ACTIVE version is evaluated against the preregistered
watchdog rules over the SHADOW ACCOUNT's own application-period return
stream (state\\shadow\\learning_blend engine flow), DECOUPLED from the
learning cycle: a verdict never waits for a new version to appear.

Honesty (repo discipline §7): NOT_EVALUABLE is a real verdict recorded
with its reason — never silently mapped to OK; results append to
state\\learning\\degradation_daily.json (append-style, newest first,
evaluated_at on every entry). Temp dirs + synthetic state files; zero
network, zero A-line modification.
"""

from __future__ import annotations

import datetime as dt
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

from trading_lab.strategy_learning.daily_degradation import (  # noqa: E402
    DEGRADATION_DAILY_SCHEMA,
    HISTORY_CAP,
    STATUS_NOT_EVALUABLE,
    DegradationStateError,
    evaluate_daily_degradation,
    run_daily_degradation,
    shadow_daily_returns,
    shadow_equity_stamps,
    update_degradation_daily_state,
)
from trading_lab.strategy_learning.degradation import (  # noqa: E402
    STATUS_DEGRADED,
    STATUS_OK,
)
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    LEARNING_METHOD,
    version_hash,
)

UTC = dt.timezone.utc
TODAY = dt.date(2026, 12, 1)
WEIGHTS = {"B1_buy_hold_50_50": 0.5, "long_trend_200": 0.25,
           "vol_target_10": 0.25}


# ---------------------------------------------------------------------------
# synthetic shadow-account state (the engine-flow shape the real account
# writes: completed_cycles records with session_date + equity strings)
# ---------------------------------------------------------------------------


def _equity_series(n: int, *, drift: float, wiggle: float = 0.0,
                   start: dt.date = dt.date(2026, 9, 1)) -> list[Decimal]:
    return [Decimal(str(round(
        100000 * math.exp(drift * i + wiggle * math.sin(i / 2.3)), 2)))
        for i in range(n)]


def _cycles(equities: list[Decimal],
            start: dt.date = dt.date(2026, 9, 1)) -> list[dict]:
    """Completed-cycle records shaped exactly like DailyWorkflow writes
    them (session_date + equity as strings; a blocked cycle carries no
    equity and must be skipped, never guessed into the stream)."""
    out: list[dict] = []
    for i, eq in enumerate(equities):
        out.append({
            "cycle_id": f"c{i}", "session_date":
                (start + dt.timedelta(days=i)).isoformat(),
            "action": "NO_TRADE", "equity": str(eq),
            "cash": str(eq * Decimal("0.1")),
            "positions": {"SPY": "1"},
        })
    out.append({"cycle_id": "blocked", "session_date":
                (start + dt.timedelta(days=len(equities))).isoformat(),
                "action": "CALENDAR_BLOCKED", "equity": None})
    return out


def _write_shadow_state(shadow_dir: Path, cycles: list[dict]) -> Path:
    shadow_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow_version": "daily_workflow_v1",
        "halted": None,
        "processed_sessions": [c["session_date"] for c in cycles
                               if c.get("session_date")],
        "pending": [],
        "completed_cycles": cycles,
        "blocked_cycles": [],
        "cycle_counter": len(cycles),
    }
    path = shadow_dir / "daily_state.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    return path


def _write_register(versions_path: Path, entries: list[dict]) -> None:
    versions_path.parent.mkdir(parents=True, exist_ok=True)
    versions_path.write_text(json.dumps({
        "schema": "learning_versions_v1",
        "learning_method": LEARNING_METHOD,
        "versions": entries,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _entry(train_end: dt.date, weights: dict | None = None) -> dict:
    w = weights if weights is not None else WEIGHTS
    return {"version": version_hash(LEARNING_METHOD, train_end, w),
            "method": LEARNING_METHOD, "train_end": train_end.isoformat(),
            "weights": w, "applied_days": 20, "source": "forward_daily"}


# ---------------------------------------------------------------------------
# 1. the shadow engine-flow stream
# ---------------------------------------------------------------------------


class TestShadowStream:
    def test_equity_stamps_parse_completed_cycles_only(self):
        equities = _equity_series(5, drift=0.001)
        cycles = _cycles(equities)
        stamps = shadow_equity_stamps({"completed_cycles": cycles})
        assert len(stamps) == 5   # the blocked cycle (equity None) is out
        assert stamps[0][0] == dt.date(2026, 9, 1)
        assert stamps[0][1] == equities[0]
        assert stamps[-1][0] == dt.date(2026, 9, 5)

    def test_stamps_are_sorted_and_deduplicated(self):
        eq = _equity_series(3, drift=0.001)
        cycles = _cycles(eq)
        reversed_cycles = [cycles[2], cycles[0], cycles[1], cycles[2]]
        stamps = shadow_equity_stamps({"completed_cycles": reversed_cycles})
        dates = [d for d, _ in stamps]
        assert dates == sorted(set(dates))

    def test_missing_or_malformed_state_fails_closed(self, tmp_path: Path):
        with pytest.raises(DegradationStateError):
            shadow_daily_returns(tmp_path / "absent_state_dir")
        corrupt = tmp_path / "corrupt"
        corrupt.mkdir()
        (corrupt / "daily_state.json").write_text("{nope", encoding="utf-8")
        with pytest.raises(DegradationStateError):
            shadow_daily_returns(corrupt)

    def test_daily_returns_are_log_returns(self):
        eq = _equity_series(6, drift=0.001)
        stream = shadow_daily_returns(_state_dir_with(eq))
        assert len(stream) == 5
        for (d, r), e0, e1 in zip(stream, eq, eq[1:]):
            assert r == pytest.approx(math.log(float(e1) / float(e0)))


def _state_dir_with(equities: list[Decimal]) -> Path:
    import tempfile
    d = Path(tempfile.mkdtemp()) / "learning_blend"
    _write_shadow_state(d, _cycles(equities))
    return d


# ---------------------------------------------------------------------------
# 2. the daily evaluation (pure) — decoupled from the learning cycle
# ---------------------------------------------------------------------------


class TestEvaluateDailyDegradation:
    def test_single_version_still_evaluated_no_new_version_required(self):
        """THE decoupling property: ONE registered version + a healthy
        shadow stream yields a verdict — the daily watchdog never waits
        for a new version (unlike the register watchdog, which needs a
        closed application period)."""
        equities = _equity_series(45, drift=0.001, wiggle=0.004)
        stream = shadow_daily_returns(_state_dir_with(equities))
        versions = [_entry(dt.date(2026, 8, 31))]   # active on all days
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["status"] in (STATUS_OK, STATUS_DEGRADED)
        assert result["status"] != STATUS_NOT_EVALUABLE
        assert result["version"] == versions[0]["version"]
        assert result["applied_days"] == len(stream)
        assert result["evaluated_at"]

    def test_healthy_stream_is_ok(self):
        equities = _equity_series(45, drift=0.001, wiggle=0.004)
        stream = shadow_daily_returns(_state_dir_with(equities))
        versions = [_entry(dt.date(2026, 8, 31))]
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["status"] == STATUS_OK
        assert result["reasons"] == []
        # the Sharpe-streak rule was fully judged; the drawdown rule has
        # no previous-version baseline yet — disclosed, never passed
        # silently
        assert len(result["rules_not_evaluable"]) == 1
        assert "DRAWDOWN_EXCEEDS_PREVIOUS" in result["rules_not_evaluable"][0]
        assert result["applied_window"] == [stream[0][0].isoformat(),
                                            stream[-1][0].isoformat()]

    def test_declining_stream_fires_degraded(self):
        equities = _equity_series(45, drift=-0.004)
        stream = shadow_daily_returns(_state_dir_with(equities))
        versions = [_entry(dt.date(2026, 8, 31))]
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["status"] == STATUS_DEGRADED
        assert any("NEGATIVE_SHARPE_STREAK" in r for r in result["reasons"])

    def test_drawdown_rule_uses_previous_version_baseline(self):
        baseline = _equity_series(20, drift=0.0005)   # tiny drawdown
        deep = _equity_series(45, drift=-0.002, wiggle=0.02)
        # one version active per period (v1 then v2, both after v1's cut)
        all_eq = baseline + deep
        stream = shadow_daily_returns(_state_dir_with(all_eq))
        cut1 = dt.date(2026, 8, 31)
        cut2 = dt.date(2026, 9, 1) + dt.timedelta(days=len(baseline) - 1)
        versions = [_entry(cut1), _entry(cut2, weights={
            "B1_buy_hold_50_50": 0.4, "long_trend_200": 0.3,
            "vol_target_10": 0.3})]
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["status"] == STATUS_DEGRADED
        assert any("DRAWDOWN_EXCEEDS_PREVIOUS" in r
                   for r in result["reasons"])
        assert result["version"] == versions[1]["version"]

    def test_short_stream_with_every_rule_unevaluable_is_not_evaluable(
            self):
        equities = _equity_series(10, drift=0.001)
        stream = shadow_daily_returns(_state_dir_with(equities))
        versions = [_entry(dt.date(2026, 8, 31))]   # no baseline either
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["status"] == STATUS_NOT_EVALUABLE
        assert len(result["rules_not_evaluable"]) == 2   # both rules out
        assert result["reasons"] == []   # never a fabricated failure

    def test_no_active_version_is_not_evaluable(self):
        equities = _equity_series(45, drift=0.001)
        stream = shadow_daily_returns(_state_dir_with(equities))
        result = evaluate_daily_degradation(stream, [], today=TODAY)
        assert result["status"] == STATUS_NOT_EVALUABLE
        assert "NO_ACTIVE_VERSION" in result["reason"]
        assert result["version"] is None

    def test_stream_beyond_the_declared_clock_is_refused(self):
        equities = _equity_series(45, drift=0.001)
        stream = shadow_daily_returns(_state_dir_with(equities))
        future = stream[-1][0] - dt.timedelta(days=1)
        with pytest.raises(ValueError, match="beyond the declared date"):
            evaluate_daily_degradation(stream, [], today=future)

    def test_stream_dates_before_active_version_are_excluded(self):
        """Days before the active version's train_end belong to no
        version — the application period starts at the version, and the
        stream's pre-version dates are never folded into its verdict."""
        equities = _equity_series(45, drift=0.001, wiggle=0.004)
        stream = shadow_daily_returns(_state_dir_with(equities))
        late_cut = stream[20][0]   # version active only on the tail
        versions = [_entry(late_cut)]
        result = evaluate_daily_degradation(stream, versions, today=TODAY)
        assert result["applied_days"] == len(stream) - 21
        assert result["applied_window"][0] == stream[21][0].isoformat()


# ---------------------------------------------------------------------------
# 3. the state file (append-style; evaluated_at on every entry)
# ---------------------------------------------------------------------------


class TestDegradationDailyState:
    def _evaluation(self, status: str, **over) -> dict:
        base = {"status": status, "reason": "r", "reasons": [],
                "version": "v" * 16, "applied_days": 40,
                "applied_window": ["2026-09-01", "2026-10-20"],
                "stream_last_session": "2026-10-20",
                "rules_not_evaluable": [], "evaluated_at":
                    "2026-12-01T00:00:00+00:00"}
        base.update(over)
        return base

    def test_appends_newest_first_with_schema_and_evaluated_at(
            self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        state = update_degradation_daily_state(
            self._evaluation(STATUS_OK), state_path=path, today=TODAY)
        assert state["schema"] == DEGRADATION_DAILY_SCHEMA
        assert state["as_of"] == TODAY.isoformat()
        assert len(state["entries"]) == 1
        assert state["entries"][0]["evaluated_at"]
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        assert on_disk == state

    def test_same_day_same_stream_rerun_replaces_not_duplicates(
            self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        update_degradation_daily_state(self._evaluation(STATUS_OK),
                                       state_path=path, today=TODAY)
        state = update_degradation_daily_state(
            self._evaluation(STATUS_OK, evaluated_at="later"),
            state_path=path, today=TODAY)
        assert len(state["entries"]) == 1
        assert state["entries"][0]["evaluated_at"] == "later"

    def test_next_day_appends_a_distinct_entry(self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        update_degradation_daily_state(self._evaluation(STATUS_OK),
                                       state_path=path, today=TODAY)
        tomorrow = TODAY + dt.timedelta(days=1)
        state = update_degradation_daily_state(
            self._evaluation(STATUS_OK, stream_last_session="2026-10-21"),
            state_path=path, today=tomorrow)
        assert len(state["entries"]) == 2
        assert state["entries"][0]["status"] == STATUS_OK
        assert state["as_of"] == tomorrow.isoformat()

    def test_history_is_capped_newest_kept(self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        for i in range(HISTORY_CAP + 5):
            day = TODAY + dt.timedelta(days=i)
            update_degradation_daily_state(
                self._evaluation(STATUS_OK, stream_last_session=f"d{i}"),
                state_path=path, today=day)
        state = json.loads(path.read_text(encoding="utf-8"))
        assert len(state["entries"]) == HISTORY_CAP

    def test_corrupt_state_file_fails_closed(self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        path.write_text("{corrupt", encoding="utf-8")
        with pytest.raises(DegradationStateError):
            update_degradation_daily_state(self._evaluation(STATUS_OK),
                                           state_path=path, today=TODAY)

    def test_schema_drift_fails_closed(self, tmp_path: Path):
        path = tmp_path / "degradation_daily.json"
        path.write_text(json.dumps({"schema": "some_other_v9"}),
                        encoding="utf-8")
        with pytest.raises(DegradationStateError):
            update_degradation_daily_state(self._evaluation(STATUS_OK),
                                           state_path=path, today=TODAY)


# ---------------------------------------------------------------------------
# 4. the orchestrator (shadow state + register -> verdict -> file)
# ---------------------------------------------------------------------------


class TestRunDailyDegradation:
    def test_end_to_end_healthy_account_ok_entry_written(
            self, tmp_path: Path):
        shadow_dir = tmp_path / "state" / "shadow" / "learning_blend"
        _write_shadow_state(shadow_dir, _cycles(
            _equity_series(45, drift=0.001, wiggle=0.004)))
        versions_path = tmp_path / "state" / "learning" / "versions.json"
        _write_register(versions_path, [_entry(dt.date(2026, 8, 31))])
        state_path = tmp_path / "state" / "learning" / "degradation_daily.json"
        state = run_daily_degradation(
            shadow_state_dir=shadow_dir, versions_path=versions_path,
            state_path=state_path, today=TODAY)
        assert state["status"] == STATUS_OK
        assert state["version"]
        assert state_path.is_file()
        on_disk = json.loads(state_path.read_text(encoding="utf-8"))
        assert on_disk["entries"][0]["status"] == STATUS_OK

    def test_untrained_register_is_not_evaluable_and_recorded(
            self, tmp_path: Path):
        shadow_dir = tmp_path / "state" / "shadow" / "learning_blend"
        _write_shadow_state(shadow_dir, _cycles(
            _equity_series(45, drift=0.001, wiggle=0.004)))
        versions_path = tmp_path / "state" / "learning" / "versions.json"
        state_path = tmp_path / "state" / "learning" / "degradation_daily.json"
        state = run_daily_degradation(
            shadow_state_dir=shadow_dir, versions_path=versions_path,
            state_path=state_path, today=TODAY)
        assert state["status"] == STATUS_NOT_EVALUABLE
        assert "NO_ACTIVE_VERSION" in state["reason"]
        assert state_path.is_file()   # the honest record is still written

    def test_missing_shadow_account_is_not_evaluable_and_recorded(
            self, tmp_path: Path):
        versions_path = tmp_path / "state" / "learning" / "versions.json"
        _write_register(versions_path, [_entry(dt.date(2026, 8, 31))])
        state_path = tmp_path / "state" / "learning" / "degradation_daily.json"
        state = run_daily_degradation(
            shadow_state_dir=tmp_path / "state" / "shadow" / "learning_blend",
            versions_path=versions_path, state_path=state_path, today=TODAY)
        assert state["status"] == STATUS_NOT_EVALUABLE
        assert "NO_SHADOW" in state["reason"]

    def test_stream_beyond_clock_refused_whole_run(self, tmp_path: Path):
        shadow_dir = tmp_path / "state" / "shadow" / "learning_blend"
        _write_shadow_state(shadow_dir, _cycles(
            _equity_series(45, drift=0.001, wiggle=0.004)))
        versions_path = tmp_path / "state" / "learning" / "versions.json"
        _write_register(versions_path, [_entry(dt.date(2026, 8, 31))])
        with pytest.raises(ValueError):
            run_daily_degradation(
                shadow_state_dir=shadow_dir, versions_path=versions_path,
                state_path=tmp_path / "degradation_daily.json",
                today=dt.date(2026, 9, 10))
