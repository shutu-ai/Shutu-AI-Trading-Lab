"""Champion–Challenger competition (R6 B线): the registered learning
blend (``learning_blend`` — the CHALLENGER) versus the fixed 70/30
core-satellite account (``core_satellite_70_30`` — the INCUMBENT),
compared on the SAME window's daily return streams.

Preregistered comparison (declared here, before any live application):
the trailing :data:`COMPARISON_WINDOW_DAYS` (20) trading-day Sharpe of
the challenger stream is compared with the incumbent's on the common
trading days — CHALLENGER_LEADING when strictly greater, otherwise
INCUMBENT_LEADING (a tie goes to the incumbent). Fewer common trading
days than the window -> INSUFFICIENT_DATA with the real count: a
verdict is never fabricated from a window that does not exist.

Streams (both over the snapshot's research window):
- challenger: the causal application stream of the REGISTERED versions
  (``blend.causal_blend_stream`` — each date blended with the weights
  of the version active on it, replay semantics, costs included via
  the library strategies' engine streams);
- incumbent: the fixed 70/30 core-satellite rule stream over SPY/QQQ
  closes (core 35/35 SPY/QQQ + 30% SPY satellite held while trailing
  20d vol <= 25%, else cash — the same rule as the R5 shadow account).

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
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Sequence

from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.strategy_learning.blend import (
    SAT_VOL_THRESHOLD,
    VOL_WINDOW,
    causal_blend_stream,
    latest_version,
    trailing_vol,
)
from trading_lab.strategy_learning.daily_loop import (
    VersionsStateError,
    load_versions_state,
    strategy_daily_returns,
)
from trading_lab.strategy_learning.degradation import rolling_sharpe

__all__ = [
    "CHALLENGER_ID", "INCUMBENT_ID", "COMPARISON_WINDOW_DAYS",
    "STATE_SCHEMA", "STATUS_CHALLENGER_LEADING", "STATUS_INCUMBENT_LEADING",
    "STATUS_INSUFFICIENT_DATA", "DEFAULT_STATE_PATH", "HISTORY_CAP",
    "ChallengerStateError", "incumbent_daily_returns",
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
DEFAULT_STATE_PATH = Path(r"C:\shutu\state\learning\challenger.json")
#: rolling history entries kept in the state file
HISTORY_CAP = 60

#: the fixed incumbent legs (shadow.py core_satellite_70_30)
_CORE_SPY = Decimal("0.35")
_CORE_QQQ = Decimal("0.35")
_SAT_SPY = Decimal("0.30")

BASES_DISCLOSURE = {
    "challenger": (
        "causal application stream of the registered learning versions "
        "over the library strategies' engine streams (costs included)"),
    "incumbent": (
        "fixed 70/30 core-satellite rule stream over SPY/QQQ closes "
        "(core 35/35 + 30% satellite while 20d vol <= 25%, else cash; "
        "trade-cost-free rule stream)"),
}
PROMOTION_NOTE = (
    "PROHIBITED: this competition only RECORDS status — auto-promotion "
    "is disabled; promotion requires a separate operator sign-off via "
    "the lifecycle machine (lifecycle.py)")


class ChallengerStateError(RuntimeError):
    """The challenger state file is corrupt or schema-drifted — fail
    closed, never overwrite an unreadable history."""


# ---------------------------------------------------------------------------
# the incumbent rule stream (fixed 70/30 core-satellite)
# ---------------------------------------------------------------------------


def incumbent_daily_returns(
    spy_closes: Sequence[tuple[dt.date, Decimal]],
    qqq_closes: Sequence[tuple[dt.date, Decimal]],
) -> list[tuple[dt.date, float]]:
    """The fixed 70/30 core-satellite's daily log-return stream over the
    COMMON dates of the two close series (the same window as the
    challenger). Per day: satellite invested iff the trailing
    20d (21-close) annualized vol is available and <= 25% — before that
    history exists the satellite sits in cash (the shadow account's own
    ``vol is None`` behaviour), never guessed."""
    spy_by = {d: c for d, c in spy_closes}
    qqq_by = {d: c for d, c in qqq_closes}
    common = sorted(set(spy_by) & set(qqq_by))
    out: list[tuple[dt.date, float]] = []
    for i in range(1, len(common)):
        date, prev = common[i], common[i - 1]
        ret_spy = math.log(float(spy_by[date]) / float(spy_by[prev]))
        ret_qqq = math.log(float(qqq_by[date]) / float(qqq_by[prev]))
        window = [spy_by[d] for d in common[max(0, i - VOL_WINDOW):
                                            i + 1]]
        vol = trailing_vol(window, VOL_WINDOW)
        invested = vol is not None and vol <= SAT_VOL_THRESHOLD
        spy_weight = _CORE_SPY + (_SAT_SPY if invested else Decimal("0"))
        out.append((date, float(spy_weight) * ret_spy
                    + float(_CORE_QQQ) * ret_qqq))
    return out


# ---------------------------------------------------------------------------
# the comparison verdict
# ---------------------------------------------------------------------------


def evaluate_challenger(
    challenger_stream: Sequence[tuple[dt.date, float]],
    incumbent_stream: Sequence[tuple[dt.date, float]],
    *,
    today: dt.date,
    window_days: int = COMPARISON_WINDOW_DAYS,
) -> dict[str, object]:
    """The preregistered trailing-window Sharpe comparison on the
    COMMON trading days of both streams (pure — no IO). ``today`` is
    the declared clock: a comparison window reaching beyond it is
    refused (sessions that have not genuinely arrived are never
    evaluated)."""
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
        "bases": dict(BASES_DISCLOSURE),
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
    same fail-closed clock rule as the daily learning loop)."""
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
        snapshot_dir, repo_root=repo_root, bundle=bundle)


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
        }
    else:
        challenger_stream = causal_blend_stream(streams, versions)
        spy = sorted((b.ts_event_utc.date(), b.close)
                     for b in bundle.bars.get("SPY", ()))
        qqq = sorted((b.ts_event_utc.date(), b.close)
                     for b in bundle.bars.get("QQQ", ()))
        evaluation = evaluate_challenger(
            challenger_stream, incumbent_daily_returns(spy, qqq),
            today=today, window_days=window_days)

    return update_challenger_state(
        evaluation, state_path=state_path, today=today,
        challenger_version=challenger_version)
