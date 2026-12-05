"""TEST_PRODUCTION_ISOLATION_GATE (2026-12-04 repair).

Pins the three layers that keep the testsuite off the official
operations state (``C:\\shutu``):

1. Writer interlock: under pytest the persistent-state writers
   (``daily_degradation``, ``challenger``) REFUSE their production
   default ledger paths — a test that forgets the tmp redirect fails
   loudly instead of silently polluting the official records (the
   2026-12-01..04 pollution: pytest wrote a synthetic ``as_of=2024-09-17``
   entry into ``C:\\shutu\\state\\learning\\degradation_daily.json`` on
   every run of ``test_learning_blend.py``).
2. Snapshot helpers: content snapshots + diffs behave correctly on a
   tmp tree (the same helpers the session gate in conftest uses).
3. The learning-shadow CLI test harness redirects EVERY sink — pinned by
   asserting the shared ``_argv`` helper carries ``--degradation-state``
   so the original leak cannot re-enter.

Zero network, zero writes outside tmp_path.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.strategy_learning.challenger import (  # noqa: E402
    ChallengerStateError,
    DEFAULT_STATE_PATH as CHALLENGER_PRODUCTION_PATH,
    run_challenger_evaluation,
)
from trading_lab.strategy_learning.daily_degradation import (  # noqa: E402
    DegradationStateError,
    DEFAULT_STATE_PATH as DEGRADATION_PRODUCTION_PATH,
    run_daily_degradation,
)
from helpers_production_guard import (  # noqa: E402
    diff_snapshots,
    production_run_active,
    snapshot_tree,
)

TODAY = dt.date(2024, 1, 2)


def _versions_register(tmp_path: Path) -> Path:
    """A minimal trained register (the watchdog paths need a loadable one)."""
    p = tmp_path / "learning" / "versions.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "schema": "learning_versions_v1",
        "learning_method": "inverse_vol_weights",
        "versions": [{
            "version": "v0" * 8,
            "method": "inverse_vol_weights",
            "train_end": "2024-01-01",
            "data_cutoff": "2024-01-01",
            "weights": {"B1_buy_hold_50_50": 1.0},
            "applied_days": 1,
            "source": "historical_replay",
            "created_at": "2026-12-01T00:00:00+00:00",
        }],
        "last_train_end": "2024-01-01",
        "last_version": "v0" * 8,
    }, sort_keys=True), encoding="utf-8")
    return p


class TestWriterInterlockRefusesProductionPathUnderPytest:
    """Layer 1: the sink refuses. run_daily_degradation /
    run_challenger_evaluation WITHOUT an explicit state_path default to the
    production ledger — under pytest that must raise, never write."""

    def test_production_defaults_are_the_official_ledgers(self):
        assert DEGRADATION_PRODUCTION_PATH == \
            Path(r"C:\shutu\state\learning\degradation_daily.json")
        assert CHALLENGER_PRODUCTION_PATH == \
            Path(r"C:\shutu\state\learning\challenger.json")

    def test_daily_degradation_writer_refuses_production_under_pytest(self):
        from trading_lab.strategy_learning import daily_degradation as mod
        assert "PYTEST_CURRENT_TEST" in os.environ, \
            "this interlock only means something under pytest"
        with pytest.raises(DegradationStateError, match="PRODUCTION_PATH"):
            mod.update_degradation_daily_state(
                {"status": "NOT_EVALUABLE", "reasons": [],
                 "rules_not_evaluable": []},
                state_path=DEGRADATION_PRODUCTION_PATH, today=TODAY)

    def test_daily_degradation_orchestrator_default_is_refused(
            self, tmp_path: Path):
        """run_daily_degradation without state_path (the exact shape the
        leaking tests hit via the CLI default) must raise, not write."""
        with pytest.raises(DegradationStateError, match="PRODUCTION_PATH"):
            run_daily_degradation(
                shadow_state_dir=tmp_path / "shadow",
                versions_path=_versions_register(tmp_path), today=TODAY)

    def test_challenger_writer_refuses_production_under_pytest(self):
        from trading_lab.strategy_learning import challenger as mod
        assert "PYTEST_CURRENT_TEST" in os.environ
        with pytest.raises(ChallengerStateError, match="PRODUCTION_PATH"):
            mod.update_challenger_state(
                {"status": "INSUFFICIENT_DATA"},
                state_path=CHALLENGER_PRODUCTION_PATH, today=TODAY)

    def test_challenger_orchestrator_default_is_refused(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        """The default state_path is DEFAULT_STATE_PATH — with the heavy
        stream loaders stubbed, the (untrained) flow reaches the writer
        and the interlock fires."""
        from trading_lab.strategy_learning import challenger as mod

        class _FakeBundle:
            manifest_summary = {"window": {"end": "2024-01-01"}}

        monkeypatch.setattr(mod, "load_historical_snapshot",
                            lambda _d: _FakeBundle(), raising=True)
        monkeypatch.setattr(
            mod, "strategy_daily_returns",
            lambda *_a, **_k: ({mod.INCUMBENT_ID: []}, None, None),
            raising=True)
        with pytest.raises(ChallengerStateError, match="PRODUCTION_PATH"):
            run_challenger_evaluation(
                snapshot_dir=tmp_path / "stub",
                versions_path=_versions_register(tmp_path), today=TODAY)

    def test_tmp_paths_still_write_normally(self, tmp_path: Path):
        """The interlock only guards the production default — redirected
        sinks keep working (the honest-record contract of the watchdogs)."""
        state = run_daily_degradation(
            shadow_state_dir=tmp_path / "shadow",
            versions_path=_versions_register(tmp_path),
            state_path=tmp_path / "degradation_daily.json", today=TODAY)
        assert (tmp_path / "degradation_daily.json").is_file()
        assert state["schema"] == "learning_degradation_daily_v1"


class TestSnapshotHelpers:
    """Layer 2: the session gate's building blocks (tmp-tree round trip)."""

    def test_snapshot_and_diff_round_trip(self, tmp_path: Path):
        (tmp_path / "a").mkdir()
        f1 = tmp_path / "a" / "one.json"
        f1.write_text('{"k": 1}', encoding="utf-8")
        f2 = tmp_path / "b.bin"
        f2.write_bytes(b"\x00\x01")
        snap = snapshot_tree(tmp_path)
        assert set(snap) == {"a/one.json", "b.bin"}
        assert diff_snapshots(snap, snap) == []
        f1.write_text('{"k": 2}', encoding="utf-8")   # changed
        f2.unlink()                                    # deleted
        (tmp_path / "c.txt").write_text("new", encoding="utf-8")  # added
        diffs = diff_snapshots(snap, snapshot_tree(tmp_path))
        assert any(d.startswith("CHANGED a/one.json") for d in diffs)
        assert any(d.startswith("DELETED b.bin") for d in diffs)
        assert any(d.startswith("ADDED c.txt") for d in diffs)

    def test_missing_root_snapshots_empty(self, tmp_path: Path):
        assert snapshot_tree(tmp_path / "absent") == {}
        assert diff_snapshots({}, {}) == []

    def test_content_only_no_mtime_false_positive(self, tmp_path: Path):
        f = tmp_path / "x.txt"
        f.write_text("stable", encoding="utf-8")
        snap = snapshot_tree(tmp_path)
        old = time.time() - 10_000
        os.utime(f, (old, old))
        assert diff_snapshots(snap, snapshot_tree(tmp_path)) == [], \
            "read-only access / mtime churn must not fail the gate"


