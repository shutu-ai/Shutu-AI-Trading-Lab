#!/usr/bin/env python3
"""R11 D1 — fair-competition report over the EXISTING daily books.

Aggregates the competing shadow books (``daily_state.json`` under a state
root) into one honest comparison: per-book equity metrics derived ONLY from
recorded fields (``completed_cycles[].equity`` / ``session_date`` / ``target``
/ ``execution[].outcomes[]``), a declared group-mapping table with explicit
caveats, and honest nulls (+ reason) wherever a field cannot be derived.

Read-only over the books. Deterministic: the report body depends only on the
state files and ``--report-date`` (no wall clock inside the report body; the
UTC date labels the filename).

Group B (C3-bridged DailyWorkflow decisions) is NOT fabricated: the ops-chain
state (default ``C:\\shutu\\state\\daily_r4``) is observed and described, but
it is not an activated competing book, so it is never counted as Group B.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

REPORT_SCHEMA = "r11_d1_competition_report_v1"
STATE_FILENAME = "daily_state.json"
EXPECTED_BOOK_SCHEMA = "daily_workflow_state_v1"
TRADING_SESSIONS_PER_YEAR = 252
LOW_SESSION_COUNT_MIN_PERIODS = 20
CROSSCHECK_TOLERANCE = Decimal("0.01")

CENT = Decimal("0.01")
P6 = Decimal("0.000001")
P8 = Decimal("0.00000001")

DEFAULT_STATE_ROOT = r"C:\shutu\state\shadow"
DEFAULT_OPS_STATE = r"C:\shutu\state\daily_r4\daily_state.json"
DEFAULT_OUT_DIR = REPO_ROOT / "artifacts" / "evidence" / "r11"

#: declared fair-competition group map (D1); unknown books land in "unmapped"
GROUP_MAP: dict[str, str] = {
    "B1_buy_hold_50_50": "reference_buy_hold",
    "core_satellite_70_30": "A_fixed_quant",
    "vol_target_10": "A_fixed_quant",
    "learning_blend": "C_adaptive",
}
GROUP_ORDER = ["A_fixed_quant", "B_c3_bridged", "C_adaptive",
               "reference_buy_hold", "unmapped"]
GROUP_CAVEATS: dict[str, str] = {
    "A_fixed_quant": (
        "Fixed quantitative allocation books. Fair to compare against the "
        "other present groups on common sessions: same initial capital, same "
        "paper-execution and recorded-equity marking conventions."),
    "B_c3_bridged": (
        "MISSING today — NOT fabricated. The ops-chain DailyWorkflow state "
        "(see ops_chain_state_observation) shares the state schema but is "
        "not an ops-activated competing book; its recorded cycles show plain "
        "router decisions, not C3-bridged ones. No Group B metrics are "
        "produced until such a book exists."),
    "C_adaptive": (
        "Adaptive (learning-driven) book. Fair to compare against Group A on "
        "common sessions under the same conventions; adaptive weights make "
        "later-session divergence the treatment effect being observed."),
    "reference_buy_hold": (
        "Buy&hold benchmark. Reference line only — not a competition group; "
        "no fairness claims attach to it."),
    "unmapped": (
        "Book present in the state root but not declared in GROUP_MAP — "
        "shown for completeness, excluded from group-level claims."),
}

EXIT_OK = 0
EXIT_NO_BOOKS = 2


# ---------------------------------------------------------------- helpers

def _parse_dec(value: Any) -> Decimal | None:
    """Parse a record scalar into Decimal; None when absent/unparsable."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _opt_float(value: Decimal | None, exp: Decimal) -> float | None:
    """Quantize a Decimal to ``exp`` and convert to float (None-safe)."""
    return None if value is None else float(value.quantize(exp))


def _weights(allocation: Any) -> dict[str, float]:
    """Recorded allocation dict -> sorted {symbol: weight float}."""
    if not isinstance(allocation, dict):
        return {}
    out: dict[str, float] = {}
    for sym in sorted(allocation):
        weight = _parse_dec(allocation[sym])
        if weight is not None:
            out[str(sym)] = _opt_float(weight, P8) or 0.0
    return out


def _cycle_date(cycle: Any) -> str:
    if not isinstance(cycle, dict):
        return ""
    return str(cycle.get("session_date") or cycle.get("asof_date") or "")


