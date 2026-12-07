"""Cockpit metrics — pure derivations over real artifact data.

No I/O, no imports beyond the stdlib. Every function takes already-read
artifact data (dicts / lists / strings) and returns derived numbers with
the rule that produced them attached where it aids display. The
no-fabrication test recomputes these same derivations from the raw
artifacts, so every displayed number stays traceable to its source.

Functions here NEVER invent data: missing inputs produce None / empty
results that the renderer turns into NOT_STARTED / UNKNOWN labels.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

__all__ = [
    "equity_series",
    "max_drawdown_pct",
    "return_pct",
    "round2",
    "round6",
    "weight_deltas",
    "budget_totals",
    "ops_quality_stats",
    "parse_provider_activation",
    "normalize_schtasks_date",
    "verdict_distribution_rows",
]


def _dec(value) -> Decimal | None:
    """Parse a decimal value from artifact strings/numbers, else None."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def round2(value) -> str | None:
    """Two-decimal string for display (banker-safe via Decimal), or None."""
    d = _dec(value)
    if d is None:
        return None
    return str(d.quantize(Decimal("0.01")))


def round6(value) -> str | None:
    """Six-decimal string for weight deltas, or None."""
    d = _dec(value)
    if d is None:
        return None
    return str(d.quantize(Decimal("0.000001")))


def equity_series(daily_state: dict) -> list[dict]:
    """Real (session, action, equity) points from a shadow account's
    completed cycles, oldest first. Points without a parseable equity are
    kept with equity=None (never invented)."""
    points: list[dict] = []
    for c in (daily_state or {}).get("completed_cycles") or []:
        if not isinstance(c, dict):
            continue
        points.append({
            "session": str(c.get("session_date")),
            "action": str(c.get("action")),
            "equity": str(c.get("equity")) if c.get("equity") is not None else None,
        })
    return points


def max_drawdown_pct(points: list[dict]) -> str | None:
    """Peak-to-trough max drawdown over the real equity points, percent
    string with 2 decimals. None when fewer than 2 numeric points (the
    rule — declared on the page — needs a peak AND a later trough)."""
    values = [_dec(p["equity"]) for p in points]
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    peak = values[0]
    mdd = Decimal(0)
    for v in values[1:]:
        if v > peak:
            peak = v
        elif peak > 0:
            dd = (peak - v) / peak * 100
            if dd > mdd:
                mdd = dd
    return str(mdd.quantize(Decimal("0.01")))


def return_pct(points: list[dict], initial_cash) -> str | None:
    """Total return percent of the newest equity over the account's real
    initial cash, 2-decimal string; None when either side is missing."""
    initial = _dec(initial_cash)
    if initial is None or initial == 0:
        return None
    newest = None
    for p in reversed(points):
        d = _dec(p["equity"])
        if d is not None:
            newest = d
            break
    if newest is None:
        return None
    return str(((newest - initial) / initial * 100)
               .quantize(Decimal("0.01")))


def weight_deltas(prev: dict | None, cur: dict | None) -> list[dict]:
    """Per-strategy weight change between two version records. Only real
    numeric pairs produce rows; a strategy present on one side only is
    listed with delta=None (cannot invent the missing side)."""
    prev = prev or {}
    cur = cur or {}
    rows: list[dict] = []
    for key in sorted(set(prev) | set(cur)):
        a = _dec(prev.get(key))
        b = _dec(cur.get(key))
        delta = None
        if a is not None and b is not None:
            delta = str((b - a).quantize(Decimal("0.000001")))
        rows.append({"strategy": key, "prev": prev.get(key),
                     "cur": cur.get(key), "delta": delta})
    return rows


def budget_totals(rows: list[tuple], *, cap_usd=None, max_calls=None) -> dict:
    """Summarize the budget ledger (budget_rows table) with the call/cost
    envelope. Counts and sums are derived live from the rows; the cap comes
    from the operator authorization file, never from this code."""
    committed = [r for r in rows if len(r) > 6 and str(r[4]) == "COMMITTED"]
    actual = Decimal(0)
    est = Decimal(0)
    tok_in = 0
    tok_out = 0
    for r in committed:
        v = _dec(r[6])
        if v is not None:
            actual += v
        v = _dec(r[5])
        if v is not None:
            est += v
        try:
            tok_in += int(r[7])
        except (TypeError, ValueError, IndexError):
            pass
        try:
            tok_out += int(r[8])
        except (TypeError, ValueError, IndexError):
            pass
    cap = _dec(cap_usd)
    remaining = None
    if cap is not None:
        remaining = str((cap - actual).quantize(Decimal("0.000001")))
    return {
        "rows": len(rows),
        "committed": len(committed),
        "actual_cost": str(actual.quantize(Decimal("0.000001"))),
        "est_cost": str(est.quantize(Decimal("0.000001"))),
        "tokens_in": tok_in,
        "tokens_out": tok_out,
        "cap_usd": cap_usd,
        "max_calls": max_calls,
        "remaining": remaining,
        "calls_used_pct": (round2(len(committed) / int(max_calls) * 100)
                           if max_calls and int(max_calls) > 0 else None),
    }


