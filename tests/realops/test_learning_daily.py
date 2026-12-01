"""R6 B线 integration tests: continuous learning wired into the daily flow.

Covers the four delivered behaviors with temp dirs + synthetic small data
(collector-shaped probe snapshot, zero network):

1. Trigger boundary (evaluate_trigger): 27/28/29/30-day gaps and the
   never-trained case — DUE only at >= 28 days since the last recorded
   training cutoff; NOT_DUE always carries the real days-remaining.
2. Version generation (daily_loop.run_daily_learning): DUE runs the
   run_c_learning_replay.py method over the snapshot, writes the version
   register (versions.json) plus one standalone JSON per version (hash,
   train_end, weights, data cutoff); re-runs are idempotent (same data
   reproduces the same hashes — nothing appended, honestly reported) and
   a NOT_DUE day writes nothing at all.
3. Degradation detection (degradation.evaluate_degradation): the
   preregistered two rules fire / do not fire as declared; an
   un-evaluable rule is recorded, never silently passed.
4. Lifecycle (lifecycle): the five-state machine accepts only the legal
   linear chain with code-checkable entry conditions; skips, repeats,
   backward moves, fabricated forward records and unmet evidence are
   rejected; the persisted state file round-trips and fails closed on
   corruption.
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
from trading_lab.strategy_learning import daily_loop  # noqa: E402
from trading_lab.strategy_learning.degradation import (  # noqa: E402
    evaluate_degradation,
)
from trading_lab.strategy_learning.lifecycle import (  # noqa: E402
    LifecycleError,
    LifecycleMachine,
    INITIAL_STATE,
    MIN_EVALUATION_DAYS,
    STATES,
    load_machine,
    save_machine,
)
from trading_lab.strategy_learning.trigger import evaluate_trigger  # noqa: E402
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    LEARNING_METHOD,
    learn_weights,
    version_hash,
)

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# synthetic collector-shaped probe snapshot (offline fixture data)
# ---------------------------------------------------------------------------

N_SESSIONS = 120
SESSION_DATES = [dt.date(2024, 1, 2) + dt.timedelta(days=i)
                 for i in range(N_SESSIONS)]
SNAPSHOT_LAST_SESSION = SESSION_DATES[-1]


def _spy_close(i: int) -> Decimal:
    """Deterministic wiggly uptrend (non-zero dispersion in every
    trailing window — the vol-target leg needs it)."""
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
    """Write a collector-shaped namespace root (manifest + per-symbol
    bars.jsonl with real hashes), exactly like the V0.2 probe output."""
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


def _versions_paths(tmp_path: Path) -> tuple[Path, Path]:
    state_dir = tmp_path / "learning_state"
    return state_dir / "versions.json", state_dir / "versions"


# ---------------------------------------------------------------------------
# 1. trigger boundaries
# ---------------------------------------------------------------------------


class TestTriggerBoundaries:
    TODAY = dt.date(2026, 12, 15)

    def test_never_trained_is_due(self):
        v = evaluate_trigger(self.TODAY, None)
        assert v["verdict"] == "DUE"
        assert "NEVER_TRAINED" in v["reason"]

    def test_27_days_not_due_with_days_remaining(self):
        last = self.TODAY - dt.timedelta(days=27)
        v = evaluate_trigger(self.TODAY, last)
        assert v["verdict"] == "NOT_DUE"
        assert "MONTHLY_BATCH_NOT_DUE" in v["reason"]
        assert "next due in 1d" in v["reason"]

    def test_28_days_is_due(self):
        last = self.TODAY - dt.timedelta(days=28)
        v = evaluate_trigger(self.TODAY, last)
        assert v["verdict"] == "DUE"
        assert "MONTHLY_BATCH_DUE:28d" in v["reason"]

    def test_29_and_30_days_are_due(self):
        for gap in (29, 30):
            v = evaluate_trigger(
                self.TODAY, self.TODAY - dt.timedelta(days=gap))
            assert v["verdict"] == "DUE", gap
            assert f"MONTHLY_BATCH_DUE:{gap}d" in v["reason"]


# ---------------------------------------------------------------------------
# 2. daily loop: DUE path, idempotency, NOT_DUE honesty
# ---------------------------------------------------------------------------


class TestDailyLearning:
    def test_due_run_generates_register_and_per_version_files(
            self, snapshot: Path, tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        result = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert result["verdict"] == "DUE"
        assert result["outcome"] == "NEW_VERSIONS"
        assert result["wrote_versions"] is True

        state = json.loads(versions_path.read_text(encoding="utf-8"))
        assert state["schema"] == daily_loop.VERSIONS_SCHEMA
        versions = state["versions"]
        assert len(versions) >= 1
        assert len(versions) == result["versions_recorded"]
        # register is chronological and the header mirrors the newest
        train_ends = [dt.date.fromisoformat(v["train_end"])
                      for v in versions]
        assert train_ends == sorted(train_ends)
        assert state["last_train_end"] == train_ends[-1].isoformat()
        assert state["last_version"] == versions[-1]["version"]
        # the newest version's hash is the real version identity
        newest = versions[-1]
        assert newest["version"] == version_hash(
            LEARNING_METHOD, dt.date.fromisoformat(newest["train_end"]),
            newest["weights"])
        # the newest train cutoff is strictly before the snapshot end
        # (strictly-trailing training data — never the same session)
        assert dt.date.fromisoformat(
            newest["train_end"]) < SNAPSHOT_LAST_SESSION
        # exactly one standalone JSON per recorded version, with the
        # required fields (hash, train_end, weights, data cutoff)
        for record in versions:
            path = versions_dir / f"{record['version']}.json"
            assert path.is_file(), record["version"]
            payload = json.loads(path.read_text(encoding="utf-8"))
            assert payload["version"] == record["version"]
            assert payload["train_end"] == record["train_end"]
            assert payload["weights"] == record["weights"]
            assert payload["data_cutoff"] == record["train_end"]

    def test_rerun_same_data_is_idempotent(self, snapshot: Path,
                                           tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        first = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert first["outcome"] == "NEW_VERSIONS"
        state_after_first = versions_path.read_text(encoding="utf-8")

        # The training cutoff recorded in the register is the last
        # month-boundary train_end (strictly trailing), NOT the snapshot
        # end — so the re-run can still be DUE. It retrains on the SAME
        # snapshot, reproduces only already-recorded version hashes, and
        # appends nothing (idempotent), honestly reported.
        second = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert second["verdict"] == "DUE"
        assert second["outcome"] == "NO_NEW_VERSION"
        assert second["wrote_versions"] is False
        assert versions_path.read_text(
            encoding="utf-8") == state_after_first

        # a much later DUE day on the SAME snapshot: still no fresh
        # versions — a stale snapshot cannot mint new learning
        third = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir,
            today=SNAPSHOT_LAST_SESSION + dt.timedelta(days=30),
            repo_root=REPO_ROOT)
        assert third["verdict"] == "DUE"
        assert third["outcome"] == "NO_NEW_VERSION"
        assert third["wrote_versions"] is False
        state = json.loads(versions_path.read_text(encoding="utf-8"))
        assert len(state["versions"]) == first["versions_recorded"]
        assert versions_path.read_text(
            encoding="utf-8") == state_after_first

    def test_refuses_snapshot_data_beyond_the_trigger_clock(
            self, snapshot: Path, tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        with pytest.raises(daily_loop.VersionsStateError):
            daily_loop.run_daily_learning(
                snapshot_dir=snapshot, versions_path=versions_path,
                versions_dir=versions_dir,
                today=SNAPSHOT_LAST_SESSION - dt.timedelta(days=10),
                repo_root=REPO_ROOT)
        assert not versions_path.exists()   # nothing written either

    def test_not_due_day_writes_nothing(self, snapshot: Path,
                                        tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        versions_path.parent.mkdir(parents=True, exist_ok=True)
        today = dt.date(2026, 12, 1)
        register = {
            "schema": daily_loop.VERSIONS_SCHEMA,
            "learning_method": LEARNING_METHOD,
            "last_train_end": (today - dt.timedelta(days=5)).isoformat(),
            "last_version": "manual000000000000",
            "versions": [{"version": "manual000000000000",
                          "train_end":
                          (today - dt.timedelta(days=5)).isoformat(),
                          "data_cutoff":
                          (today - dt.timedelta(days=5)).isoformat(),
                          "weights": {"SPY": 1.0}, "applied_days": 1}],
        }
        versions_path.write_text(
            json.dumps(register, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        before = versions_path.read_bytes()

        result = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=today, repo_root=REPO_ROOT)

        assert result["verdict"] == "NOT_DUE"
        assert result["wrote_versions"] is False
        assert "next due in 23d" in result["reason"]
        assert versions_path.read_bytes() == before
        assert not versions_dir.exists()   # no learning artifacts claimed

    def test_corrupt_register_fails_closed(self, snapshot: Path,
                                           tmp_path: Path):
        versions_path, _ = _versions_paths(tmp_path)
        versions_path.parent.mkdir(parents=True, exist_ok=True)
        versions_path.write_text("{not json", encoding="utf-8")
        with pytest.raises(daily_loop.VersionsStateError):
            daily_loop.run_daily_learning(
                snapshot_dir=snapshot, versions_path=versions_path,
                today=dt.date(2026, 12, 1), repo_root=REPO_ROOT)


class TestRunnerScript:
    """The CLI entry (scripts/run_learning_daily.py) — exit-code
    contract and honest stdout."""

    def _argv(self, snapshot: Path, versions_path: Path,
              versions_dir: Path, today: dt.date) -> list[str]:
        return ["--snapshot-dir", str(snapshot),
                "--versions-file", str(versions_path),
                "--versions-dir", str(versions_dir),
                "--today", today.isoformat()]

    def test_not_due_exits_zero_with_real_reason(self, snapshot: Path,
                                                 tmp_path: Path,
                                                 capsys: pytest.CaptureFixture):
        from run_learning_daily import EXIT_OK, main
        versions_path, versions_dir = _versions_paths(tmp_path)
        versions_path.parent.mkdir(parents=True, exist_ok=True)
        today = dt.date(2026, 12, 1)
        register = {
            "schema": daily_loop.VERSIONS_SCHEMA,
            "learning_method": LEARNING_METHOD,
            "last_train_end": (today - dt.timedelta(days=5)).isoformat(),
            "last_version": "manual000000000000",
            "versions": [{"version": "manual000000000000",
                          "train_end":
                          (today - dt.timedelta(days=5)).isoformat(),
                          "data_cutoff":
                          (today - dt.timedelta(days=5)).isoformat(),
                          "weights": {"SPY": 1.0}, "applied_days": 1}],
        }
        versions_path.write_text(json.dumps(register), encoding="utf-8")

        code = main(self._argv(snapshot, versions_path, versions_dir,
                               today))
        assert code == EXIT_OK
        out = capsys.readouterr().out
        assert '"verdict": "NOT_DUE"' in out
        assert "next due in 23d" in out   # real days remaining, printed

    def test_due_run_exit_zero_and_writes(self, snapshot: Path,
                                          tmp_path: Path,
                                          capsys: pytest.CaptureFixture):
        from run_learning_daily import EXIT_OK, main
        versions_path, versions_dir = _versions_paths(tmp_path)
        code = main(self._argv(snapshot, versions_path, versions_dir,
                               SNAPSHOT_LAST_SESSION))
        assert code == EXIT_OK
        out = capsys.readouterr().out
        assert '"verdict": "DUE"' in out
        assert versions_path.is_file()
        assert any(versions_dir.glob("*.json"))

    def test_missing_snapshot_is_infra_failure(self, tmp_path: Path):
        from run_learning_daily import EXIT_INFRA, main
        versions_path, versions_dir = _versions_paths(tmp_path)
        code = main(["--snapshot-dir", str(tmp_path / "missing"),
                     "--versions-file", str(versions_path),
                     "--versions-dir", str(versions_dir),
                     "--today", "2026-12-01"])
        assert code == EXIT_INFRA

    def test_bad_today_is_usage_refusal(self, snapshot: Path,
                                        tmp_path: Path):
        from run_learning_daily import EXIT_USAGE, main
        versions_path, versions_dir = _versions_paths(tmp_path)
        code = main(["--snapshot-dir", str(snapshot),
                     "--versions-file", str(versions_path),
                     "--versions-dir", str(versions_dir),
                     "--today", "not-a-date"])
        assert code == EXIT_USAGE

    def test_corrupt_register_is_infra_failure(self, snapshot: Path,
                                               tmp_path: Path):
        from run_learning_daily import EXIT_INFRA, main
        versions_path, versions_dir = _versions_paths(tmp_path)
        versions_path.parent.mkdir(parents=True, exist_ok=True)
        versions_path.write_text("[]", encoding="utf-8")  # wrong shape
        code = main(self._argv(snapshot, versions_path, versions_dir,
                               dt.date(2026, 12, 1)))
        assert code == EXIT_INFRA


# ---------------------------------------------------------------------------
# 3. degradation detection
# ---------------------------------------------------------------------------


def _stream(start: dt.date, rets: list[float]) -> list[tuple[dt.date, float]]:
    return [(start + dt.timedelta(days=i), r) for i, r in enumerate(rets)]


class TestDegradation:
    def test_negative_sharpe_streak_fires(self):
        # constant small negative returns: every rolling Sharpe < 0
        rets = [-0.001] * 45
        result = evaluate_degradation(_stream(dt.date(2026, 10, 1), rets))
        assert result["status"] == "DEGRADED"
        assert any(r.startswith("NEGATIVE_SHARPE_STREAK") for r in
                   result["reasons"])
        streak = result["details"]["max_negative_sharpe_streak_days"]
        assert streak >= 20

    def test_healthy_stream_is_ok(self):
        rets = [0.002, 0.001, 0.003, -0.0005, 0.0025] * 9   # 45 days
        result = evaluate_degradation(_stream(dt.date(2026, 10, 1), rets))
        assert result["status"] == "OK"
        assert result["reasons"] == []

    def test_drawdown_exceeding_previous_fires(self):
        start = dt.date(2026, 10, 1)
        # previous version's applied period: mild noise, max dd ~ 0.4%
        previous = _stream(start, [0.001, -0.002, 0.0015, 0.001] * 10)
        # current version: mild drift then a -2%/day crash for 4 days
        current = _stream(start, [0.001] * 36 + [-0.02] * 4)
        result = evaluate_degradation(current, previous)
        assert result["status"] == "DEGRADED"
        assert any(r.startswith("DRAWDOWN_EXCEEDS_PREVIOUS") for r in
                   result["reasons"])
        details = result["details"]
        assert details["previous_max_drawdown_pct"] is not None
        assert (details["applied_max_drawdown_pct"]
                > details["drawdown_threshold_pct"])

    def test_similar_drawdown_is_ok(self):
        start = dt.date(2026, 10, 1)
        noisy = [0.001, -0.002, 0.0015, 0.001] * 10
        result = evaluate_degradation(_stream(start, noisy),
                                      _stream(start, noisy))
        assert result["status"] == "OK"
        assert result["reasons"] == []

    def test_first_version_without_baseline_is_honest(self):
        rets = [0.001, 0.002, -0.001] * 15
        result = evaluate_degradation(_stream(dt.date(2026, 10, 1), rets))
        assert result["status"] == "OK"
        assert result["reasons"] == []   # no fabricated degradation...
        assert any("DRAWDOWN_EXCEEDS_PREVIOUS" in r for r in
                   result["details"]["rules_not_evaluable"])  # ...and no
        # silently-passed rule either

    def test_short_stream_records_un_evaluability(self):
        result = evaluate_degradation(
            _stream(dt.date(2026, 10, 1), [-0.001] * 10))
        assert result["status"] == "OK"
        assert any("NEGATIVE_SHARPE_STREAK" in r for r in
                   result["details"]["rules_not_evaluable"])

    def test_empty_stream_refused(self):
        with pytest.raises(ValueError):
            evaluate_degradation([])


# ---------------------------------------------------------------------------
# 4. lifecycle state machine
# ---------------------------------------------------------------------------

REPLAY_EVIDENCE = {
    "replay_version_count": 74,
    "replay_parameter_diffs": [{"from_version": "a", "to_version": "b",
                                "changed_weights": {"SPY": [0.3, 0.4]}}],
    "replay_last_train_end": "2026-11-26",
}
REPLAY_TRAIN_END = dt.date(2026, 11, 26)


def _forward_evidence(train_end: dt.date, *, tamper: bool = False,
                      swap_weights: bool = False) -> dict:
    weights = learn_weights({
        "a": [0.01, -0.02, 0.015, 0.005, -0.01, 0.02],
        "b": [0.005, 0.01, -0.005, 0.012, 0.002, -0.004]})
    version = version_hash(LEARNING_METHOD, train_end, weights)
    if swap_weights:
        # the recorded hash stays, the weights no longer match it —
        # a drifted record whose identity does not recompute
        weights = {"a": 0.9, "b": 0.1}
    if tamper:
        version = "0" * 16
    return {
        "forward_version": {"version": version,
                            "train_end": train_end.isoformat(),
                            "weights": weights},
        "replay_train_end": REPLAY_TRAIN_END.isoformat(),
    }


CHALLENGE_EVIDENCE = {
    "challenger_version": "challenger00000001",
    "incumbent_version": "incumbent000000001",
    "evaluation_days": MIN_EVALUATION_DAYS,
    "challenger_beats_incumbent": True,
}
PROMOTION_REQUEST = {"requested_by": "operator",
                     "request_date": "2026-12-01"}


class TestLifecycle:
    TODAY = dt.date(2026, 12, 1)
    FORWARD_TRAIN_END = dt.date(2026, 11, 30)   # after the replay cutoff,
    # and genuinely arrived relative to TODAY (real forward session)

    def _replay_machine(self, state_path: Path | None = None
                        ) -> LifecycleMachine:
        m = LifecycleMachine()
        return m.transition("LEARNING_REPLAY_VERIFIED",
                            evidence=REPLAY_EVIDENCE, today=self.TODAY)

    def test_initial_state_is_not_started(self, tmp_path: Path):
        machine = load_machine(tmp_path / "absent.json")
        assert machine.current_state == INITIAL_STATE
        assert machine.current_state == "LEARNING_NOT_STARTED"

    def test_skip_and_unknown_targets_rejected(self, tmp_path: Path):
        machine = LifecycleMachine()
        for target in ("LEARNING_FORWARD_OBSERVED",
                       "CHALLENGER_VALIDATED",
                       "PROMOTION_PENDING_APPROVAL", "NOT_A_STATE"):
            with pytest.raises(LifecycleError):
                machine.transition(target, evidence={}, today=self.TODAY)
        save_machine(machine, tmp_path / "s.json")   # untouched writes fine

    def test_backward_and_repeat_transitions_rejected(self):
        machine = self._replay_machine()
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_NOT_STARTED", evidence={},
                               today=self.TODAY)
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_REPLAY_VERIFIED",
                               evidence=REPLAY_EVIDENCE, today=self.TODAY)

    def test_replay_entry_conditions_enforced(self):
        machine = LifecycleMachine()
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_REPLAY_VERIFIED", evidence={},
                               today=self.TODAY)
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_REPLAY_VERIFIED", evidence={
                "replay_version_count": 1,   # below the >= 2 bar
                "replay_parameter_diffs": [{"x": 1}]},
                today=self.TODAY)
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_REPLAY_VERIFIED", evidence={
                "replay_version_count": 74,
                "replay_parameter_diffs": []},   # no parameter change
                today=self.TODAY)
        promoted = machine.transition("LEARNING_REPLAY_VERIFIED",
                                      evidence=REPLAY_EVIDENCE,
                                      today=self.TODAY)
        assert promoted.current_state == "LEARNING_REPLAY_VERIFIED"
        assert promoted.history[-1]["from"] == "LEARNING_NOT_STARTED"

    def test_forward_observed_requires_genuine_forward_record(self):
        machine = self._replay_machine()
        future = self.FORWARD_TRAIN_END + dt.timedelta(days=400)
        # date has not genuinely arrived yet — refused
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(future),
                               today=self.TODAY)
        # not forward of the replay cutoff — refused
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(REPLAY_TRAIN_END),
                               today=self.TODAY)
        # fabricated/tampered hash — refused (recomputed identity must
        # match the recorded version hash)
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(
                                   self.FORWARD_TRAIN_END, tamper=True),
                               today=self.TODAY)
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(
                                   self.FORWARD_TRAIN_END,
                                   swap_weights=True),
                               today=self.TODAY)
        accepted = machine.transition(
            "LEARNING_FORWARD_OBSERVED",
            evidence=_forward_evidence(self.FORWARD_TRAIN_END),
            today=self.TODAY)
        assert accepted.current_state == "LEARNING_FORWARD_OBSERVED"

    def test_challenger_entry_conditions_enforced(self):
        machine = self._replay_machine().transition(
            "LEARNING_FORWARD_OBSERVED",
            evidence=_forward_evidence(self.FORWARD_TRAIN_END),
            today=self.TODAY)
        not_beating = {**CHALLENGE_EVIDENCE,
                       "challenger_beats_incumbent": False}
        with pytest.raises(LifecycleError):
            machine.transition("CHALLENGER_VALIDATED",
                               evidence=not_beating, today=self.TODAY)
        short = {**CHALLENGE_EVIDENCE,
                 "evaluation_days": MIN_EVALUATION_DAYS - 1}
        with pytest.raises(LifecycleError):
            machine.transition("CHALLENGER_VALIDATED", evidence=short,
                               today=self.TODAY)
        same = {**CHALLENGE_EVIDENCE, "incumbent_version":
                CHALLENGE_EVIDENCE["challenger_version"]}
        with pytest.raises(LifecycleError):
            machine.transition("CHALLENGER_VALIDATED", evidence=same,
                               today=self.TODAY)
        accepted = machine.transition("CHALLENGER_VALIDATED",
                                      evidence=CHALLENGE_EVIDENCE,
                                      today=self.TODAY)
        assert accepted.current_state == "CHALLENGER_VALIDATED"

    def test_promotion_is_terminal_and_requires_request(self):
        machine = (self._replay_machine()
                   .transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(
                                   self.FORWARD_TRAIN_END),
                               today=self.TODAY)
                   .transition("CHALLENGER_VALIDATED",
                               evidence=CHALLENGE_EVIDENCE,
                               today=self.TODAY))
        with pytest.raises(LifecycleError):
            machine.transition("PROMOTION_PENDING_APPROVAL", evidence={},
                               today=self.TODAY)
        future_request = {**PROMOTION_REQUEST,
                          "request_date": "2027-01-01"}
        with pytest.raises(LifecycleError):
            machine.transition("PROMOTION_PENDING_APPROVAL",
                               evidence=future_request, today=self.TODAY)
        promoted = machine.transition("PROMOTION_PENDING_APPROVAL",
                                      evidence=PROMOTION_REQUEST,
                                      today=self.TODAY)
        assert promoted.current_state == "PROMOTION_PENDING_APPROVAL"
        # terminal: no auto-promotion, no further transition at all
        for target in STATES:
            with pytest.raises(LifecycleError):
                promoted.transition(target, evidence=PROMOTION_REQUEST,
                                    today=self.TODAY)

    def test_full_legal_chain_persists_and_round_trips(self, tmp_path:
                                                       Path):
        state_path = tmp_path / "lifecycle_state.json"
        machine = (LifecycleMachine()
                   .transition("LEARNING_REPLAY_VERIFIED",
                               evidence=REPLAY_EVIDENCE, today=self.TODAY)
                   .transition("LEARNING_FORWARD_OBSERVED",
                               evidence=_forward_evidence(
                                   self.FORWARD_TRAIN_END),
                               today=self.TODAY)
                   .transition("CHALLENGER_VALIDATED",
                               evidence=CHALLENGE_EVIDENCE,
                               today=self.TODAY)
                   .transition("PROMOTION_PENDING_APPROVAL",
                               evidence=PROMOTION_REQUEST,
                               today=self.TODAY))
        save_machine(machine, state_path)
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        assert payload["schema"] == "learning_lifecycle_v1"
        assert payload["current_state"] == "PROMOTION_PENDING_APPROVAL"
        restored = load_machine(state_path)
        assert restored == machine
        assert restored.current_state == "PROMOTION_PENDING_APPROVAL"
        assert [h["to"] for h in restored.history] == list(STATES[:5][1:])

    def test_inconsistent_or_corrupt_state_fails_closed(self,
                                                        tmp_path: Path):
        state_path = tmp_path / "lifecycle_state.json"
        state_path.write_text("{corrupt", encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(state_path)
        machine = self._replay_machine()
        save_machine(machine, state_path)
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        payload["current_state"] = "PROMOTION_PENDING_APPROVAL"  # skip lie
        state_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(state_path)
        payload["current_state"] = "LEARNING_REPLAY_VERIFIED"
        payload["schema"] = "learning_lifecycle_v99"
        state_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(state_path)


# ---------------------------------------------------------------------------
# 5. register schema: source field + degradation wiring (R6 B线 §3.4)
# ---------------------------------------------------------------------------


class TestSourceFieldAndDegradationWiring:
    def test_every_recorded_version_carries_its_source(
            self, snapshot: Path, tmp_path: Path):
        """The 2024 fixture is entirely inside the historical replay
        window — every version must be source=historical_replay."""
        versions_path, versions_dir = _versions_paths(tmp_path)
        result = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert result["outcome"] == "NEW_VERSIONS"
        state = json.loads(versions_path.read_text(encoding="utf-8"))
        assert state["versions"], "fixture produced no versions"
        for record in state["versions"]:
            assert record["source"] == daily_loop.SOURCE_HISTORICAL
        assert result["new_versions"][0]["source"] \
            == daily_loop.SOURCE_HISTORICAL
        # the standalone JSON carries the same source
        first = state["versions"][0]
        payload = json.loads(
            (versions_dir / f"{first['version']}.json").read_text(
                encoding="utf-8"))
        assert payload["source"] == daily_loop.SOURCE_HISTORICAL

    def test_forward_versions_are_distinguished_from_historical(
            self, tmp_path: Path):
        """A snapshot straddling the preregistered replay cutoff
        (2026-11-27): versions trained at or before it are
        historical_replay, later ones forward_daily."""
        start = dt.date(2026, 6, 1)
        n_sessions = 230
        dates = [start + dt.timedelta(days=i) for i in range(n_sessions)]
        window_end = dates[-1]   # 2027-01-16 — genuinely after the cutoff

        def close(i: int) -> Decimal:
            import math
            v = 100 + 0.4 * i + 6.0 * math.sin(i / 3.1) \
                + 2.0 * math.cos(i / 1.7)
            return Decimal(str(round(v, 4)))

        root = tmp_path / "snapshot_straddle"
        symbols: dict[str, object] = {}
        for symbol in ("SPY", "QQQ"):
            bars = [_bar(symbol, d, close(i))
                    for i, d in enumerate(dates)]
            directory = root / symbol
            directory.mkdir(parents=True, exist_ok=True)
            payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
            bars_path = directory / "bars.jsonl"
            bars_path.write_text(payload, encoding="utf-8")
            symbols[symbol] = {
                "row_count": len(bars),
                "bars_sha256": hashlib.sha256(
                    bars_path.read_bytes()).hexdigest()}
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "status": COLLECTED_STATUS,
            "namespace": NAMESPACE_MARKER,
            "window": {"start": dates[0].isoformat(),
                       "end": window_end.isoformat()},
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

        versions_path = tmp_path / "learning" / "versions.json"
        result = daily_loop.run_daily_learning(
            snapshot_dir=root, versions_path=versions_path,
            versions_dir=tmp_path / "learning" / "versions",
            today=window_end, repo_root=REPO_ROOT)
        assert result["outcome"] == "NEW_VERSIONS"
        state = json.loads(versions_path.read_text(encoding="utf-8"))
        sources = {dt.date.fromisoformat(v["train_end"]): v["source"]
                   for v in state["versions"]}
        assert daily_loop.SOURCE_HISTORICAL in set(sources.values())
        assert daily_loop.SOURCE_FORWARD in set(sources.values())
        for train_end, source in sources.items():
            expected = (daily_loop.SOURCE_HISTORICAL
                        if train_end <= daily_loop.HISTORICAL_REPLAY_CUTOFF
                        else daily_loop.SOURCE_FORWARD)
            assert source == expected, train_end

    def test_degradation_wired_into_the_register_on_due(
            self, snapshot: Path, tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        result = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert result["outcome"] == "NEW_VERSIONS"
        state = json.loads(versions_path.read_text(encoding="utf-8"))
        versions = state["versions"]
        assert len(versions) >= 2, "watchdog needs a closed period"
        evaluated = versions[-2]
        # the result is attached to the evaluated entry...
        degradation = evaluated["degradation"]
        assert degradation["status"] in ("OK", "DEGRADED")
        assert degradation["evaluated_at"]
        assert degradation["applied_window"] == [
            (dt.date.fromisoformat(evaluated["train_end"])
             + dt.timedelta(days=1)).isoformat(),
            versions[-1]["train_end"]]
        assert (degradation["reasons"] != []) \
            == (degradation["status"] == "DEGRADED")
        # ...mirrored at the register top level and in the run result...
        assert state["degradation_last"]["version"] \
            == evaluated["version"]
        assert state["degradation_last"]["status"] == degradation["status"]
        assert result["degradation"]["version"] == evaluated["version"]
        # ...and in the evaluated version's standalone JSON
        payload = json.loads(
            (versions_dir / f"{evaluated['version']}.json").read_text(
                encoding="utf-8"))
        assert payload["degradation"]["status"] == degradation["status"]

    def test_no_new_version_rewrites_nothing_including_degradation(
            self, snapshot: Path, tmp_path: Path):
        versions_path, versions_dir = _versions_paths(tmp_path)
        daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        after_first = versions_path.read_text(encoding="utf-8")
        result = daily_loop.run_daily_learning(
            snapshot_dir=snapshot, versions_path=versions_path,
            versions_dir=versions_dir, today=SNAPSHOT_LAST_SESSION,
            repo_root=REPO_ROOT)
        assert result["outcome"] == "NO_NEW_VERSION"
        assert result["wrote_versions"] is False
        assert versions_path.read_text(encoding="utf-8") == after_first

    def test_first_batch_without_previous_version_is_not_evaluable(
            self, snapshot: Path, tmp_path: Path):
        """Fewer than two versions in total: the watchdog honestly
        records NOT_EVALUABLE instead of inventing a judgement."""
        versions = daily_loop.evaluate_previous_version_degradation(
            [{"version": "only1", "train_end": "2024-02-01",
              "weights": {"SPY": 1.0}}],
            streams={"SPY": [(dt.date(2024, 2, 2), 0.001)]},
            evaluated_at="2026-12-01T00:00:00+00:00")
        updated, note = versions
        assert updated == [{"version": "only1",
                            "train_end": "2024-02-01",
                            "weights": {"SPY": 1.0}}]   # untouched
        assert note["status"] == daily_loop.STATUS_NOT_EVALUABLE
        assert "NO_PREVIOUS_VERSION" in note["reason"]
        assert note["version"] is None

    def test_degrading_application_period_is_reported(
            self, snapshot: Path, tmp_path: Path):
        """A crashing application period against a calm baseline is
        DEGRADED — the watchdog verdict reaches the register."""
        start = dt.date(2024, 3, 1)
        streams = {
            "B1_buy_hold_50_50": [(start + dt.timedelta(days=i), r)
                                  for i, r in enumerate(
                                      [0.001] * 10 + [-0.02] * 4)],
            "long_trend_200": [(start + dt.timedelta(days=i), r)
                               for i, r in enumerate(
                                   [0.001] * 10 + [-0.02] * 4)],
            "vol_target_10": [(start + dt.timedelta(days=i), r)
                              for i, r in enumerate(
                                  [0.001] * 10 + [-0.02] * 4)],
        }
        three_versions = [
            {"version": "v0", "train_end": "2024-03-01",
             "weights": {"B1_buy_hold_50_50": 0.34,
                         "long_trend_200": 0.33, "vol_target_10": 0.33}},
            {"version": "v1", "train_end": "2024-03-10",
             "weights": {"B1_buy_hold_50_50": 0.34,
                         "long_trend_200": 0.33, "vol_target_10": 0.33}},
            {"version": "v2", "train_end": "2024-03-14",
             "weights": {"B1_buy_hold_50_50": 0.34,
                         "long_trend_200": 0.33, "vol_target_10": 0.33}},
        ]
        updated, note = daily_loop.evaluate_previous_version_degradation(
            three_versions, streams, evaluated_at="2026-12-01T00:00:00")
        # v1's application period (2024-03-10, 2024-03-14] is the crash
        assert note["version"] == "v1"
        assert note["status"] == "DEGRADED"
        assert any(r.startswith("NEGATIVE_SHARPE_STREAK") or
                   r.startswith("DRAWDOWN_EXCEEDS_PREVIOUS")
                   for r in note["reasons"])
        attached = [v for v in updated if v["version"] == "v1"][0]
        assert attached["degradation"]["status"] == "DEGRADED"
        assert [v for v in updated if v["version"] == "v0"][0].get(
            "degradation") is None