def _last_cycle(cycles: list[Any]) -> dict[str, Any]:
    """The last completed cycle by session date (index tiebreak)."""
    dated = [(c.get("session_date") or c.get("asof_date") or "", i, c)
             for i, c in enumerate(cycles) if isinstance(c, dict)]
    if not dated:
        return {}
    dated.sort(key=lambda item: (item[0], item[1]))
    return dated[-1][2]


# ------------------------------------------------------------ series math

def _equity_points(
    cycles: list[Any],
) -> tuple[list[tuple[str, Decimal]], list[str], list[str]]:
    """(points, exclusion_reasons, duplicate_dates) sorted by session date.

    Only cycles that carry BOTH a date and a parsable equity enter the
    series; every exclusion is recorded as a reason string.
    """
    raw: list[tuple[str, Decimal]] = []
    reasons: list[str] = []
    for idx, cycle in enumerate(cycles):
        if not isinstance(cycle, dict):
            reasons.append(f"cycle[{idx}]: not an object — skipped")
            continue
        date = cycle.get("session_date") or cycle.get("asof_date")
        if not date:
            reasons.append(f"cycle[{idx}]: no session_date/asof_date — skipped")
            continue
        equity = _parse_dec(cycle.get("equity"))
        if equity is None:
            reasons.append(
                f"cycle[{idx}] ({date}): equity missing/unparsable — "
                "excluded from the equity series")
            continue
        raw.append((str(date), equity))
    raw.sort(key=lambda point: point[0])
    counts = Counter(date for date, _ in raw)
    duplicates = sorted(date for date, n in counts.items() if n > 1)
    return raw, reasons, duplicates


def _metrics(
    points: list[tuple[str, Decimal]],
) -> tuple[dict[str, Any] | None, str | None]:
    """Cumulative return, geometric annualization, max drawdown.

    Returns (payload|None, reason). Payload is JSON-ready (floats); all
    inputs are recorded equity points only.
    """
    if len(points) < 2:
        return None, (f"fewer than 2 usable equity points ({len(points)}) — "
                      "no return series observable")
    if any(eq <= 0 for _, eq in points):
        return None, "non-positive equity in the recorded series — return math undefined"

    first_date, first_eq = points[0]
    _, last_eq = points[-1]
    cumulative = last_eq / first_eq - Decimal(1)

    peak, peak_date = first_eq, first_date
    mdd = Decimal(0)
    trough_date: str | None = None
    mdd_peak_date: str | None = None
    for date, eq in points[1:]:
        if eq > peak:
            peak, peak_date = eq, date
        dd = eq / peak - Decimal(1)
        if dd < mdd:
            mdd, trough_date, mdd_peak_date = dd, date, peak_date

    periods = len(points) - 1
    max_drawdown: dict[str, Any] = {
        "value": _opt_float(mdd, P6),
        "peak_date": mdd_peak_date,
        "trough_date": trough_date,
        "definition": "min over t of equity_t / running_peak_t - 1",
    }
    if trough_date is None:
        max_drawdown["note"] = "no drawdown in the recorded series"

    payload: dict[str, Any] = {
        "first_equity": _opt_float(first_eq, CENT),
        "last_equity": _opt_float(last_eq, CENT),
        "first_session": first_date,
        "last_session": points[-1][0],
        "cumulative_return": _opt_float(cumulative, P6),
        "annualization_observed_periods": periods,
        "annualization_quality": ("LOW_SESSION_COUNT"
                                  if periods < LOW_SESSION_COUNT_MIN_PERIODS
                                  else "OK"),
        "max_drawdown": max_drawdown,
    }
    if cumulative <= Decimal(-1):
        payload["annualized_return"] = None
        payload["annualized_return_null_reason"] = (
            "cumulative return <= -100% — geometric annualization undefined")
    else:
        payload["annualized_return"] = round(
            (1.0 + float(cumulative)) ** (TRADING_SESSIONS_PER_YEAR / periods)
            - 1.0, 6)
    return payload, None


# --------------------------------------------------------- record readers

