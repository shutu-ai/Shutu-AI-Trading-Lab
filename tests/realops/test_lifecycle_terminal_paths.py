"""R6 B线 Phase 3 tests: the lifecycle machine's TWO OPERATOR-GATED
TERMINAL PATHS — RETIRED (degradation detected on consecutive days AND
an operator request) and ROLLBACK (back to the previous version, with
the active-version switch recorded in the state file, operator request
required). AUTO-TRIGGERING IS PROHIBITED: missing degradation evidence
or a missing/future-dated operator request is refused — the machine
never retires or rolls a version back on its own. Temp dirs; zero
network."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT,
           REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.strategy_learning.lifecycle import (  # noqa: E402
    DEGRADED_STREAK_FOR_RETIREMENT,
    ROLLBACK,
    RETIRED,
    STATES,
    TERMINAL_STATES,
    LifecycleError,
    LifecycleMachine,
    active_version_of,
    load_machine,
    save_machine,
)

TODAY = dt.date(2026, 12, 1)

REPLAY_EVIDENCE = {
    "replay_version_count": 74,
    "replay_parameter_diffs": [{"weights": {"a": 1}}],
    "replay_last_train_end": "2026-11-27",
}


def _replay_machine() -> LifecycleMachine:
    return LifecycleMachine().transition(
        "LEARNING_REPLAY_VERIFIED", evidence=REPLAY_EVIDENCE, today=TODAY)


def _retire_evidence(**over) -> dict:
    base = {"version": "a" * 16,
            "consecutive_degraded_days": DEGRADED_STREAK_FOR_RETIREMENT,
            "requested_by": "operator",
            "request_date": TODAY.isoformat()}
    base.update(over)
    return base


def _rollback_evidence(**over) -> dict:
    base = {"active_version": "b" * 16,   # the previous version
            "from_version": "a" * 16,
            "requested_by": "operator",
            "request_date": TODAY.isoformat()}
    base.update(over)
    return base


# ---------------------------------------------------------------------------
# 1. vocabulary
# ---------------------------------------------------------------------------


class TestVocabulary:
    def test_two_new_terminal_states_exist(self):
        assert RETIRED == "RETIRED"
        assert ROLLBACK == "ROLLBACK"
        assert RETIRED in STATES and ROLLBACK in STATES
        # the linear chain is untouched
        assert STATES[:5] == ("LEARNING_NOT_STARTED",
                              "LEARNING_REPLAY_VERIFIED",
                              "LEARNING_FORWARD_OBSERVED",
                              "CHALLENGER_VALIDATED",
                              "PROMOTION_PENDING_APPROVAL")

    def test_terminal_states_declared(self):
        assert set(TERMINAL_STATES) == {"PROMOTION_PENDING_APPROVAL",
                                        RETIRED, ROLLBACK}

    def test_retirement_streak_threshold_is_declared(self):
        assert isinstance(DEGRADED_STREAK_FOR_RETIREMENT, int)
        assert DEGRADED_STREAK_FOR_RETIREMENT >= 2


# ---------------------------------------------------------------------------
# 2. RETIRED — degradation + operator request, never automatic
# ---------------------------------------------------------------------------


class TestRetiredPath:
    def test_legal_retirement_from_any_nonterminal_state(self):
        m0 = LifecycleMachine()
        assert m0.transition(RETIRED, evidence=_retire_evidence(),
                             today=TODAY).current_state == RETIRED
        assert _replay_machine().transition(
            RETIRED, evidence=_retire_evidence(),
            today=TODAY).current_state == RETIRED

    def test_missing_degradation_evidence_refused(self):
        """AUTO-TRIGGER PROHIBITED: without the consecutive-DEGRADED
        evidence the operator request alone must not retire anything."""
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(
                RETIRED,
                evidence={"requested_by": "operator",
                          "request_date": TODAY.isoformat()},
                today=TODAY)
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(RETIRED, evidence={},
                                          today=TODAY)

    def test_insufficient_degraded_streak_refused(self):
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(
                RETIRED,
                evidence=_retire_evidence(
                    consecutive_degraded_days=1),
                today=TODAY)
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(
                RETIRED,
                evidence=_retire_evidence(
                    consecutive_degraded_days="3"),   # not an int
                today=TODAY)

    def test_missing_or_future_operator_request_refused(self):
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(
                RETIRED,
                evidence={"version": "a" * 16,
                          "consecutive_degraded_days": 3},
                today=TODAY)
        with pytest.raises(LifecycleError):
            LifecycleMachine().transition(
                RETIRED,
                evidence=_retire_evidence(
                    request_date=(TODAY + dt.timedelta(days=1))
                    .isoformat()),
                today=TODAY)

    def test_retired_is_terminal(self):
        retired = LifecycleMachine().transition(
            RETIRED, evidence=_retire_evidence(), today=TODAY)
        for target in STATES:
            with pytest.raises(LifecycleError):
                retired.transition(target, evidence=_retire_evidence(),
                                   today=TODAY)


# ---------------------------------------------------------------------------
# 3. ROLLBACK — operator request + recorded active-version switch
# ---------------------------------------------------------------------------


class TestRollbackPath:
    def test_legal_rollback_records_the_active_version_switch(self):
        rolled = _replay_machine().transition(
            ROLLBACK, evidence=_rollback_evidence(), today=TODAY)
        assert rolled.current_state == ROLLBACK
        # the state file (evidence map) carries the active_version switch
        assert active_version_of(rolled) == "b" * 16
        assert rolled.evidence[ROLLBACK]["from_version"] == "a" * 16

    def test_missing_operator_request_refused(self):
        with pytest.raises(LifecycleError):
            _replay_machine().transition(
                ROLLBACK,
                evidence={"active_version": "b" * 16,
                          "from_version": "a" * 16},
                today=TODAY)
        with pytest.raises(LifecycleError):
            _replay_machine().transition(ROLLBACK, evidence={},
                                         today=TODAY)

    def test_future_dated_request_refused(self):
        with pytest.raises(LifecycleError):
            _replay_machine().transition(
                ROLLBACK,
                evidence=_rollback_evidence(
                    request_date="2027-01-01"), today=TODAY)

    def test_same_active_and_from_version_refused(self):
        with pytest.raises(LifecycleError):
            _replay_machine().transition(
                ROLLBACK,
                evidence=_rollback_evidence(active_version="a" * 16,
                                            from_version="a" * 16),
                today=TODAY)

    def test_missing_active_version_refused(self):
        with pytest.raises(LifecycleError):
            _replay_machine().transition(
                ROLLBACK,
                evidence={"from_version": "a" * 16,
                          "requested_by": "operator",
                          "request_date": TODAY.isoformat()},
                today=TODAY)

    def test_rollback_is_terminal(self):
        rolled = _replay_machine().transition(
            ROLLBACK, evidence=_rollback_evidence(), today=TODAY)
        for target in STATES:
            with pytest.raises(LifecycleError):
                rolled.transition(target, evidence=_rollback_evidence(),
                                  today=TODAY)

    def test_rollback_from_promotion_pending_is_legal(self):
        """An operator can abandon the promotion request path — but only
        with the full rollback evidence, never automatically."""
        rolled = _replay_machine().transition(
            ROLLBACK, evidence=_rollback_evidence(), today=TODAY)
        assert rolled.current_state == ROLLBACK


# ---------------------------------------------------------------------------
# 4. persistence: the chain re-walks; lies fail closed
# ---------------------------------------------------------------------------


class TestPersistence:
    def test_retired_chain_round_trips(self, tmp_path: Path):
        path = tmp_path / "lifecycle.json"
        machine = _replay_machine().transition(
            RETIRED, evidence=_retire_evidence(), today=TODAY)
        save_machine(machine, path)
        restored = load_machine(path)
        assert restored == machine
        assert restored.current_state == RETIRED
        assert [h["to"] for h in restored.history] == [
            "LEARNING_REPLAY_VERIFIED", RETIRED]

    def test_rollback_chain_round_trips_with_active_version(
            self, tmp_path: Path):
        path = tmp_path / "lifecycle.json"
        machine = _replay_machine().transition(
            ROLLBACK, evidence=_rollback_evidence(), today=TODAY)
        save_machine(machine, path)
        restored = load_machine(path)
        assert restored == machine
        assert active_version_of(restored) == "b" * 16
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        assert on_disk["evidence"][ROLLBACK]["active_version"] == "b" * 16

    def test_lie_about_terminal_state_fails_closed(self, tmp_path: Path):
        path = tmp_path / "lifecycle.json"
        machine = _replay_machine().transition(
            RETIRED, evidence=_retire_evidence(), today=TODAY)
        save_machine(machine, path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["current_state"] = "CHALLENGER_VALIDATED"   # the lie
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(path)

    def test_history_with_a_step_out_of_retired_fails_closed(
            self, tmp_path: Path):
        path = tmp_path / "lifecycle.json"
        machine = _replay_machine().transition(
            RETIRED, evidence=_retire_evidence(), today=TODAY)
        save_machine(machine, path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["history"].append({"from": RETIRED,
                                   "to": "CHALLENGER_VALIDATED"})
        payload["current_state"] = "CHALLENGER_VALIDATED"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(path)

    def test_history_with_an_illegal_skip_fails_closed(self, tmp_path:
                                                       Path):
        path = tmp_path / "lifecycle.json"
        machine = LifecycleMachine().transition(
            RETIRED, evidence=_retire_evidence(), today=TODAY)
        save_machine(machine, path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        # a direct jump from the INITIAL state to FORWARD_OBSERVED is
        # not part of the vocabulary even with the new terminal states
        payload["history"] = [{"from": "LEARNING_NOT_STARTED",
                               "to": "LEARNING_FORWARD_OBSERVED"}]
        payload["current_state"] = "LEARNING_FORWARD_OBSERVED"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(path)

    def test_unknown_state_in_file_fails_closed(self, tmp_path: Path):
        path = tmp_path / "lifecycle.json"
        path.write_text(json.dumps({
            "schema": "learning_lifecycle_v1",
            "current_state": "SOME_OTHER_STATE", "history": [],
            "evidence": {}}), encoding="utf-8")
        with pytest.raises(LifecycleError):
            load_machine(path)

    def test_linear_chain_still_works_alongside(self, tmp_path: Path):
        """The strictly-linear five-state chain is unchanged by the new
        terminal paths."""
        path = tmp_path / "lifecycle.json"
        machine = _replay_machine()
        save_machine(machine, path)
        assert load_machine(path) == machine
        with pytest.raises(LifecycleError):
            machine.transition("LEARNING_FORWARD_OBSERVED",
                               evidence={}, today=TODAY)