_RE_YAML_STR = re.compile(r'^\s*(cost_budget_usd|max_calls|model|provider_id'
                          r'|endpoint|authorization_ref|attested_at|attested_by'
                          r'|scope):\s*"?(.*?)"?\s*$')


def parse_provider_activation(text: str | None) -> dict | None:
    """Parse the operator activation YAML's scalar fields (regex — the
    cockpit stays stdlib-only). Returns None when the file is missing;
    individual missing fields stay absent (renderer shows UNKNOWN)."""
    if not text:
        return None
    out: dict = {}
    section = None
    for line in text.splitlines():
        if re.match(r"^authorization:\s*$", line):
            section = "authorization"
            continue
        if re.match(r"^llm:\s*$", line):
            section = "llm"
            continue
        m = _RE_YAML_STR.match(line)
        if not m:
            if line and not line[0].isspace() and not line.startswith("#"):
                section = None
            continue
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("'") and val.endswith("'"):
            val = val[1:-1]
        if section and val not in ("", "null"):
            out[key] = val
    return out or None


_RE_SCHTASKS_DATE = re.compile(
    r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?$")
_RE_SCHTASKS_DATE_US = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?$")


def _to24(hour: int, ampm: str | None) -> int:
    if ampm:
        ap = ampm.lower()
        if ap == "pm" and hour < 12:
            return hour + 12
        if ap == "am" and hour == 12:
            return 0
    return hour


def normalize_schtasks_date(raw) -> str | None:
    """``2026/12/5 6:30:00``, ``12/05/2026 06:30:00`` or the AM/PM-suffixed
    localized form ``12/5/2026 6:30:00 AM`` (schtasks / Get-ScheduledTask
    values) → ISO ``2026-12-05T06:30:00``; None otherwise. Pure
    reformulation of the snapshot's own fields (no timezone conversion is
    invented here)."""
    if not raw:
        return None
    m = _RE_SCHTASKS_DATE.match(str(raw).strip())
    if m:
        y, mo, d = (int(m.group(i)) for i in (1, 2, 3))
        h = _to24(int(m.group(4)), m.group(7))
        mi, s = int(m.group(5)), int(m.group(6) or 0)
        return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}"
    m = _RE_SCHTASKS_DATE_US.match(str(raw).strip())
    if m:
        mo, d, y = (int(m.group(i)) for i in (1, 2, 3))
        h = _to24(int(m.group(4)), m.group(7))
        mi, s = int(m.group(5)), int(m.group(6) or 0)
        return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}"
    return None


def verdict_distribution_rows(distribution: dict | None) -> list[list[str]]:
    """Verdict distribution dict → ordered display rows (PASS/FAIL/
    INCONCLUSIVE first, then any other real keys verbatim)."""
    distribution = distribution or {}
    order = ["PASS", "FAIL", "INCONCLUSIVE"]
    keys = [k for k in order if k in distribution] \
        + [k for k in sorted(distribution) if k not in order]
    return [[k, str(distribution[k])] for k in keys]


def ops_quality_stats(records: list[dict]) -> dict:
    """Acceptance-evidence records (one per production run, verbatim JSON
    dicts) → declared operational-quality derivations.

    - on-time rate: NORMAL runs / (NORMAL + CATCHUP) runs — NO_OP nights
      (future target) never processed a session, so they are excluded
      from the denominator, never counted as on-time or late.
    - delayed catch-ups: CATCHUP runs (a past target processed late).
    - anomalies: non-COMPLETED statuses (PARTIAL / ABORTED / BLOCKED) and
      every failed-optional-stage occurrence, verbatim.
    Zero denominator → on_time_rate None with status INCONCLUSIVE
    (the zero-denominator honesty rule: no sample is not 100%).
    """
    records = [r for r in (records or []) if isinstance(r, dict)]
    modes: dict[str, int] = {}
    statuses: dict[str, int] = {}
    anomalies: list[str] = []
    for r in records:
        mode = str(r.get("run_mode") or UNKNOWN_KEY)
        modes[mode] = modes.get(mode, 0) + 1
        status = str(r.get("status") or UNKNOWN_KEY)
        statuses[status] = statuses.get(status, 0) + 1
        if status not in ("COMPLETED", "NO_OP"):
            # NO_OP (future target, nothing to process) is a legal clean
            # no-op night — disclosed as its own mode, never an anomaly
            failed = ", ".join(str(s) for s in
                               (r.get("failed_optional_stages") or [])) or "—"
            anomalies.append(
                f"{r.get('execution_started_at', UNKNOWN_KEY)}"
                f" · {status} · mode={mode} · target={r.get('target_session', UNKNOWN_KEY)}"
                f" · 失败阶段: {failed}")
    processed = modes.get("NORMAL", 0) + modes.get("CATCHUP", 0)
    on_time = (str(round(modes.get("NORMAL", 0) / processed * 100, 1)) + "%"
               if processed else None)
    return {
        "runs": len(records),
        "modes": modes,
        "statuses": statuses,
        "on_time_rate": on_time,
        "on_time_status": "OK" if processed else "INCONCLUSIVE",
        "catchup_runs": modes.get("CATCHUP", 0),
        "no_op_runs": modes.get("NO_OP", 0),
        "anomalies": anomalies,
    }


UNKNOWN_KEY = "UNKNOWN"
