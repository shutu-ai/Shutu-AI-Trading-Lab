"""Controlled learning-version lifecycle (R6 B线): the five-state machine
from ``configs/r4_learning_prereg.yaml`` (``status_states``) with
code-checkable entry conditions on every transition, PLUS the two
OPERATOR-GATED TERMINAL PATHS (Phase 3):

LEARNING_NOT_STARTED -> LEARNING_REPLAY_VERIFIED -> LEARNING_FORWARD_OBSERVED
    -> CHALLENGER_VALIDATED -> PROMOTION_PENDING_APPROVAL

    (any non-terminal state) -> RETIRED      [degradation + operator]
    (any non-terminal state) -> ROLLBACK     [operator + version switch]

Rules enforced here (fail closed):

- the linear chain is strictly linear: only the immediate next state is
  reachable; skips, repeats and backward moves raise :class:`LifecycleError`;
- every linear transition must carry machine-verifiable evidence:
  version hashes are RECOMPUTED from (method, train_end, weights) and
  compared, dates are compared against the real current date, counts
  and windows are checked — an unmet entry condition rejects the
  transition;
- ``LEARNING_FORWARD_OBSERVED`` requires a version record whose
  ``train_end`` is a genuinely ARRIVED forward date (after the replay
  cutoff, not in the future) whose recorded hash matches the recomputed
  version identity — a fabricated "we observed the future" record is
  refused;
- ``PROMOTION_PENDING_APPROVAL`` is TERMINAL: promotion to live requires
  separate operator approval outside this machine (no auto-promotion);
- ``RETIRED`` (terminal) requires BOTH the preregistered degradation
  evidence (at least :data:`DEGRADED_STREAK_FOR_RETIREMENT` consecutive
  DEGRADED verdicts for the named version — the daily watchdog of
  ``daily_degradation.py`` produces them) AND an explicit operator
  request (``requested_by`` + a ``request_date`` no later than today);
- ``ROLLBACK`` (terminal) requires an explicit operator request AND the
  version switch itself (``active_version`` = the previous version
  rolled back TO, ``from_version`` = the abandoned one, both non-empty
  and different); the machine's persisted evidence map IS the state
  file's record of the active-version switch (``active_version_of``);
- AUTO-TRIGGERING IS PROHIBITED: neither path fires on degradation data
  alone, an operator request alone, or any schedule — every attempt
  without the complete evidence is refused;
- ``RETIRED`` / ``ROLLBACK`` / ``PROMOTION_PENDING_APPROVAL`` are
  terminal — no transition leaves them;
- persistence is explicit (``save_machine`` / ``load_machine``); a
  missing state file means the fresh ``LEARNING_NOT_STARTED`` machine, a
  corrupt or vocabulary-drifted file fails closed on load, and the
  recorded history must re-walk as a legal chain (linear +1 steps or an
  operator-gated terminal step, never leaving a terminal state) ending
  at the recorded state.

State transitions are pure: :meth:`LifecycleMachine.transition` returns
a NEW machine and never mutates the one it was called on.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from trading_lab.strategy_learning.weight_learner import (
    LEARNING_METHOD,
    version_hash,
)

__all__ = [
    "STATES", "INITIAL_STATE", "STATE_FILE_SCHEMA", "MIN_EVALUATION_DAYS",
    "RETIRED", "ROLLBACK", "TERMINAL_STATES",
    "DEGRADED_STREAK_FOR_RETIREMENT",
    "LifecycleError", "LifecycleMachine", "active_version_of",
    "load_machine", "save_machine",
]

STATES: tuple[str, ...] = (
    "LEARNING_NOT_STARTED",
    "LEARNING_REPLAY_VERIFIED",
    "LEARNING_FORWARD_OBSERVED",
    "CHALLENGER_VALIDATED",
    "PROMOTION_PENDING_APPROVAL",
    # the two OPERATOR-GATED TERMINAL PATHS (Phase 3) — reachable from
    # any non-terminal state, never left once entered
    "RETIRED",
    "ROLLBACK",
)
INITIAL_STATE = STATES[0]
#: the linear five-state chain (configs/r4_learning_prereg.yaml)
LINEAR_STATES: tuple[str, ...] = STATES[:5]
#: states no transition may leave
TERMINAL_STATES: tuple[str, ...] = ("PROMOTION_PENDING_APPROVAL",
                                    "RETIRED", "ROLLBACK")
RETIRED = "RETIRED"
ROLLBACK = "ROLLBACK"
#: module-declared retirement bar: this many CONSECUTIVE DEGRADED daily
#: verdicts (the daily watchdog's vocabulary) are the degradation half
#: of a legal retirement — the operator request is the other half
DEGRADED_STREAK_FOR_RETIREMENT = 3
STATE_FILE_SCHEMA = "learning_lifecycle_v1"
#: module-declared minimum challenger evaluation window (trading days)
#: — declared conservatively; a challenger cannot be "validated" on a
#: window shorter than this
MIN_EVALUATION_DAYS = 20


class LifecycleError(ValueError):
    """An illegal transition, unmet entry condition, or unusable state
    file — always fail closed."""


def _require_date(value: Any, field_name: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise LifecycleError(
            f"{field_name} must be an ISO date, got {value!r}") from exc


def _require_nonempty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LifecycleError(f"{field_name} must be a non-empty string, "
                             f"got {value!r}")
    return value


# ---------------------------------------------------------------------------
# per-transition entry-condition checks (evidence -> normalized evidence)
# ---------------------------------------------------------------------------


def _entry_replay_verified(evidence: Mapping[str, Any],
                           today: dt.date) -> dict[str, Any]:
    """REPLAY_VERIFIED: the causal replay produced >= 2 parameter-changing
    versions (the C3 bar — identical weights across versions is not
    learning)."""
    count = evidence.get("replay_version_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 2:
        raise LifecycleError(
            "LEARNING_REPLAY_VERIFIED entry condition unmet: "
            f"replay_version_count must be an int >= 2, got {count!r}")
    diffs = evidence.get("replay_parameter_diffs")
    if not isinstance(diffs, (list, tuple)) or not diffs:
        raise LifecycleError(
            "LEARNING_REPLAY_VERIFIED entry condition unmet: "
            "replay_parameter_diffs must be non-empty (>= 2 versions with "
            "real parameter changes)")
    checked: dict[str, Any] = {
        "replay_version_count": count,
        "replay_parameter_diff_count": len(diffs),
    }
    if evidence.get("replay_last_train_end") is not None:
        checked["replay_last_train_end"] = _require_date(
            evidence["replay_last_train_end"],
            "replay_last_train_end").isoformat()
    return checked


def _entry_forward_observed(evidence: Mapping[str, Any],
                            today: dt.date) -> dict[str, Any]:
    """FORWARD_OBSERVED: a version record trained on genuinely arrived
    forward data. Verified structurally: the recorded hash must equal
    the recomputed ``version_hash(method, train_end, weights)``, the
    cutoff must be strictly after the replay's cutoff and must not lie
    in the future relative to the real current date."""
    record = evidence.get("forward_version")
    if not isinstance(record, dict):
        raise LifecycleError(
            "LEARNING_FORWARD_OBSERVED entry condition unmet: a "
            "forward_version record {version, train_end, weights} is "
            "required")
    train_end = _require_date(record.get("train_end"),
                              "forward_version.train_end")
    weights = record.get("weights")
    if not isinstance(weights, dict) or not weights:
        raise LifecycleError(
            "forward_version.weights must be a non-empty mapping")
    try:
        clean_weights = {str(k): float(v) for k, v in weights.items()}
    except (TypeError, ValueError) as exc:
        raise LifecycleError(
            f"forward_version.weights must be numeric: {exc}") from exc
    recorded = _require_nonempty_str(record.get("version"),
                                     "forward_version.version")
    method = record.get("method", LEARNING_METHOD)
    recomputed = version_hash(method, train_end, clean_weights)
    if recomputed != recorded:
        raise LifecycleError(
            "LEARNING_FORWARD_OBSERVED entry condition unmet: version "
            f"hash mismatch — recorded {recorded!r}, recomputed "
            f"{recomputed!r} from (method={method!r}, "
            f"train_end={train_end.isoformat()}, weights); the record is "
            "fabricated or drifted")
    replay_train_end = _require_date(evidence.get("replay_train_end"),
                                     "replay_train_end")
    if train_end <= replay_train_end:
        raise LifecycleError(
            "LEARNING_FORWARD_OBSERVED entry condition unmet: "
            f"train_end {train_end.isoformat()} is not genuinely forward "
            f"of the replay cutoff {replay_train_end.isoformat()}")
    if train_end > today:
        raise LifecycleError(
            "LEARNING_FORWARD_OBSERVED entry condition unmet: train_end "
            f"{train_end.isoformat()} has not genuinely arrived yet "
            f"(today {today.isoformat()}) — refusing to observe the "
            "future")
    return {
        "forward_version": {"version": recorded, "method": method,
                            "train_end": train_end.isoformat()},
        "replay_train_end": replay_train_end.isoformat(),
    }


def _entry_challenger_validated(evidence: Mapping[str, Any],
                                today: dt.date) -> dict[str, Any]:
    """CHALLENGER_VALIDATED: a challenger DIFFERENT from the incumbent
    beats it on preregistered criteria over an evaluation window of at
    least ``MIN_EVALUATION_DAYS`` trading days."""
    challenger = _require_nonempty_str(evidence.get("challenger_version"),
                                       "challenger_version")
    incumbent = _require_nonempty_str(evidence.get("incumbent_version"),
                                      "incumbent_version")
    if challenger == incumbent:
        raise LifecycleError(
            "CHALLENGER_VALIDATED entry condition unmet: challenger and "
            "incumbent versions must differ")
    if evidence.get("challenger_beats_incumbent") is not True:
        raise LifecycleError(
            "CHALLENGER_VALIDATED entry condition unmet: "
            "challenger_beats_incumbent must be a recorded True verdict")
    days = evidence.get("evaluation_days")
    if (not isinstance(days, int) or isinstance(days, bool)
            or days < MIN_EVALUATION_DAYS):
        raise LifecycleError(
            "CHALLENGER_VALIDATED entry condition unmet: evaluation_days "
            f"must be an int >= {MIN_EVALUATION_DAYS}, got {days!r}")
    return {"challenger_version": challenger,
            "incumbent_version": incumbent,
            "evaluation_days": days,
            "challenger_beats_incumbent": True}


def _entry_promotion_request(evidence: Mapping[str, Any],
                             today: dt.date) -> dict[str, Any]:
    """PROMOTION_PENDING_APPROVAL: an explicit operator approval request,
    dated no later than today. The machine stops here — the actual
    promotion decision is a separate, human sign-off."""
    requested_by = _require_nonempty_str(evidence.get("requested_by"),
                                         "requested_by")
    request_date = _require_date(evidence.get("request_date"),
                                 "request_date")
    if request_date > today:
        raise LifecycleError(
            "PROMOTION_PENDING_APPROVAL entry condition unmet: "
            f"request_date {request_date.isoformat()} is in the future "
            f"(today {today.isoformat()})")
    return {"requested_by": requested_by,
            "request_date": request_date.isoformat()}


def _operator_request(evidence: Mapping[str, Any], path: str,
                      today: dt.date) -> dict[str, Any]:
    """The operator half of both terminal paths: a named requester and a
    request date no later than today (a future-dated request is a
    fabricated one)."""
    requested_by = _require_nonempty_str(evidence.get("requested_by"),
                                         f"{path}.requested_by")
    request_date = _require_date(evidence.get("request_date"),
                                 f"{path}.request_date")
    if request_date > today:
        raise LifecycleError(
            f"{path} entry condition unmet: request_date "
            f"{request_date.isoformat()} is in the future (today "
            f"{today.isoformat()}) — auto-triggering is prohibited")
    return {"requested_by": requested_by,
            "request_date": request_date.isoformat()}


def _entry_retired(evidence: Mapping[str, Any],
                   today: dt.date) -> dict[str, Any]:
    """RETIRED: BOTH halves required — the preregistered degradation
    evidence (>= DEGRADED_STREAK_FOR_RETIREMENT consecutive DEGRADED
    daily verdicts for the named version) AND the operator request.
    Auto-triggering is prohibited: degradation data alone never retires
    a version."""
    version = _require_nonempty_str(evidence.get("version"),
                                    "version")
    streak = evidence.get("consecutive_degraded_days")
    if (not isinstance(streak, int) or isinstance(streak, bool)
            or streak < DEGRADED_STREAK_FOR_RETIREMENT):
        raise LifecycleError(
            "RETIRED entry condition unmet: consecutive_degraded_days "
            "must be an int >= "
            f"{DEGRADED_STREAK_FOR_RETIREMENT} (consecutive DEGRADED "
            f"daily verdicts), got {streak!r} — degradation data alone "
            "never retires a version (auto-trigger prohibited)")
    return {"version": version,
            "consecutive_degraded_days": streak,
            **_operator_request(evidence, "RETIRED", today)}


def _entry_rollback(evidence: Mapping[str, Any],
                    today: dt.date) -> dict[str, Any]:
    """ROLLBACK: the operator request AND the version switch itself —
    ``active_version`` (the previous version rolled back TO) and
    ``from_version`` (the abandoned one), both non-empty and different.
    The normalized evidence is what the persisted state file records as
    the active-version switch."""
    active_version = _require_nonempty_str(evidence.get("active_version"),
                                           "active_version")
    from_version = _require_nonempty_str(evidence.get("from_version"),
                                         "from_version")
    if active_version == from_version:
        raise LifecycleError(
            "ROLLBACK entry condition unmet: active_version and "
            "from_version must differ — a rollback to the running "
            "version is not a rollback")
    return {"active_version": active_version,
            "from_version": from_version,
            **_operator_request(evidence, "ROLLBACK", today)}


_ENTRY_CHECKS = {
    "LEARNING_REPLAY_VERIFIED": _entry_replay_verified,
    "LEARNING_FORWARD_OBSERVED": _entry_forward_observed,
    "CHALLENGER_VALIDATED": _entry_challenger_validated,
    "PROMOTION_PENDING_APPROVAL": _entry_promotion_request,
    RETIRED: _entry_retired,
    ROLLBACK: _entry_rollback,
}


# ---------------------------------------------------------------------------
# the machine
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LifecycleMachine:
    """Immutable lifecycle (linear chain + the two operator-gated
    terminal paths). ``transition`` validates and returns a NEW machine;
    ``evidence`` maps each reached state to its normalized (verified)
    entry evidence."""

    current_state: str = INITIAL_STATE
    history: tuple[dict[str, str], ...] = ()
    evidence: Mapping[str, dict[str, Any]] = field(
        default_factory=dict)

    def __post_init__(self) -> None:
        if self.current_state not in STATES:
            raise LifecycleError(
                f"unknown lifecycle state {self.current_state!r}, "
                f"expected one of {list(STATES)}")

    def transition(self, to_state: str, *, evidence: Mapping[str, Any],
                   today: dt.date) -> "LifecycleMachine":
        """Validate the transition and return the new machine (the
        current one is never mutated). Linear targets must be the
        immediate next state; RETIRED / ROLLBACK are reachable from any
        non-terminal state with their full evidence; terminal states
        accept no outgoing transitions."""
        if to_state not in STATES:
            raise LifecycleError(
                f"unknown target state {to_state!r}, expected one of "
                f"{list(STATES)}")
        if to_state == self.current_state:
            raise LifecycleError(
                f"illegal transition: already at {to_state}")
        if self.current_state in TERMINAL_STATES:
            raise LifecycleError(
                f"illegal transition: {self.current_state} is terminal — "
                "no transition leaves it (promotion requires a separate "
                "operator sign-off, never this machine)")
        if today is None:
            raise LifecycleError(
                "transition requires the real current date (today)")
        if to_state in (RETIRED, ROLLBACK):
            pass   # operator-gated terminal path: any non-terminal origin
        elif STATES.index(to_state) != STATES.index(self.current_state) + 1:
            raise LifecycleError(
                f"illegal transition: {self.current_state} -> {to_state} "
                "(only the immediate next state is reachable; skips, "
                "repeats and backward moves are rejected)")
        checked = _ENTRY_CHECKS[to_state](evidence or {}, today)
        digest = hashlib.sha256(
            json.dumps(checked, sort_keys=True, ensure_ascii=False)
            .encode("utf-8")).hexdigest()
        entry = {
            "from": self.current_state,
            "to": to_state,
            "evidence_sha256": digest,
        }
        new_evidence = dict(self.evidence)
        new_evidence[to_state] = checked
        return LifecycleMachine(
            current_state=to_state,
            history=self.history + (entry,),
            evidence=new_evidence)


# ---------------------------------------------------------------------------
# persistence (atomic; fail closed on corruption or inconsistency)
# ---------------------------------------------------------------------------


def save_machine(machine: LifecycleMachine, path: Path) -> None:
    """Persist the machine (atomic tmp + replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": STATE_FILE_SCHEMA,
        "current_state": machine.current_state,
        "history": list(machine.history),
        "evidence": {k: dict(v) for k, v in machine.evidence.items()},
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)
        + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_machine(path: Path) -> LifecycleMachine:
    """Load the machine from ``path``. A missing file is the fresh
    ``LEARNING_NOT_STARTED`` machine (never transitioned). A corrupt,
    wrong-schema, unknown-state or internally inconsistent file raises
    :class:`LifecycleError` — the recorded history must re-walk as a
    legal chain (linear +1 steps or an operator-gated terminal step,
    never leaving a terminal state) ending exactly at the recorded
    state."""
    path = Path(path)
    if not path.is_file():
        return LifecycleMachine()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LifecycleError(
            f"corrupt lifecycle state file {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise LifecycleError(
            f"lifecycle state file {path} must contain a JSON mapping")
    if payload.get("schema") != STATE_FILE_SCHEMA:
        raise LifecycleError(
            f"lifecycle state schema drift: {payload.get('schema')!r} != "
            f"{STATE_FILE_SCHEMA!r} — refusing the file (fail closed)")
    state = payload.get("current_state")
    if state not in STATES:
        raise LifecycleError(
            f"lifecycle state file records unknown state {state!r}")
    history_raw = payload.get("history", [])
    if not isinstance(history_raw, list):
        raise LifecycleError("lifecycle history must be a list")
    evidence_raw = payload.get("evidence", {})
    if not isinstance(evidence_raw, dict):
        raise LifecycleError("lifecycle evidence must be a mapping")

    expected = INITIAL_STATE
    history: list[dict[str, str]] = []
    for step in history_raw:
        if not isinstance(step, dict):
            raise LifecycleError("lifecycle history steps must be mappings")
        step_from = step.get("from")
        step_to = step.get("to")
        if step_from != expected or step_to not in STATES:
            raise LifecycleError(
                f"lifecycle history inconsistent at {step!r}: recorded "
                f"state {state!r} is not supported by the recorded "
                "transition chain (fail closed)")
        if expected in TERMINAL_STATES:
            raise LifecycleError(
                f"lifecycle history contains a transition OUT of the "
                f"terminal state {expected!r} at {step!r} — terminal "
                "states are never left (fail closed)")
        if step_to in (RETIRED, ROLLBACK):
            pass   # operator-gated terminal path: legal from anywhere
        elif STATES.index(step_to) != STATES.index(step_from) + 1:
            raise LifecycleError(
                f"lifecycle history contains an illegal transition at "
                f"{step!r} — skips/backward moves are not part of the "
                "state machine vocabulary (fail closed)")
        expected = step_to
        history.append({"from": str(step_from), "to": str(step_to),
                        **{k: str(v) for k, v in step.items()
                           if k in ("evidence_sha256", "at")}})
    if expected != state:
        raise LifecycleError(
            f"lifecycle history ends at {expected!r} but the file "
            f"records {state!r} — refusing the state (fail closed)")
    return LifecycleMachine(
        current_state=state, history=tuple(history),
        evidence=evidence_raw)


def active_version_of(machine: LifecycleMachine) -> str | None:
    """The active version recorded at the ROLLBACK transition (None
    while no rollback happened) — the state file's own record of the
    active-version switch."""
    checked = machine.evidence.get(ROLLBACK)
    if not isinstance(checked, Mapping):
        return None
    active = checked.get("active_version")
    return str(active) if isinstance(active, str) and active else None
