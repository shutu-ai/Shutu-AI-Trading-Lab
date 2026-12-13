"""Champion–Challenger competition (R6 B线): the registered learning
blend (``learning_blend`` — the CHALLENGER) versus the fixed 70/30
core-satellite account (``core_satellite_70_30`` — the INCUMBENT),
compared on the SAME window's daily return streams.

UNIFIED METHODOLOGY (Phase 3): both streams are ENGINE streams — the
same ``BacktestEngine`` (``DEFAULT_COST`` fees + ``DEFAULT_EXECUTION``
T+2 settlement) over the same research-window snapshot, produced by the
same ``strategy_daily_returns`` run (the incumbent via the
``incumbent_engine`` core-satellite driver, the challenger via the
causal blend of the library strategies' engine streams). The deleted
cost-free rule stream (``BASIS_RULE_LEGACY``) never enters a verdict
again: a comparison is legal ONLY between two streams carrying
:data:`BASIS_ENGINE`; anything else is ``NOT_COMPARABLE`` — no Sharpe,
no comparison window, and never a LEADING conclusion (the zero-denominator
honesty rule: an incomparable basis is not a loss for either side).

Preregistered comparison (declared here, before any live application):
the trailing :data:`COMPARISON_WINDOW_DAYS` (20) trading-day Sharpe of
the challenger stream is compared with the incumbent's on the common
trading days — CHALLENGER_LEADING when strictly greater, otherwise
INCUMBENT_LEADING (a tie goes to the incumbent). Fewer common trading
days than the window -> INSUFFICIENT_DATA with the real count: a
verdict is never fabricated from a window that does not exist.

RECORDING ONLY: the result is written to the challenger state JSON
(default ``C:\\shutu\\state\\learning\\challenger.json``). This module
NEVER promotes anything — promotion is prohibited here; the lifecycle
machine owns state transitions and promotion to live requires a
separate operator sign-off. Each evaluation appends to the state's
rolling history (capped) so the competition trail stays inspectable.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Mapping, Sequence

from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.strategy_learning.blend import (
    causal_blend_stream,
    latest_version,
)
from trading_lab.strategy_learning.daily_loop import (
    VersionsStateError,
    load_versions_state,
    strategy_daily_returns,
)
from trading_lab.strategy_learning.degradation import rolling_sharpe
from trading_lab.strategy_learning.runtime_isolation import (
    refuse_production_write_under_pytest,
)
from trading_lab.strategy_learning.incumbent_engine import (
    run_core_satellite_70_30,
)

__all__ = [
    "CHALLENGER_ID", "INCUMBENT_ID", "COMPARISON_WINDOW_DAYS",
    "STATE_SCHEMA", "STATUS_CHALLENGER_LEADING", "STATUS_INCUMBENT_LEADING",
    "STATUS_INSUFFICIENT_DATA", "STATUS_NOT_COMPARABLE",
    "BASIS_ENGINE", "BASIS_RULE_LEGACY",
    "DEFAULT_STATE_PATH", "HISTORY_CAP",
    "ChallengerStateError", "incumbent_engine_stream",
    "evaluate_challenger", "update_challenger_state",
    "run_challenger_evaluation",
]

CHALLENGER_ID = "learning_blend"
#: the fixed incumbent — the SAME rule as the R5 shadow account
#: core_satellite_70_30 (business/shadow.py), never re-fitted
INCUMBENT_ID = "core_satellite_70_30"
COMPARISON_WINDOW_DAYS = 20
STATE_SCHEMA = "challenger_state_v1"
STATUS_CHALLENGER_LEADING = "CHALLENGER_LEADING"
STATUS_INCUMBENT_LEADING = "INCUMBENT_LEADING"
STATUS_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
#: the verdict when the two streams' bases differ — never a LEADING one
STATUS_NOT_COMPARABLE = "NOT_COMPARABLE"
DEFAULT_STATE_PATH = Path(r"C:\shutu\state\learning\challenger.json")
#: rolling history entries kept in the state file
HISTORY_CAP = 60

#: the ONE legal comparison basis: both streams are BacktestEngine runs
#: under DEFAULT_COST (+ DEFAULT_EXECUTION's T+2 settlement) — engine
#: fees inside the daily returns, the same dataset/code contract
BASIS_ENGINE = "engine_default_cost_cash_v2"
#: the DELETED legacy basis (a cost-free weighted-log rule stream) —
#: kept as a named constant only so tests and disclosures can name what
#: is no longer comparable; production never produces it again
BASIS_RULE_LEGACY = "rule_stream_cost_free_v1"

#: both bases are disclosed on every recorded evaluation
BASES_DISCLOSURE = {
    "challenger": BASIS_ENGINE,
    "incumbent": BASIS_ENGINE,
    "challenger_detail": (
        "causal application stream of the registered learning versions "
        "over the library strategies' ENGINE streams (BacktestEngine, "
        "DEFAULT_COST fees, T+2 settlement)"),
    "incumbent_detail": (
        "fixed 70/30 core-satellite rule driven through the SAME engine "
        "(incumbent_engine.run_core_satellite_70_30: core 35/35 SPY/QQQ "
        "+ 30% satellite while 20d vol <= 25%, else cash; ENGINE fees "
        "included — the legacy cost-free rule stream is deleted)"),
    "legacy_basis_not_comparable": BASIS_RULE_LEGACY,
}
PROMOTION_NOTE = (
    "PROHIBITED: this competition only RECORDS status — auto-promotion "
    "is disabled; promotion requires a separate operator sign-off via "
    "the lifecycle machine (lifecycle.py)")


class ChallengerStateError(RuntimeError):
    """The challenger state file is corrupt or schema-drifted — fail
    closed, never overwrite an unreadable history."""


# ---------------------------------------------------------------------------
# the incumbent ENGINE stream (same run as the library strategies)
# ---------------------------------------------------------------------------


def incumbent_engine_stream(
    snapshot_dir: Path, *, repo_root: Path,
    window_start: dt.date = dt.date(2020, 7, 27),
    bundle=None,
) -> tuple[list[tuple[dt.date, float]], dict[str, str], dt.date]:
    """The fixed 70/30 core-satellite incumbent's daily log-return
    stream over the research window — produced by the SAME
    ``strategy_daily_returns`` run machinery as the challenger's library
    streams (one snapshot, one window, one engine configuration, fees
    inside). Returns (stream, contract, window_end)."""
    streams, contract, window_end = strategy_daily_returns(
        snapshot_dir, repo_root=repo_root, window_start=window_start,
        bundle=bundle,
        extra_drivers={INCUMBENT_ID: run_core_satellite_70_30})
    return streams[INCUMBENT_ID], contract, window_end


# ---------------------------------------------------------------------------
# the comparison verdict
# ---------------------------------------------------------------------------


def evaluate_challenger(
    challenger_stream: Sequence[tuple[dt.date, float]],
    incumbent_stream: Sequence[tuple[dt.date, float]],
    *,
    challenger_basis: str,
    incumbent_basis: str,
    today: dt.date,
    window_days: int = COMPARISON_WINDOW_DAYS,
) -> dict[str, object]:
    """The preregistered trailing-window Sharpe comparison on the
    COMMON trading days of both streams (pure — no IO). ``today`` is
    the declared clock: a comparison window reaching beyond it is
    refused (sessions that have not genuinely arrived are never
    evaluated). BOTH bases must be :data:`BASIS_ENGINE` — any other
    pairing is ``NOT_COMPARABLE`` with no Sharpe and no window, and can
    never yield a LEADING verdict."""
    if challenger_basis != BASIS_ENGINE \
            or incumbent_basis != BASIS_ENGINE:
        offending = [b for b, name in (
            (challenger_basis, "challenger"),
            (incumbent_basis, "incumbent")) if b != BASIS_ENGINE]
        return {
            "status": STATUS_NOT_COMPARABLE,
            "reason": (
                f"NOT_COMPARABLE:bases {[challenger_basis, incumbent_basis]!r}"
                f" are not both {BASIS_ENGINE!r} (offending: "
                f"{offending}) — the comparison is only legal between "
                "two ENGINE-caliber streams; no Sharpe, no window, no "
                "LEADING verdict is produced"),
            "challenger_sharpe": None,
            "incumbent_sharpe": None,
            "evaluation_days": 0,
            "window_days": window_days,
            "comparison_window": None,
            "bases": {"challenger": challenger_basis,
                      "incumbent": incumbent_basis},
        }
    challenger_by = {d: r for d, r in challenger_stream}
    incumbent_by = {d: r for d, r in incumbent_stream}
    common = sorted(set(challenger_by) & set(incumbent_by))
    if common and common[-1] > today:
        raise ValueError(
            f"CHALLENGER_REFUSED:common data reaches {common[-1].isoformat()}, "
            f"beyond the declared date {today.isoformat()} — refusing to "
            "evaluate on sessions that have not arrived (fail closed)")
    if len(common) < window_days:
        return {
            "status": STATUS_INSUFFICIENT_DATA,
            "reason": (
                f"INSUFFICIENT_DATA:{len(common)} common trading days < "
                f"the {window_days}-day comparison window — no verdict "
                "is fabricated"),
            "challenger_sharpe": None,
            "incumbent_sharpe": None,
            "evaluation_days": len(common),
            "window_days": window_days,
            "comparison_window": None,
            "bases": {"challenger": challenger_basis,
                      "incumbent": incumbent_basis},
        }
    trailing = common[-window_days:]
    challenger_sharpe = rolling_sharpe(
        [(d, challenger_by[d]) for d in trailing], window_days)[-1][1]
    incumbent_sharpe = rolling_sharpe(
        [(d, incumbent_by[d]) for d in trailing], window_days)[-1][1]
    status = (STATUS_CHALLENGER_LEADING
              if challenger_sharpe > incumbent_sharpe
              else STATUS_INCUMBENT_LEADING)
    return {
        "status": status,
        "reason": (
            f"trailing {window_days}-day Sharpe: challenger "
            f"{_fmt_sharpe(challenger_sharpe)} vs incumbent "
            f"{_fmt_sharpe(incumbent_sharpe)} -> {status}"),
        "challenger_sharpe": _fmt_sharpe(challenger_sharpe),
        "incumbent_sharpe": _fmt_sharpe(incumbent_sharpe),
        "evaluation_days": window_days,
        "window_days": window_days,
        "comparison_window": [trailing[0].isoformat(),
                              trailing[-1].isoformat()],
        "bases": {"challenger": challenger_basis,
                  "incumbent": incumbent_basis},
    }


def _fmt_sharpe(value: float) -> float:
    """Round a finite Sharpe for JSON; infinities stay textual."""
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return round(float(value), 6)


# ---------------------------------------------------------------------------
# the state file (atomic; history capped; fail closed on corruption)
# ---------------------------------------------------------------------------


def update_challenger_state(
    evaluation: Mapping[str, object],
    *,
    state_path: Path,
    today: dt.date,
    challenger_version: str | None = None,
    history_cap: int = HISTORY_CAP,
) -> dict[str, object]:
    """Merge one evaluation into the challenger state JSON (atomic
    tmp+replace; the newest history entry first, capped at
    ``history_cap``). Records status ONLY — never promotes."""
    state_path = Path(state_path)
    refuse_production_write_under_pytest(
        state_path, default_path=DEFAULT_STATE_PATH,
        error=ChallengerStateError, label="challenger state file")
    history: list[dict[str, object]] = []
    if state_path.is_file():
        try:
            payload = json.loads(
                state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ChallengerStateError(
                f"corrupt challenger state {state_path}: {exc}") from exc
        if not isinstance(payload, dict) \
                or payload.get("schema") != STATE_SCHEMA:
            found = payload.get("schema") if isinstance(payload, dict) \
                else repr(type(payload))
            raise ChallengerStateError(
                f"challenger state schema drift in {state_path}: "
                f"{found!r} != {STATE_SCHEMA!r} — refusing the file "
                "(fail closed)")
        recorded = payload.get("history", [])
        if isinstance(recorded, list):
            history = [dict(h) for h in recorded if isinstance(h, dict)]
    if history_cap < 1:
        raise ValueError(f"history_cap must be >= 1, got {history_cap}")
    history.insert(0, {
        "as_of": today.isoformat(),
        "status": evaluation.get("status"),
        "challenger_version": challenger_version,
        "challenger_sharpe": evaluation.get("challenger_sharpe"),
        "incumbent_sharpe": evaluation.get("incumbent_sharpe"),
        "evaluation_days": evaluation.get("evaluation_days"),
    })
    bases = dict(evaluation.get("bases") or {})
    state: dict[str, object] = {
        "schema": STATE_SCHEMA,
        "as_of": today.isoformat(),
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds"),
        "status": evaluation.get("status"),
        "reason": evaluation.get("reason"),
        "window_days": evaluation.get("window_days",
                                      COMPARISON_WINDOW_DAYS),
        "evaluation_days": evaluation.get("evaluation_days"),
        "comparison_window": evaluation.get("comparison_window"),
        "challenger": {
            "id": CHALLENGER_ID,
            "version": challenger_version,
            "sharpe": evaluation.get("challenger_sharpe"),
        },
        "incumbent": {
            "id": INCUMBENT_ID,
            "sharpe": evaluation.get("incumbent_sharpe"),
        },
        "bases": {
            "challenger": bases.get("challenger", BASIS_ENGINE),
            "incumbent": bases.get("incumbent", BASIS_ENGINE),
            "challenger_detail": BASES_DISCLOSURE["challenger_detail"],
            "incumbent_detail": BASES_DISCLOSURE["incumbent_detail"],
            "legacy_basis_not_comparable":
                BASES_DISCLOSURE["legacy_basis_not_comparable"],
        },
        "promotion": PROMOTION_NOTE,
        "history": history[:history_cap],
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(state_path.name + ".tmp")
    tmp.write_text(
        json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False)
        + "\n", encoding="utf-8")
    os.replace(tmp, state_path)
    return state


# ---------------------------------------------------------------------------
# the orchestrator (snapshot + register -> verdict -> state file)
# ---------------------------------------------------------------------------


def run_challenger_evaluation(
    *,
    snapshot_dir: Path,
    versions_path: Path,
    state_path: Path | None = None,
    today: dt.date,
    repo_root: Path | None = None,
    window_days: int = COMPARISON_WINDOW_DAYS,
) -> dict[str, object]:
    """One Champion–Challenger evaluation over the research-window
    snapshot and the version register, persisted to the state JSON.
    A snapshot whose window extends beyond ``today`` is refused (the
    same fail-closed clock rule as the daily learning loop). Both
    streams are produced by ONE ``strategy_daily_returns`` run (the
    library strategies + the incumbent engine driver) — the unified
    engine caliber is structural, not a convention."""
    if today is None:
        raise ValueError("today must be the real current date (explicit)")
    state_path = Path(state_path) if state_path is not None \
        else DEFAULT_STATE_PATH
    versions_path = Path(versions_path)
    snapshot_dir = Path(snapshot_dir)

    state = load_versions_state(versions_path)
    versions = list(state.get("versions", []))

    bundle = load_historical_snapshot(snapshot_dir)
    window_end = dt.date.fromisoformat(
        bundle.manifest_summary["window"]["end"])
    if window_end > today:
        raise VersionsStateError(
            f"snapshot window ends {window_end.isoformat()}, after the "
            f"declared date {today.isoformat()} — refusing to evaluate "
            "on sessions that have not genuinely arrived (fail closed)")

    streams, _contract, _window_end = strategy_daily_returns(
        snapshot_dir, repo_root=repo_root, bundle=bundle,
        extra_drivers={INCUMBENT_ID: run_core_satellite_70_30})
    challenger_version = None
    if versions:
        challenger_version = str(latest_version(versions)["version"])

    if not versions:
        evaluation: dict[str, object] = {
            "status": STATUS_INSUFFICIENT_DATA,
            "reason": (
                "NO_CHALLENGER_VERSION: the version register carries no "
                "learning version — the challenger portfolio does not "
                "exist yet; the comparison is not fabricated"),
            "challenger_sharpe": None,
            "incumbent_sharpe": None,
            "evaluation_days": 0,
            "window_days": window_days,
            "comparison_window": None,
            "bases": {"challenger": BASIS_ENGINE,
                      "incumbent": BASIS_ENGINE},
        }
    else:
        challenger_stream = causal_blend_stream(streams, versions)
        evaluation = evaluate_challenger(
            challenger_stream, streams[INCUMBENT_ID],
            challenger_basis=BASIS_ENGINE, incumbent_basis=BASIS_ENGINE,
            today=today, window_days=window_days)

    return update_challenger_state(
        evaluation, state_path=state_path, today=today,
        challenger_version=challenger_version)