class TestLearningShadowHarnessRedirectsEverySink:
    """Layer 3: the exact leak of 2026-12-01..04 — TestRunLearningShadow's
    argv omitted --degradation-state, so the trained-path tests wrote the
    production ledger through the script's argparse default."""

    def test_argv_helper_carries_degradation_and_challenger_redirects(self):
        src = (REPO_ROOT / "tests" / "realops" / "test_learning_blend.py") \
            .read_text(encoding="utf-8")
        start = src.index("class TestRunLearningShadow")
        body = src[start:]
        end = body.find("\nclass ")
        if end != -1:
            body = body[:end]
        assert "--degradation-state" in body, \
            "_argv must redirect the degradation watchdog off the " \
            "production ledger (state/learning/degradation_daily.json)"
        assert "--challenger-state" in body, \
            "_argv must redirect the challenger watchdog off the " \
            "production ledger"


class TestActiveRunLockDetection:
    """M7 (release-freeze round): the publication-wait phase holds a
    nightly run for HOURS while writing NOTHING — the mtime heuristics
    go blind exactly there. The wrapper's run-lock
    (``runs/production/active_run.lock``, heartbeat-refreshed) is the
    explicit ops-vs-tests mutex signal; the conftest session gate must
    refuse to start while the lock is fresh."""

    @staticmethod
    def _fake_root(tmp_path: Path) -> Path:
        (tmp_path / "runs" / "production").mkdir(parents=True)
        (tmp_path / "state" / "daily_r4").mkdir(parents=True)
        return tmp_path

    def test_fresh_lock_reports_active_with_explicit_reason(
            self, tmp_path: Path):
        root = self._fake_root(tmp_path)
        lock = root / "runs" / "production" / "active_run.lock"
        lock.write_text(
            json.dumps({"pid": 4242, "host": "ops-box",
                        "started_utc": "2026-12-05T04:30:00Z",
                        "heartbeat_utc": "2026-12-05T04:31:00Z"}),
            encoding="utf-8")
        active, reason = production_run_active(root, now=time.time())
        assert active, "a fresh run-lock means a nightly run is in flight"
        assert "active run lock" in reason, \
            f"the refusal reason must name the lock signal, got: {reason!r}"

    def test_stale_lock_reports_idle(self, tmp_path: Path):
        root = self._fake_root(tmp_path)
        lock = root / "runs" / "production" / "active_run.lock"
        lock.write_text("{}", encoding="utf-8")
        stale = time.time() - 31 * 60
        os.utime(lock, (stale, stale))
        active, reason = production_run_active(root, now=time.time())
        assert not active, \
            "a >30 min stale lock means the run ended (or was killed)"
        assert reason == ""

    def test_no_lock_reports_idle(self, tmp_path: Path):
        root = self._fake_root(tmp_path)
        active, reason = production_run_active(root, now=time.time())
        assert not active
        assert reason == ""