def _trade_counts(cycles: list[Any]) -> dict[str, Any]:
    """Count fills strictly from recorded outcome rows."""
    filled = acked = refusals = skipped = 0
    paper: bool | None = None
    for cycle in cycles:
        if not isinstance(cycle, dict):
            continue
        for ex in cycle.get("execution") or []:
            if not isinstance(ex, dict):
                continue
            try:
                refusals += int(ex.get("refusals") or 0)
            except (TypeError, ValueError):
                refusals += 0
            legs = ex.get("skipped_legs")
            if isinstance(legs, dict):
                skipped += len(legs)
            for outcome in ex.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                state = outcome.get("state")
                if state == "FILLED" and outcome.get("fill_qty") is not None:
                    filled += 1
                elif state == "ACKED":
                    acked += 1
                if paper is None and outcome.get("client_order_id"):
                    paper = str(outcome["client_order_id"]).startswith("PAPER:")
    return {
        "filled_legs": filled,
        "acked_unfilled_legs": acked,
        "refusals": refusals,
        "skipped_legs": skipped,
        "paper_execution_observed": paper,
        "definitions": (
            "filled_legs = outcome rows with state FILLED and a fill_qty; "
            "acked_unfilled_legs = state ACKED rows (intent accepted, fill "
            "not recorded in the cycle)"),
    }


