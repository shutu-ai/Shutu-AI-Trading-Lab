"""DAILY degradation detection (R6 B线 Phase 3): the preregistered
watchdog rules evaluated EVERY trading day for the CURRENTLY ACTIVE
learning version — deliberately DECOUPLED from the learning cycle.

``daily_loop.evaluate_previous_version_degradation`` (the register
watchdog) judges a version only once, when the NEXT version's train_end
closes its application period; a version can sit degraded for a month
with no verdict. This module closes that gap: the input is the SHADOW
ACCOUNT's own engine-flow equity stream (``state\\shadow\\learning_blend``
``daily_state.json`` completed cycles — real OMS/FakeBroker fills and
fee costs, not a paper rule stream), split per active version
(``blend.active_version_for`` causal semantics) and pushed through the
SAME preregistered rules (``degradation.evaluate_degradation``) on every
run. No new version is required — a single-version register is judged
the same as a full one.

Honesty (repo discipline §7):

- ``NOT_EVALUABLE`` is a first-class verdict recorded with its real
  reason (no active version, no shadow state, empty stream, every rule
  unjudgeable) — it is never silently mapped to OK;
- a stream whose last session is beyond the declared ``today`` is
  refused outright (the challenger's fail-closed clock rule);
- results append to ``state\\learning\\degradation_daily.json``:
  append-style (newest entry first, one entry per evaluated
  day/version/stream-end, ``evaluated_at`` on every entry). A re-run
  over the SAME day + version + stream end REPLACES its prior entry —
  an idempotent replay never doubles the history — and the file is
  capped at :data:`HISTORY_CAP` entries.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Sequence

from trading_lab.strategy_learning.blend import active_version_for
from trading_lab.strategy_learning.daily_loop import (
    curve_daily_returns,
    load_versions_state,
)
from trading_lab.strategy_learning.degradation import (
    STATUS_DEGRADED,
    STATUS_OK,
    evaluate_degradation,
)
from trading_lab.strategy_learning.runtime_isolation import (
    refuse_production_write_under_pytest,
)

UTC = dt.timezone.utc

__all__ = [
    "DEGRADATION_DAILY_SCHEMA", "DEFAULT_SHADOW_STATE_DIR",
    "DEFAULT_STATE_PATH", "STATUS_NOT_EVALUABLE", "HISTORY_CAP",
    "DegradationStateError", "shadow_equity_stamps",
    "shadow_daily_returns", "evaluate_daily_degradation",
    "update_degradation_daily_state", "run_daily_degradation",
]

DEGRADATION_DAILY_SCHEMA = "learning_degradation_daily_v1"
#: the learning-blend shadow account's state dir (the engine-flow source)
DEFAULT_SHADOW_STATE_DIR = Path(r"C:\shutu\state\shadow\learning_blend")
DEFAULT_STATE_PATH = Path(r"C:\shutu\state\learning\degradation_daily.json")
STATUS_NOT_EVALUABLE = "NOT_EVALUABLE"
#: appended entries kept in the file (about 1.5 years of trading days)
HISTORY_CAP = 400
#: where the stream comes from — disclosed on every entry
STREAM_SOURCE = "shadow_learning_blend_engine_flow"


class DegradationStateError(RuntimeError):
    """The shadow state or the daily-degradation file is missing-required,
    corrupt or schema-drifted — fail closed, never overwrite."""


# ---------------------------------------------------------------------------
# the shadow account's engine-flow stream
# ---------------------------------------------------------------------------


def shadow_equity_stamps(daily_state: Mapping) -> list[tuple[dt.date,
                                                              Decimal]]:
    """Completed-cycle records -> ``(session_date, equity)`` stamps,
    sorted and deduplicated (the later record wins a duplicate date).
    Cycles without an evaluable equity (CALENDAR_BLOCKED, unmarkable
    book) are skipped — a missing mark is never guessed into a price."""
    out: dict[dt.date, Decimal] = {}
    for record in daily_state.get("completed_cycles", []):
        if not isinstance(record, Mapping) or record.get("equity") is None:
            continue
        session = record.get("session_date")
        if not isinstance(session, str):
            continue
        try:
            day = dt.date.fromisoformat(session)
            equity = Decimal(str(record["equity"]))
        except (ValueError, InvalidOperation, ArithmeticError):
            continue
        if equity > 0:
            out[day] = equity
    return sorted(out.items())


def shadow_daily_returns(shadow_state_dir: Path
                         ) -> list[tuple[dt.date, float]]:
    """The shadow account's daily log-return stream from its own engine
    flow (``daily_state.json``). A missing or corrupt state file raises
    :class:`DegradationStateError` — the caller records NOT_EVALUABLE
    with the real reason instead of inventing a stream."""
    path = Path(shadow_state_dir) / "daily_state.json"
    if not path.is_file():
        raise DegradationStateError(
            f"no shadow-account state at {path} — the learning-blend "
            "account has not run yet (NO_SHADOW_STATE)")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DegradationStateError(
            f"corrupt shadow-account state {path}: {exc}") from exc
    if not isinstance(payload, dict) \
            or not isinstance(payload.get("completed_cycles"), list):
        raise DegradationStateError(
            f"shadow-account state {path} carries no completed_cycles "
            "list (schema drift — fail closed)")
    stamps = shadow_equity_stamps(payload)
    if len(stamps) < 2:
        raise DegradationStateError(
            f"shadow-account state {path} holds fewer than two markable "
            "sessions — no return stream exists yet "
            "(EMPTY_SHADOW_STREAM)")
    # curve_daily_returns consumes contemporaneous equity stamps with
    # datetime stamps (the research-curve shape) — lift session dates
    # into UTC stamps; the gap rule (>31d breaks the link) is kept.
    dt_stamps = [(dt.datetime.combine(d, dt.time(21, 0), tzinfo=UTC), e)
                 for d, e in stamps]
    return curve_daily_returns(dt_stamps)


# ---------------------------------------------------------------------------
# the daily evaluation (pure)
# ---------------------------------------------------------------------------


def evaluate_daily_degradation(
    shadow_stream: Sequence[tuple[dt.date, float]],
    versions: Sequence[Mapping],
    *,
    today: dt.date,
    evaluated_at: str | None = None,
) -> dict[str, object]:
    """Judge the version ACTIVE on the stream's last session over its
    application period (every stream date whose active version is the
    same one), with the PREVIOUS version's application period as the
    drawdown baseline. All rules unjudgeable -> ``NOT_EVALUABLE``;
    any fired rule -> ``DEGRADED``; otherwise ``OK`` with any
    unjudgeable rule disclosed in ``rules_not_evaluable``."""
    if today is None:
        raise ValueError("today must be the real current date (explicit)")
    evaluated_at = evaluated_at or dt.datetime.now(
        dt.timezone.utc).isoformat(timespec="seconds")
    stream = [(d, float(r)) for d, r in shadow_stream]
    base: dict[str, object] = {
        "stream_source": STREAM_SOURCE,
        "stream_last_session": (stream[-1][0].isoformat()
                                if stream else None),
        "evaluated_at": evaluated_at,
    }
    if not stream:
        return {**base, "status": STATUS_NOT_EVALUABLE, "version": None,
                "reason": "EMPTY_SHADOW_STREAM: the shadow account has "
                          "no markable session pair yet",
                "reasons": [], "applied_days": 0, "applied_window": None,
                "rules_not_evaluable": []}
    last_day = stream[-1][0]
    if last_day > today:
        raise ValueError(
            f"DAILY_DEGRADATION_REFUSED: the shadow stream reaches "
            f"{last_day.isoformat()}, beyond the declared date "
            f"{today.isoformat()} — refusing to evaluate sessions that "
            "have not genuinely arrived (fail closed)")
    version = active_version_for(list(versions), last_day)
    if version is None:
        return {**base, "status": STATUS_NOT_EVALUABLE, "version": None,
                "reason": (
                    "NO_ACTIVE_VERSION: no registered version is active "
                    f"on {last_day.isoformat()} (train_end strictly "
                    "before it) — the learning blend does not exist yet"),
                "reasons": [], "applied_days": 0, "applied_window": None,
                "rules_not_evaluable": []}

    def _period(entry: Mapping) -> list[tuple[dt.date, float]]:
        return [(d, r) for d, r in stream
                if active_version_for(list(versions), d)
                is entry] if entry else []

    applied = _period(version)
    if not applied:
        return {**base, "status": STATUS_NOT_EVALUABLE,
                "version": str(version["version"]),
                "reason": (
                    "EMPTY_APPLIED_STREAM: the shadow account holds no "
                    f"session under the active version "
                    f"{str(version['version'])[:12]} — nothing to judge"),
                "reasons": [], "applied_days": 0, "applied_window": None,
                "rules_not_evaluable": []}
    baseline: list[tuple[dt.date, float]] | None = None
    index = next((i for i, v in enumerate(versions)
                  if str(v.get("version")) == str(version["version"])), None)
    if index is not None and index >= 1:
        previous = versions[index - 1]
        baseline = [(d, r) for d, r in stream
                    if active_version_for(list(versions), d) is previous]
    result = evaluate_degradation(applied, baseline)
    unevaluable = list(result["details"]["rules_not_evaluable"])
    if len(unevaluable) >= 2 and not result["reasons"]:
        # every rule unjudgeable: OK would be a fabricated pass
        status, reason = STATUS_NOT_EVALUABLE, (
            "ALL_RULES_NOT_EVALUABLE: " + "; ".join(unevaluable))
    elif result["reasons"]:
        status, reason = STATUS_DEGRADED, "; ".join(result["reasons"])
    else:
        status, reason = STATUS_OK, (
            "preregistered watchdog rules show no degradation"
            + (f" (not evaluable: {'; '.join(unevaluable)})"
               if unevaluable else ""))
    return {**base, "status": status,
            "version": str(version["version"]), "reason": reason,
            "reasons": list(result["reasons"]),
            "applied_days": len(applied),
            "applied_window": [applied[0][0].isoformat(),
                               applied[-1][0].isoformat()],
            "rules_not_evaluable": unevaluable}


# ---------------------------------------------------------------------------
# the append-style daily file (atomic; capped; fail closed on corruption)
# ---------------------------------------------------------------------------


def _entry_key(entry: Mapping) -> tuple[str, str, str]:
    return (str(entry.get("as_of")), str(entry.get("version")),
            str(entry.get("stream_last_session")))


def update_degradation_daily_state(
    evaluation: Mapping[str, object],
    *,
    state_path: Path,
    today: dt.date,
    history_cap: int = HISTORY_CAP,
) -> dict[str, object]:
    """Merge one daily evaluation into the append-style state JSON
    (atomic tmp+replace). Entries are kept newest-first; a re-run over
    the same (day, version, stream-end) key replaces its prior entry;
    the file is capped at ``history_cap`` entries."""
    if history_cap < 1:
        raise ValueError(f"history_cap must be >= 1, got {history_cap}")
    state_path = Path(state_path)
    refuse_production_write_under_pytest(
        state_path, default_path=DEFAULT_STATE_PATH,
        error=DegradationStateError, label="daily-degradation ledger")
    entries: list[dict[str, object]] = []
    if state_path.is_file():
        try:
            payload = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DegradationStateError(
                f"corrupt daily-degradation state {state_path}: "
                f"{exc}") from exc
        if not isinstance(payload, dict) \
                or payload.get("schema") != DEGRADATION_DAILY_SCHEMA:
            found = payload.get("schema") if isinstance(payload, dict) \
                else repr(type(payload))
            raise DegradationStateError(
                f"daily-degradation state schema drift in {state_path}: "
                f"{found!r} != {DEGRADATION_DAILY_SCHEMA!r} — refusing "
                "the file (fail closed)")
        recorded = payload.get("entries", [])
        if isinstance(recorded, list):
            entries = [dict(e) for e in recorded if isinstance(e, dict)]
    fresh = {
        "as_of": today.isoformat(),
        "status": evaluation.get("status"),
        "version": evaluation.get("version"),
        "reason": evaluation.get("reason"),
        "reasons": list(evaluation.get("reasons", [])),
        "applied_days": evaluation.get("applied_days"),
        "applied_window": evaluation.get("applied_window"),
        "stream_source": evaluation.get("stream_source", STREAM_SOURCE),
        "stream_last_session": evaluation.get("stream_last_session"),
        "rules_not_evaluable": list(evaluation.get("rules_not_evaluable",
                                                  [])),
        "evaluated_at": evaluation.get("evaluated_at"),
    }
    key = _entry_key(fresh)
    entries = [e for e in entries if _entry_key(e) != key]
    entries.insert(0, fresh)
    state: dict[str, object] = {
        "schema": DEGRADATION_DAILY_SCHEMA,
        "as_of": today.isoformat(),
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds"),
        "status": fresh["status"],
        "version": fresh["version"],
        "reason": fresh["reason"],
        "stream_source": STREAM_SOURCE,
        "evaluated_at": fresh["evaluated_at"],
        "entries": entries[:history_cap],
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(state_path.name + ".tmp")
    tmp.write_text(
        json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False)
        + "\n", encoding="utf-8")
    os.replace(tmp, state_path)
    return state


# ---------------------------------------------------------------------------
# the orchestrator (shadow state + register -> verdict -> daily file)
# ---------------------------------------------------------------------------


def run_daily_degradation(
    *,
    shadow_state_dir: Path = DEFAULT_SHADOW_STATE_DIR,
    versions_path: Path,
    state_path: Path | None = None,
    today: dt.date,
    evaluated_at: str | None = None,
) -> dict[str, object]:
    """One daily evaluation: the shadow account's engine-flow stream
    judged for the currently active version and appended to the
    daily-degradation file. Every NOT_EVALUABLE path is recorded with
    its real reason — the daily watchdog's honest answer is the answer."""
    if today is None:
        raise ValueError("today must be the real current date (explicit)")
    state_path = Path(state_path) if state_path is not None \
        else DEFAULT_STATE_PATH
    register = load_versions_state(Path(versions_path))
    versions = list(register.get("versions", []))
    try:
        stream = shadow_daily_returns(shadow_state_dir)
    except DegradationStateError as exc:
        evaluation: dict[str, object] = {
            "status": STATUS_NOT_EVALUABLE, "version": None,
            "reason": str(exc), "reasons": [], "applied_days": 0,
            "applied_window": None, "rules_not_evaluable": [],
            "stream_last_session": None,
            "stream_source": STREAM_SOURCE,
            "evaluated_at": evaluated_at or dt.datetime.now(
                dt.timezone.utc).isoformat(timespec="seconds"),
        }
    else:
        evaluation = evaluate_daily_degradation(
            stream, versions, today=today, evaluated_at=evaluated_at)
    return update_degradation_daily_state(
        evaluation, state_path=state_path, today=today)
