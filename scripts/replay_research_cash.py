"""Read-only replay of the 20 archived R7 hypotheses. No registry writes.

Supply two or more local --snapshot directories and one or more --evidence
directories containing the original per-hypothesis JSON. Output is JSON to
stdout. No providers, training, activation, holdout or order endpoints.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trading_lab.business import research
from trading_lab.research_agent import dsl, validate as va
from trading_lab.research_agent.hypothesis import hypothesis_id_for

FAMILY = 20
WINDOW = (*va.WF_FOLDS, ("FINAL_OOS", va.FINAL_OOS_START, va.RESEARCH_WINDOW_END))


def paired_months(candidate, benchmark):
    """Exploratory one-sided sign test, Bonferroni across the fixed family."""
    unknown = {"status": "INCONCLUSIVE", "adjusted_p": None}
    if not candidate or candidate.keys() != benchmark.keys():
        return unknown
    months = defaultdict(float)
    for day in sorted(candidate):
        delta = candidate[day] - benchmark[day]
        if not math.isfinite(delta):
            return unknown
        months[day.strftime("%Y-%m")] += delta
    wins = sum(d > 0 for d in months.values())
    n = sum(d != 0 for d in months.values())
    if n < 12:
        return {**unknown, "wins": wins, "months": n}
    upper = sum(math.comb(n, k) for k in range(wins, n + 1)) / 2**n
    p = min(1.0, upper * FAMILY)
    return {"wins": wins, "months": n, "raw_p": upper, "adjusted_p": p,
            "status": "FLAG" if p <= 0.05 else "NO_FLAG"}


def segment_returns(stamps):
    """Adjacent observations inside each registered scoring period only."""
    result = {}
    counts = []
    for _, start, end in WINDOW:
        segment = [(t.date(), eq) for t, eq, *_ in stamps if start <= t.date() <= end]
        counts.append(len(segment))
        for (_, a), (day, b) in zip(segment, segment[1:]):
            if day in result or min(a, b) <= 0:
                raise ValueError("duplicate or nonpositive scoring observation")
            result[day] = math.log(float(b) / float(a))
    return result, min(counts)


class AuditedCurve(research.CurveRecorder):
    def stamp(self, ts):
        eng = self._eng
        if eng.unreserved_cash < 0 or not eng.conservation_report()["ok"]:
            raise ValueError("cash invariant failed")
        super().stamp(ts)


def verify_execution(eng):
    limits = {}
    for e in eng.events:
        if e.kind == "DECISION" and e.detail.startswith("side=buy"):
            if e.symbol in limits:
                raise ValueError("duplicate pending order")
            limits[e.symbol] = (Decimal(e.detail.split("cash_limit=")[1]), e.qty)
        elif e.kind == "FILL" and e.detail == "side=buy":
            limit, qty = limits.pop(e.symbol)
            if e.qty > qty or e.qty % 1 or e.qty * e.exec_price + e.commission > limit:
                raise ValueError("budget or quantity exceeded")
        elif e.kind in ("UNFILLED", "CANCEL", "REJECT"):
            limits.pop(e.symbol, None)
    if limits or not eng.conservation_report()["ok"]:
        raise ValueError("order or cash reconciliation failed")


def replay(bars, dataset, code, factor, *, symbols=None, rule=None, name=None):
    cost = research.stressed_cost(va.DEFAULT_COST, factor)
    eng = va._engine_for(bars, cost, dataset, code, va.INITIAL_CASH)
    rec = AuditedCurve(eng)
    if rule is not None:
        stats = dsl.run_dsl_rule(eng, symbol=symbols[0], rule=rule, record=rec)
    elif name is not None:
        stats = va.run_factor_rule(eng, symbol=symbols[0], factor_name=name, record=rec)
    else:
        research.run_buy_hold(eng, symbols=symbols, record=rec)
        stats = research.execution_stats(eng)
    verify_execution(eng)
    if stats["rejects"]:
        raise ValueError("unexpected rejection in archived replay")
    curve = rec.stamps
    if len({s[0].date() for s in curve}) != 1594 or len(curve) != 1594:
        raise ValueError("missing or duplicate equity stamp")
    if curve[0][1] != va.INITIAL_CASH:
        raise ValueError("inconsistent initial equity")
    returns, minimum = segment_returns(curve)
    metrics = research.curve_metrics(curve, initial_cash=va.INITIAL_CASH)
    return {"full": metrics, "execution": stats,
            "pooled": va._pooled_stats(list(returns.values()))}, returns, minimum


def run(evidence, snapshots):
    documents = [json.loads(p.read_text(encoding="utf-8-sig"))
                 for folder in evidence for p in sorted(folder.glob("*.json"))]
    if len(documents) != FAMILY or len({d["hypothesis_id"] for d in documents}) != FAMILY:
        raise ValueError("require the complete 20 distinct original R7 hypotheses")
    sources = {hashlib.sha256((p / "collection_manifest.json").read_bytes()).hexdigest(): p
               for p in snapshots}
    digest = hashlib.sha256()
    for path in [Path(__file__), *sorted((ROOT / "src/trading_lab").rglob("*.py"))]:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    code = digest.hexdigest()
    data, benchmarks, rows = {}, {}, []
    for d in documents:
        contract = d["contract"]
        dataset = contract["dataset_hash"]
        path = sources[contract["snapshot_sha256"]]
        if path not in data:
            bundle = va.load_historical_snapshot(path)
            bars = va._bars_between(bundle.bars, va._day_start(va.RESEARCH_WINDOW_START),
                                    va._day_end(va.RESEARCH_WINDOW_END))
            if set(bars) != {"QQQ", "SPY"} or any(len(b) != 1594 for b in bars.values()):
                raise ValueError("unexpected research universe or period")
            data[path] = bundle.dataset_hash, bars
        actual, bars = data[path]
        sessions = sorted({b.ts_event_utc.date() for series in bars.values() for b in series})
        session_digest = hashlib.sha256(
            "\n".join(day.isoformat() for day in sessions).encode()).hexdigest()
        if (len(sessions) != 1594 or session_digest != contract["sessions_sha256"]
                or str(va.RESEARCH_WINDOW_START) != contract["window_start"]
                or str(va.RESEARCH_WINDOW_END) != contract["window_end"]):
            raise ValueError("scoring calendar mismatch")
        if actual != dataset or Decimal(contract["initial_cash"]) != va.INITIAL_CASH:
            raise ValueError("original snapshot or starting cash mismatch")
        if "dsl" in d:
            raw = d["dsl"]
            hyp = dsl.DslHypothesis.model_validate(
                {k: v for k, v in raw.items() if k in dsl.DslHypothesis.model_fields})
            key = dsl.dsl_hypothesis_id(hyp)
            symbol, name, rule = hyp.symbol, hyp.hypothesis_name, dsl.compile_hypothesis(hyp)
        else:
            symbol, name, rule = d["symbol"], d["factor_name"], None
            key = hypothesis_id_for(name, symbol, d["statement"], d["study_prereg"])
        if key != d["hypothesis_id"]:
            raise ValueError("archived rule identity mismatch")
        row = {"id": key, "symbol": symbol, "name": name, "dataset": dataset,
               "original": d["verdict"], "costs": {}}
        inputs, minimums = {}, []
        for f in va.STRESS_FACTORS:
            metrics, returns, minimum = replay(
                bars, dataset, code, f, symbols=(symbol,), rule=rule, name=name)
            inputs[f] = list(returns.values())
            minimums.append(minimum)
            row["costs"][f] = metrics
            for symbols, label in [((symbol,), "same_symbol"), (("QQQ", "SPY"), "B1")]:
                cache_key = dataset, f, symbols
                if cache_key not in benchmarks:
                    benchmarks[cache_key] = replay(bars, dataset, code, f, symbols=symbols)
                comparison, ref, _ = benchmarks[cache_key]
                if returns.keys() != ref.keys():
                    raise ValueError("unmatched dates")
                metrics[label] = comparison
                if f == 1 and label == "same_symbol":
                    row["paired_months"] = paired_months(returns, ref)
        row["verdict"], row["reasons"] = va.evaluate_verdict(
            pooled_rets_x1=inputs[1], pooled_rets_x3=inputs[3], min_segment_stamps=min(minimums))
        rows.append(row)
    return {"execution": research.RESEARCH_VERSION, "source_sha256": code,
            "scope": "HIST-EXP-UNVERIFIED", "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", action="append", type=Path, required=True)
    parser.add_argument("--snapshot", action="append", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.evidence, args.snapshot), sort_keys=True))
