#!/usr/bin/env python3
"""Cycle-level seven-dimension quality report (2026-12-13 directive §4).

Post-pass over one R7 cycle's evidence directory: reconstructs each
segment's session dates from the snapshot calendar (the WF windows are
preregistered — reconstruction, never invention; a count mismatch is
skipped honestly), pairs them with the persisted daily returns, and
computes the dimensions the evidence supports via
``research_metrics.seven_dimension_report``.

Dimensions whose inputs are NOT persisted at this evidence level come
back honest: per-fill trade stats (trade_sample_significance ->
insufficient) and the no-AI control stream (ai_incremental_value ->
INCONCLUSIVE). REPORTING ONLY — verdict inputs are untouched.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT / "src"), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trading_lab.business.snapshot_source import (  # noqa: E402
    load_historical_snapshot,
)
from trading_lab.research_agent.research_metrics import (
    seven_dimension_report,
)
from trading_lab.research_agent.validate import (
    BASELINE_LABEL, FULL_WINDOW_LABEL, WF_FOLDS,
)

SEGMENTS_PER_LEVEL = len(WF_FOLDS) + 1   # F1..F3 + FINAL_OOS


def compute_report_for_evidence(evidence: dict, *, sessions: list[dt.date],
                                spy_closes: list[tuple[dt.date, Decimal]],
                                ) -> dict[str, object]:
    """One hypothesis's seven-dimension report (pure given inputs)."""
    segs = evidence["oos_segments"]
    if len(segs) % SEGMENTS_PER_LEVEL != 0:
        raise ValueError(
            f"oos_segments count {len(segs)} is not a multiple of "
            f"{SEGMENTS_PER_LEVEL} — unexpected evidence shape")
    n_levels = len(segs) // SEGMENTS_PER_LEVEL
    daily_by_level: dict[int, dict[dt.date, float]] = {}
    total_return_by_level: dict[int, float] = {}
    skipped_segments: list[str] = []
    for i in range(n_levels):
        level = i + 1   # stress_factors preregistered as (1, 2, 3) in order
        level_daily: dict[dt.date, float] = {}
        for seg in segs[i * SEGMENTS_PER_LEVEL:(i + 1) * SEGMENTS_PER_LEVEL]:
            start = dt.date.fromisoformat(str(seg["start"]))
            end = dt.date.fromisoformat(str(seg["end"]))
            in_window = [d for d in sessions if start <= d <= end]
            rets = list(seg["daily_log_returns"])
            # scored daily returns are ADJACENT stamp pairs: one fewer
            # than the scored stamps; the first session is the base
            if len(rets) != len(in_window) - 1:
                skipped_segments.append(
                    f"x{level}/{seg['label']}: {len(rets)} returns vs "
                    f"{len(in_window) - 1} session pairs — skipped, "
                    "never guessed")
                continue
            for d, r in zip(in_window[1:], rets):
                level_daily[d] = r
        daily_by_level[level] = level_daily
        fw = evidence[FULL_WINDOW_LABEL]["candidate"][f"x{level}"]
        total_return_by_level[level] = float(fw["total_return_pct"])

    same_symbol = float(
        evidence[FULL_WINDOW_LABEL]["same_symbol_buy_hold"]["x1"]
        ["total_return_pct"])
    b1 = float(
        evidence[FULL_WINDOW_LABEL][BASELINE_LABEL]["x1"]["total_return_pct"])

    report = seven_dimension_report(
        daily_by_level=daily_by_level,
        total_return_by_level=total_return_by_level,
        same_symbol_buy_hold_total_return_pct=same_symbol,
        b1_5050_total_return_pct=b1,
        spy_closes=spy_closes,
        trade_returns=[],          # per-fill stats not persisted at this level
        control_daily=None,        # no no-AI control stream in this evidence
        factor_name=str(evidence.get("factor_name", "")))
    report["evidence_hypothesis_id"] = evidence.get("hypothesis_id")
    report["daily_by_level"] = {
        str(level): {d.isoformat(): r for d, r in sorted(daily.items())}
        for level, daily in daily_by_level.items()}
    report["skipped_segments"] = skipped_segments
    report["inconclusive_dimensions_note"] = (
        "trade_sample_significance: per-fill returns are not persisted in "
        "this evidence level (fills count lives in the engine events only); "
        "ai_incremental_value: the cycle evidence carries no no-AI control "
        "stream — both answered INCONCLUSIVE/insufficient, never guessed")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--evidence-dir", required=True, type=Path,
                    help="cycle output dir containing evidence/*.json")
    ap.add_argument("--snapshot-dir", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)

    bundle = load_historical_snapshot(Path(args.snapshot_dir))
    sessions = sorted({b.ts_event_utc.date()
                       for bars in dict(bundle.bars).values() for b in bars})
    spy_closes = sorted(
        (b.ts_event_utc.date(), b.close)
        for b in dict(bundle.bars).get("SPY", ()))

    reports: dict[str, object] = {}
    for path in sorted(Path(args.evidence_dir).glob("evidence/*.json")):
        evidence = json.loads(path.read_text(encoding="utf-8-sig"))
        reports[str(evidence.get("hypothesis_id", path.stem))] = \
            compute_report_for_evidence(evidence, sessions=sessions,
                                        spy_closes=spy_closes)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"scope": "HIST-EXP-UNVERIFIED", "reports": reports},
                   indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    print(f"seven-dimension reports for {len(reports)} hypotheses "
          f"-> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
