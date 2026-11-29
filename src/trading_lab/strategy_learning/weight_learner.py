"""Continuous-learning minimal loop (R4 C-line): strategy-weight rolling
optimization — the preregistered mechanism of
``configs/r4_learning_prereg.yaml``.

The learner is a PURE function of strictly-trailing daily returns; the
replay engine applies it causally month-by-month over real strategy
return streams and versions every output (sha256 of
method|train_end|weights). This genuinely changes the strategy decision
function (the blend weights), satisfies the two-batch divergence proof,
and allows a NO_INCREMENT verdict when the learned blend fails to beat
the fixed equal-weight baseline.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Sequence

__all__ = [
    "LEARNING_METHOD", "TRAILING_DAYS", "WeightVersion", "learn_weights",
    "replay_causal_learning",
]

LEARNING_METHOD = "inverse_vol_weights"
TRAILING_DAYS = 60


def learn_weights(rets_by_strategy: Mapping[str, Sequence[float]]) -> dict[str, float]:
    """Inverse-volatility weights over the trailing window (normalized,
    sum = 1). A strategy with zero dispersion gets the mean share."""
    inv: dict[str, float] = {}
    for name, rets in rets_by_strategy.items():
        if len(rets) < 2:
            inv[name] = 1.0
            continue
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        inv[name] = (1.0 / std) if std > 0 else 1.0
    total = sum(inv.values())
    return {name: v / total for name, v in inv.items()}


def version_hash(method: str, train_end: dt.date,
                 weights: Mapping[str, float]) -> str:
    payload = method + "|" + train_end.isoformat() + "|" + json.dumps(
        {k: round(v, 8) for k, v in sorted(weights.items())}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class WeightVersion:
    version: str
    train_end: dt.date
    weights: dict[str, float]
    applied_days: int
    period_return_pct: str   # forward return over the applied window

    def diff_from(self, other: "WeightVersion") -> dict[str, list[float]]:
        """Real parameter differences between two versions (C3)."""
        return {
            name: [round(other.weights.get(name, 0.0), 6),
                   round(self.weights.get(name, 0.0), 6)]
            for name in sorted(set(other.weights) | set(self.weights))
            if round(other.weights.get(name, 0.0), 6)
            != round(self.weights.get(name, 0.0), 6)
        }


try:
    import json as _json
except ImportError:   # pragma: no cover
    raise


def replay_causal_learning(
    *,
    daily_returns: Mapping[str, list[tuple[dt.date, float]]],
    baseline_weights: Mapping[str, float],
    trailing_days: int = TRAILING_DAYS,
    method: str = LEARNING_METHOD,
) -> dict[str, object]:
    """Causal monthly replay over the strategies' daily return streams.

    For each calendar month with at least ``trailing_days`` prior
    observations: learn weights from STRICTLY PRIOR stamps, apply them
    to every trading day of that month, version the output. The
    equal-weight ``baseline_weights`` blend runs identically for the
    incremental-value verdict. Nothing from a month is ever used to
    train that same month."""
    dates = sorted({d for stream in daily_returns.values()
                    for d, _ in stream})
    ret_by: dict[str, dict[dt.date, float]] = {
        name: dict(stream) for name, stream in daily_returns.items()}
    months: list[dt.date] = []
    seen: set[tuple[int, int]] = set()
    for d in dates:
        key = (d.year, d.month)
        if key not in seen:
            seen.add(key)
            months.append(d)
    versions: list[WeightVersion] = []
    blend_log: list[tuple[dt.date, float]] = []
    base_log: list[tuple[dt.date, float]] = []
    current_month: tuple[int, int] | None = None
    active: dict[str, float] = dict(baseline_weights)
    train_end: dt.date | None = None
    version: WeightVersion | None = None
    for d in dates:
        key = (d.year, d.month)
        past = [x for x in dates if x < d]
        if key != current_month and len(past) >= trailing_days:
            current_month = key
            train_end = past[-1]
            window = past[-trailing_days:]
            rets = {name: [ret_by[name][x] for x in window if x in ret_by[name]]
                    for name in daily_returns}
            weights = learn_weights(rets)
            active = weights
            version = WeightVersion(
                version=version_hash(method, train_end, weights),
                train_end=train_end, weights=weights, applied_days=0,
                period_return_pct="0.00")
            if not versions or versions[-1].version != version.version:
                versions.append(version)
        blend = sum(active.get(name, 0.0) * ret_by[name].get(d, 0.0)
                    for name in daily_returns)
        base = sum(baseline_weights.get(name, 0.0) * ret_by[name].get(d, 0.0)
                   for name in daily_returns)
        blend_log.append((d, blend))
        base_log.append((d, base))
        if version is not None:
            versions[-1] = WeightVersion(
                version=version.version, train_end=version.train_end,
                weights=version.weights,
                applied_days=versions[-1].applied_days + 1,
                period_return_pct=version.period_return_pct)
            version = versions[-1]

    def _cum(log: list[tuple[dt.date, float]]) -> float:
        return math.exp(sum(r for _, r in log)) - 1.0 if log else 0.0

    blend_total = _cum(blend_log)
    base_total = _cum(base_log)
    diffs: list[dict[str, object]] = []
    for a, b in zip(versions, versions[1:]):
        diffs.append({"from_version": a.version, "to_version": b.version,
                      "changed_weights": b.diff_from(a)})
    verdict = ("NO_INCREMENT — learned blend does not beat the fixed "
               "equal-weight baseline"
               if blend_total <= base_total else
               "INCREMENT — learned blend beats the fixed baseline")
    return {
        "method": method,
        "versions": [
            {"version": v.version, "train_end": v.train_end.isoformat(),
             "weights": {k: round(x, 6) for k, x in v.weights.items()},
             "applied_days": v.applied_days}
            for v in versions
        ],
        "version_count": len(versions),
        "parameter_diffs": diffs,
        "learned_blend_total_return_pct": round(blend_total * 100, 2),
        "baseline_total_return_pct": round(base_total * 100, 2),
        "verdict": verdict,
        "causal_note": (
            "weights for each month are learned ONLY from strictly prior "
            "trailing stamps; forward data is never visible to training"),
    }