def _current_weights(
    cycles: list[Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Last recorded target weights (allocation + cash weight)."""
    last = _last_cycle(cycles)
    if not last:
        return None, "no completed cycles — no recorded target weights"
    target = last.get("target")
    if not isinstance(target, dict):
        return None, (f"last completed cycle ({_cycle_date(last)}) has no "
                      "target record")
    return {
        "asof_session": _cycle_date(last) or None,
        "allocation": _weights(target.get("allocation")),
        "cash_weight": _opt_float(_parse_dec(target.get("cash_weight")), P8),
        "chosen_strategy": last.get("chosen_strategy"),
        "source": "completed_cycles[-1].target (last by session date)",
    }, None


def _pending_weights(state: dict) -> tuple[dict[str, Any] | None, str | None]:
    """Decision staged for the next session open, if recorded."""
    pending = state.get("pending")
    if not isinstance(pending, list) or not pending \
            or not isinstance(pending[0], dict):
        return None, "no pending (next-open) decision recorded"
    entry = pending[0]
    return {
        "session_date": entry.get("session_date"),
        "allocation": _weights(entry.get("allocation")),
        "chosen_strategy_id": entry.get("chosen_strategy_id"),
        "source": "pending[0] (decision staged for the next session open)",
    }, None


def _crosscheck(
    state: dict,
    last_cycle: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Recompute last equity as exec cash + positions x tracker closes."""
    if not last_cycle:
        return None, "no completed cycles — nothing to cross-check"
    recorded = _parse_dec(last_cycle.get("equity"))
    if recorded is None:
        return None, "last cycle equity not recorded — cross-check impossible"
    ex = state.get("exec") or {}
    cash = _parse_dec(ex.get("cash"))
    if cash is None:
        return None, "exec.cash missing — cross-check impossible"
    positions = ex.get("positions") or {}
    closes = state.get("tracker_prev_closes") or {}
    recomputed = cash
    marks_used: dict[str, float] = {}
    for sym in sorted(positions):
        qty = _parse_dec(positions[sym])
        close = _parse_dec(closes.get(sym))
        if qty is None or close is None:
            return None, (f"position mark unavailable for {sym} "
                          "(tracker_prev_closes) — cross-check impossible")
        recomputed += qty * close
        marks_used[sym] = _opt_float(close, CENT) or 0.0
    delta = recorded - recomputed
    payload = {
        "recorded_last_equity": _opt_float(recorded, CENT),
        "recomputed_cash_plus_marks": _opt_float(recomputed, CENT),
        "delta": _opt_float(delta, CENT),
        "within_tolerance": abs(delta) <= CROSSCHECK_TOLERANCE,
        "mark_source": "tracker_prev_closes (top-level last recorded closes)",
        "marks_used": marks_used,
    }
    if not positions:
        payload["note"] = "no open positions at last cycle — equity is cash only"
    return payload, None


def _quality_flags(cycles: list[Any]) -> dict[str, list[str]]:
    """Distinct recorded data-quality markers across cycles."""
    qualities: set[str] = set()
    admitted: set[str] = set()
    modes: set[str] = set()
    for cycle in cycles:
        if not isinstance(cycle, dict):
            continue
        data = cycle.get("data")
        if not isinstance(data, dict):
            continue
        if data.get("data_quality") is not None:
            qualities.add(str(data["data_quality"]))
        if "research_admitted" in data:
            admitted.add(str(data["research_admitted"]))
        if data.get("source_mode") is not None:
            modes.add(str(data["source_mode"]))
    return {
        "data_quality": sorted(qualities),
        "research_admitted": sorted(admitted),
        "source_mode": sorted(modes),
    }


def _header_fields(state: dict, cycle_count: int) -> dict[str, Any]:
    """Top-of-book provenance fields, straight from the record."""
    halted = state.get("halted")
    if halted is None:
        interpretation = "no halt record (null) — treated as running"
    elif halted:
        interpretation = f"halted record present: {halted!r}"
    else:
        interpretation = f"halted record falsy ({halted!r}) — treated as running"
    ex = state.get("exec") or {}
    fill_log = ex.get("fill_log") or []
    commissions = sorted({str(fill.get("commission"))
                          for fill in fill_log
                          if isinstance(fill, dict)
                          and fill.get("commission") is not None})
    return {
        "account_id": state.get("account_id"),
        "schema": state.get("schema"),
        "schema_matches_expected": state.get("schema") == EXPECTED_BOOK_SCHEMA,
        "workflow_version": state.get("workflow_version"),
        "strategy_version": state.get("strategy_version"),
        "halted": halted,
        "halted_interpretation": interpretation,
        "completed_cycle_count": cycle_count,
        "initial_cash": _opt_float(_parse_dec(ex.get("initial_cash")), CENT),
        "fill_commissions_observed": commissions,
    }


# ------------------------------------------------------------- book summary

def _fill_summary(summary: dict[str, Any], state: dict) -> None:
    """Populate all derived per-book fields from the parsed state."""
    cycles = state.get("completed_cycles")
    if not isinstance(cycles, list):
        cycles = []
        summary["cycles_shape_error"] = (
            "completed_cycles missing or not a list — treated as empty")

    summary.update(_header_fields(state, len(cycles)))

    points, exclusions, duplicates = _equity_points(cycles)
    summary["equity_series"] = [
        [date, _opt_float(eq, CENT)] for date, eq in points]
    summary["equity_points_used"] = len(points)
    summary["equity_points_excluded"] = len(exclusions)
    summary["exclusion_reasons"] = exclusions
    summary["duplicate_session_dates"] = duplicates

    metrics, metrics_reason = _metrics(points)
    if metrics is None:
        summary["cumulative_return"] = None
        summary["annualized_return"] = None
        summary["annualization_observed_periods"] = None
        summary["annualization_quality"] = None
        summary["max_drawdown"] = None
        summary["metrics_null_reason"] = metrics_reason
    else:
        summary.update(metrics)

    session_dates = sorted({d for d in (_cycle_date(c) for c in cycles) if d})
    summary["session_dates"] = session_dates
    summary["session_count"] = len(session_dates)
    if session_dates:
        summary["first_session"] = session_dates[0]
        summary["last_session"] = session_dates[-1]
    else:
        summary["first_session"] = None
        summary["last_session"] = None
        summary["sessions_null_reason"] = "no dated completed cycles"
    processed = state.get("processed_sessions")
    if isinstance(processed, list):
        summary["processed_sessions_count"] = len(processed)
        summary["processed_matches_cycle_dates"] = (
            {str(p) for p in processed} == set(session_dates))
    else:
        summary["processed_sessions_count"] = None
        summary["processed_matches_cycle_dates"] = None
        summary["processed_sessions_null_reason"] = (
            "processed_sessions missing or not a list")
    summary["blocked_cycle_count"] = len(
        state.get("blocked_cycles") or []) if isinstance(
            state.get("blocked_cycles"), list) else None

    summary["trade_count"] = _trade_counts(cycles)

    weights, weights_reason = _current_weights(cycles)
    summary["current_weights"] = weights
    if weights_reason:
        summary["current_weights_null_reason"] = weights_reason
    pending, pending_reason = _pending_weights(state)
    summary["pending_next_open_weights"] = pending
    if pending_reason:
        summary["pending_next_open_weights_null_reason"] = pending_reason

    crosscheck, crosscheck_reason = _crosscheck(state, _last_cycle(cycles))
    summary["last_equity_crosscheck"] = crosscheck
    if crosscheck_reason:
        summary["last_equity_crosscheck_null_reason"] = crosscheck_reason

    summary["data_quality_observed"] = _quality_flags(cycles)


def _book_summary(name: str, path: Path) -> dict[str, Any]:
    """Aggregate one book; every failure becomes a recorded reason."""
    summary: dict[str, Any] = {
        "book": name,
        "group": GROUP_MAP.get(name, "unmapped"),
        "state_path": str(path),
        "read_ok": False,
        "read_error": None,
    }
    try:
        text = path.read_text(encoding="utf-8")
        state = json.loads(text)
    except (OSError, ValueError) as exc:
        summary["read_error"] = (
            f"could not read/parse {STATE_FILENAME}: {exc!r}")
        return summary
    if not isinstance(state, dict):
        summary["read_error"] = f"{STATE_FILENAME} is not a JSON object"
        return summary
    try:
        _fill_summary(summary, state)
    except Exception as exc:  # noqa: BLE001 — unexpected shape => honest error
        summary["data_error"] = (
            f"aggregation failed on this state record: {exc!r}")
    summary["read_ok"] = True
    return summary


# -------------------------------------------------------- report assembly

def _discover_books(root: Path) -> tuple[list[tuple[str, Path]], str | None]:
    """(sorted (name, daily_state.json path) pairs, discovery problem)."""
    if not root.is_dir():
        return [], f"state root does not exist or is not a directory: {root}"
    books = sorted(
        (entry.name, entry / STATE_FILENAME)
        for entry in root.iterdir()
        if entry.is_dir() and (entry / STATE_FILENAME).is_file())
    if not books:
        return [], (f"no book directories containing {STATE_FILENAME} "
                    f"under {root}")
    return books, None


def _ops_observation(path: Path) -> dict[str, Any]:
    """Describe the ops-chain state WITHOUT counting it as a group."""
    observation: dict[str, Any] = {
        "path": str(path),
        "read_ok": False,
        "read_error": None,
        "note": ("ops-chain state unreadable — recorded as null; it is "
                 "NOT treated as Group B either way"),
    }
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        observation["read_error"] = (
            f"could not read/parse ops-chain state: {exc!r}")
        return observation
    if not isinstance(raw, dict):
        observation["read_error"] = "ops-chain state is not a JSON object"
        return observation
    cycles = raw.get("completed_cycles")
    cycles = cycles if isinstance(cycles, list) else []
    last = cycles[-1] if cycles and isinstance(cycles[-1], dict) else {}
    target = last.get("target") or {}
    ex = raw.get("exec") or {}
    observation.pop("note")
    observation.update({
        "read_ok": True,
        "schema": raw.get("schema"),
        "account_id": raw.get("account_id"),
        "workflow_version": raw.get("workflow_version"),
        "session_count": sum(1 for c in cycles
                             if isinstance(c, dict) and c.get("session_date")),
        "last_cycle_asof_date": last.get("asof_date"),
        "last_cycle_chosen_strategy": last.get("chosen_strategy"),
        "last_cycle_allocation": _weights(
            target.get("allocation") if isinstance(target, dict) else None),
        "last_cycle_cash_weight": _opt_float(
            _parse_dec(target.get("cash_weight"))
            if isinstance(target, dict) else None, P8),
        "open_positions": sorted(ex.get("positions") or {}),
        "note": ("R5 DailyWorkflow ops-chain state — same state schema as "
                 "the books, but it is the chain's own book, not an "
                 "ops-activated competing book; therefore NOT counted as "
                 "Group B (the missing group is reported, not fabricated)."),
    })
    return observation


def _group_mapping(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Declared groups with presence + caveat (honesty column)."""
    mapping: list[dict[str, Any]] = []
    for group in GROUP_ORDER:
        members = sorted(b["book"] for b in summaries
                         if b.get("group") == group)
        caveat = GROUP_CAVEATS[group]
        if group == "unmapped" and not members:
            caveat += " (none present this run)"
        mapping.append({
            "group": group,
            "books": members,
            "present": bool(members),
            "caveat": caveat,
        })
    return mapping


def _fairness(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """What may fairly be compared today — derived, never asserted."""
    ok = [b for b in summaries if b.get("read_ok")]
    fairness: dict[str, Any] = {}

    session_sets = [set(b.get("session_dates") or []) for b in ok]
    if len(ok) >= 2 and all(session_sets):
        common = set.intersection(*session_sets)
        outside = {
            b["book"]: sorted(set(b.get("session_dates") or []) - common)
            for b in ok if set(b.get("session_dates") or []) - common
        }
        fairness["common_sessions"] = {
            "count": len(common),
            "first": min(common) if common else None,
            "last": max(common) if common else None,
            "books_outside_common": outside,
        }
    else:
        fairness["common_sessions"] = None
        fairness["common_sessions_null_reason"] = (
            "fewer than two readable books with dated sessions — no "
            "common-session claim")

    cashes = {b["book"]: b.get("initial_cash") for b in ok}
    fairness["initial_cash_by_book"] = cashes
    fairness["initial_cash_equal"] = (
        len({str(v) for v in cashes.values()}) == 1 if cashes else None)
    fairness["account_ids"] = sorted(
        {str(b.get("account_id")) for b in ok if b.get("account_id")})
    fairness["paper_execution_observed"] = sorted(
        {str(b["trade_count"]["paper_execution_observed"]) for b in ok
         if isinstance(b.get("trade_count"), dict)
         and b["trade_count"].get("paper_execution_observed") is not None})
    fairness["fill_commissions_observed"] = sorted(
        {c for b in ok for c in (b.get("fill_commissions_observed") or [])})
    fairness["data_quality_values"] = sorted(
        {q for b in ok for q in (b.get("data_quality_observed")
                                 or {}).get("data_quality", [])})
    lasts = [b.get("last_session") for b in ok if b.get("last_session")]
    fairness["latest_recorded_session"] = max(lasts) if lasts else None
    fairness["note_wall_clock"] = (
        "wall-clock time is deliberately unused inside the report body — "
        "series end at the latest recorded session; nothing is extended "
        "toward 'today'")

    common = fairness["common_sessions"]
    groups_present = {b.get("group") for b in ok}
    if (common and common["count"] >= 2 and fairness["initial_cash_equal"]
            and "A_fixed_quant" in groups_present
            and "C_adaptive" in groups_present):
        fairness["a_vs_c_comparison"] = (
            "VALID on common sessions (same initial capital, same "
            "paper-execution and recorded-equity marking conventions)")
    else:
        fairness["a_vs_c_comparison"] = None
        fairness["a_vs_c_comparison_null_reason"] = (
            "requires >=2 common sessions, equal initial capital, and both "
            "an A_fixed_quant and a C_adaptive book present")

    fairness["static_caveats"] = [
        "Books are isolated state directories sharing one mock account id; "
        "executions are paper fills (PAPER: order-id prefix) — no real "
        "broker or funds involved.",
        "Equity is the recorded per-cycle mark; where positions are open it "
        "is cross-checked against exec cash + tracker_prev_closes marks "
        "(per book: last_equity_crosscheck).",
        "Recorded data_quality/source_mode flags (per book: "
        "data_quality_observed) mark these as exploratory records — not "
        "forward-performance claims.",
    ]
    return fairness


def _build_report(
    *,
    report_date: str,
    root: str,
    discovery_problem: str | None,
    summaries: list[dict[str, Any]],
    ops_observation: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the full deterministic report payload."""
    return {
        "schema": REPORT_SCHEMA,
        "report_utc_date": report_date,
        "state_root_dir": root,
        "discovery_problem": discovery_problem,
        "conventions": {
            "equity_basis": (
                "recorded per-cycle equity (completed_cycles[].equity); no "
                "reconstruction is performed — books without recorded "
                "equity yield null metrics with a reason"),
            "session": ("completed_cycles[].session_date (fallback "
                        "asof_date), sorted ascending"),
            "cumulative_return": "last_equity / first_equity - 1",
            "annualization": (
                f"geometric: (1 + cumulative_return) ** "
                f"({TRADING_SESSIONS_PER_YEAR} / observed_return_periods) "
                "- 1, observed_return_periods = equity points - 1; flagged "
                f"LOW_SESSION_COUNT below {LOW_SESSION_COUNT_MIN_PERIODS} "
                "periods — an extrapolation, not a forecast"),
            "max_drawdown": (
                "min over t of equity_t / running_peak_t - 1 (running peak "
                "starts at the first recorded point)"),
            "trade_count": (
                "FILLED outcome rows with a fill_qty across "
                "completed_cycles[].execution[].outcomes"),
        },
        "books": summaries,
        "group_mapping": _group_mapping(summaries),
        "comparison_fairness": _fairness(summaries),
        "ops_chain_state_observation": ops_observation,
        "honesty_notes": [
            "Every number above traces to a recorded field in a "
            "daily_state.json; nothing is extrapolated beyond the recorded "
            "series.",
            "Fields that cannot be derived are null with a *_null_reason / "
            "read_error — absence is reported, never filled.",
            "Group B (C3-bridged decisions) is deliberately absent; see "
            "ops_chain_state_observation and the B_c3_bridged caveat.",
        ],
    }


# ------------------------------------------------------------- markdown

def _fmt_pct(value: Any, suffix: str = "") -> str:
    if value is None:
        return "-"
    return f"{value * 100:.2f}%{suffix}"


def _md_weights_cell(book: dict[str, Any]) -> str:
    weights = book.get("current_weights") or {}
    allocation = weights.get("allocation") or {}
    parts = [f"{sym} {value:.4f}" for sym, value in allocation.items()]
    if not parts:
        return "-"
    cell = ", ".join(parts)
    cash_weight = weights.get("cash_weight")
    if cash_weight is not None:
        cell += f" +cash {cash_weight:.4f}"
    return cell


def _md_book_row(book: dict[str, Any]) -> str:
    if not book.get("read_ok"):
        error = book.get("read_error") or book.get("data_error") or "?"
        return (f"| {book['book']} | {book['group']} | - | - | - | - | - | "
                f"- | - | - | READ ERROR: {error} |")
    halted = "no" if book.get("halted") is None \
        else f"YES ({book.get('halted')!r})"
    trade_count = book.get("trade_count") or {}
    ann = _fmt_pct(book.get("annualized_return"),
                   " †" if book.get("annualization_quality")
                   == "LOW_SESSION_COUNT" else "")
    return "| {book} | {group} | {sessions} | {first} | {last} | {cum} | " \
           "{ann} | {mdd} | {fills} | {halted} | {weights} |".format(
               book=book["book"],
               group=book["group"],
               sessions=book.get("session_count", "-"),
               first=book.get("first_session") or "-",
               last=book.get("last_session") or "-",
               cum=_fmt_pct(book.get("cumulative_return")),
               ann=ann,
               mdd=_fmt_pct((book.get("max_drawdown") or {}).get("value")),
               fills=trade_count.get("filled_legs", "-"),
               halted=halted,
               weights=_md_weights_cell(book))


def _md_null_lines(summaries: list[dict[str, Any]]) -> list[str]:
    """Every honest null / error, listed once."""
    lines: list[str] = []
    for book in summaries:
        for key in sorted(book):
            if key.endswith(("_null_reason", "_error", "_problem")) \
                    and book[key]:
                lines.append(
                    f"- `{book['book']}` {key}: {book[key]}")
        reasons = book.get("exclusion_reasons") or []
        for reason in reasons:
            lines.append(f"- `{book['book']}` equity exclusion: {reason}")
        if book.get("duplicate_session_dates"):
            lines.append(
                f"- `{book['book']}` duplicate session dates: "
                f"{book['duplicate_session_dates']}")
    return lines


def _render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# R11 D1 — group competition report ({report['report_utc_date']})",
        "",
        f"Books = `{report['state_root_dir']}` subdirectories containing "
        f"`{STATE_FILENAME}` (read-only aggregation; deterministic given "
        "the state files).",
        "",
        "## Per-book comparison",
        "",
        "| book | group | sessions | first | last | cum return | "
        "ann. return | max DD | filled legs | halted | last target |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for book in report["books"]:
        lines.append(_md_book_row(book))
    lines += [
        "",
        "† geometric annualization over very few periods — an extrapolation "
        "(LOW_SESSION_COUNT), not a forecast.",
        "",
        "## Group mapping & fairness",
        "",
        "| group | books present | caveat |",
        "|---|---|---|",
    ]
    for entry in report["group_mapping"]:
        lines.append("| {g} | {b} | {c} |".format(
            g=entry["group"],
            b=", ".join(entry["books"]) if entry["books"] else "-",
            c=entry["caveat"]))
    fairness = report["comparison_fairness"]
    lines += ["", "### Comparison fairness (derived)", ""]
    common = fairness.get("common_sessions")
    if common:
        lines.append(
            f"- common sessions across readable books: {common['count']} "
            f"({common['first']} .. {common['last']})")
        for book, outside in (common.get("books_outside_common") or {}).items():
            lines.append(f"- `{book}` sessions outside the common set: "
                         f"{outside}")
    else:
        lines.append(f"- common sessions: null — "
                     f"{fairness.get('common_sessions_null_reason')}")
    lines.append(f"- initial cash equal across books: "
                 f"{fairness.get('initial_cash_equal')}")
    lines.append(f"- A-vs-C comparison verdict: "
                 f"{fairness.get('a_vs_c_comparison')}")
    if fairness.get("a_vs_c_comparison") is None:
        lines.append(f"  - null because: "
                     f"{fairness.get('a_vs_c_comparison_null_reason')}")
    lines.append(f"- latest recorded session across books: "
                 f"{fairness.get('latest_recorded_session')}")
    for caveat in fairness.get("static_caveats") or []:
        lines.append(f"- caveat: {caveat}")
    crosscheck_mismatches = [
        b for b in report["books"]
        if isinstance(b.get("last_equity_crosscheck"), dict)
        and b["last_equity_crosscheck"].get("within_tolerance") is False]
    for book in crosscheck_mismatches:
        cc = book["last_equity_crosscheck"]
        lines.append(
            f"- equity cross-check MISMATCH `{book['book']}`: recorded "
            f"{cc['recorded_last_equity']} vs recomputed "
            f"{cc['recomputed_cash_plus_marks']} (delta {cc['delta']})")

    ops = report["ops_chain_state_observation"]
    lines += [
        "",
        "### Ops-chain state (observed, NOT a group)",
        "",
        f"- path: `{ops.get('path')}` — read_ok: {ops.get('read_ok')}"
        + (f" — {ops.get('read_error')}" if ops.get("read_error") else ""),
    ]
    if ops.get("read_ok"):
        lines += [
            f"- last recorded cycle: {ops.get('last_cycle_asof_date')} "
            f"strategy={ops.get('last_cycle_chosen_strategy')} "
            f"allocation={ops.get('last_cycle_allocation') or '{}'} "
            f"cash_weight={ops.get('last_cycle_cash_weight')} "
            f"open_positions={ops.get('open_positions') or '[]'}",
            f"- {ops.get('note')}",
        ]

    null_lines = _md_null_lines(report["books"])
    lines += ["", "### Honest nulls & exclusions", ""]
    if null_lines:
        lines += null_lines
    else:
        lines.append("- none — every requested field derived from records")

    lines += ["", "### Honesty notes", ""]
    for note in report["honesty_notes"]:
        lines.append(f"- {note}")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------- CLI

def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="R11 D1 fair-competition report over existing books")
    parser.add_argument(
        "--state-root-dir", default=DEFAULT_STATE_ROOT,
        help="directory of book subdirectories holding daily_state.json "
             "(read-only)")
    parser.add_argument(
        "--ops-state-path", default=DEFAULT_OPS_STATE,
        help="ops-chain DailyWorkflow state to observe (never a group)")
    parser.add_argument(
        "--out-dir", default=str(DEFAULT_OUT_DIR),
        help="output directory for the JSON + Markdown report")
    parser.add_argument(
        "--report-date", default=None,
        help="UTC report date YYYY-MM-DD (default: today UTC; labels the "
             "filename and report date only)")
    args = parser.parse_args(argv)
    if args.report_date is not None:
        try:
            dt.date.fromisoformat(args.report_date)
        except ValueError:
            parser.error("--report-date must be YYYY-MM-DD")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.state_root_dir)
    ops_path = Path(args.ops_state_path)
    out_dir = Path(args.out_dir)
    report_date = args.report_date \
        or dt.datetime.now(dt.timezone.utc).date().isoformat()

    discovered, discovery_problem = _discover_books(root)
    summaries = [_book_summary(name, path) for name, path in discovered]
    report = _build_report(
        report_date=report_date,
        root=str(root),
        discovery_problem=discovery_problem,
        summaries=summaries,
        ops_observation=_ops_observation(ops_path))

    out_dir.mkdir(parents=True, exist_ok=True)
    markdown = _render_markdown(report)
    json_path = out_dir / f"d1_competition_report_{report_date}.json"
    md_path = out_dir / f"d1_competition_report_{report_date}.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n",
                         encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    print(markdown, end="")

    if not any(book.get("read_ok") for book in summaries):
        print(f"NO readable book states under {root} — report written with "
              f"honest nulls; see {json_path}")
        return EXIT_NO_BOOKS
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
