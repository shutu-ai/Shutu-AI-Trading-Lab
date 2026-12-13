"""R7 C线 Phase 2 — 等基契约独立验证（S3）.

设计权威：``docs/plans/R7_research_agent_design.md`` §3 S3；
预注册：``configs/r7_prereg.yaml``（窗口/折/判据/成本压力，commit 先于
运行）。每个 HYPOTHESIZED 假设在 research-window 真实快照上运行：

- **等基契约强制**：``business.basis_contract.build_basis_contract``
  从真实工件计算（snapshot/dataset/sessions 哈希 + git SHA，占位串
  不过关）；所有 arm（候选因子规则 + B1 基线）以同一 contract 的
  dataset_hash/code_sha 构造引擎；判定前机械核对每个分段记录的
  dataset_hash——任何不匹配 → ``BasisMismatch``，拒绝出结论。
- **独立 WF**：复用 ``scripts/run_r3_competition.py`` 的分段方法
  （R3 折结构 + 最终 OOS；段内计分 = 段首净值为基、段内费用/换手/
  回撤、预热不计入）。规则无参数搜索（常量预注册，一次运行）。
- **成本压力 x1/x2/x3**：``stressed_cost``（spread+slippage 缩放）。
- **三值判定（预注册判据，先声明后执行）**：
  PASS = pooled OOS Sharpe(x1) > 0 且 pooled OOS 收益(x3) >= 0；
  FAIL = 分母有效但任一判据不成立；零分母（计分段 stamps < 2、
  pooled 收益数 < 2、std=0）→ INCONCLUSIVE——绝不报 100%。
- **FULL_WINDOW_DEVELOPMENT**：全窗口开发内结果单独标注、单独存放，
  结构上不进入判定输入（判定函数只接收 WF/OOS 分段数据）。
- **结论标签**：一切判定 HIST-EXP-UNVERIFIED——历史实验 ≠ 策略有效性。

模块边界：只读复用 business（basis_contract/research/snapshot_source）
与 backtest 引擎；不导入 oms/risk/brokers/data（§3.6 所有权纪律）。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from trading_lab.business.research_execution import ResearchEngine
from trading_lab.backtest.engine import DEFAULT_COST
from trading_lab.business.basis_contract import (
    assert_equal_basis,
    build_basis_contract,
)
from trading_lab.business.research import (
    CurveRecorder,
    curve_metrics,
    run_return_rule,
    run_buy_hold,
    stressed_cost,
)
from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.research_agent.factor_library import (
    FACTOR_LIBRARY,
    MOMENTUM_WINDOW,
    MR_WINDOW,
    VOL_WINDOW,
)
from trading_lab.research_agent.hypothesis import HypothesisSpec

__all__ = [
    "BASELINE_LABEL",
    "CONCLUSION_LABEL",
    "FACTOR_RULES",
    "FINAL_OOS_START",
    "FULL_WINDOW_LABEL",
    "INITIAL_CASH",
    "LOW_VOL_THRESHOLD",
    "RESEARCH_WINDOW_END",
    "RESEARCH_WINDOW_START",
    "STRESS_FACTORS",
    "WF_FOLDS",
    "ExperimentOutcome",
    "FactorRule",
    "SegmentScore",
    "assert_equal_basis_hashes",
    "evaluate_verdict",
    "run_factor_rule",
    "run_hypothesis_experiment",
]

# -- 预注册研究窗口与分段（与 configs/r7_prereg.yaml 一致，commit 先于运行）
RESEARCH_WINDOW_START = dt.date(2020, 7, 27)
RESEARCH_WINDOW_END = dt.date(2026, 11, 27)
WF_FOLDS: tuple[tuple[str, dt.date, dt.date], ...] = (
    ("F1", dt.date(2022, 7, 25), dt.date(2023, 7, 25)),
    ("F2", dt.date(2023, 7, 25), dt.date(2024, 7, 24)),
    ("F3", dt.date(2024, 7, 24), dt.date(2025, 7, 24)),
)
FINAL_OOS_START = dt.date(2025, 7, 25)
STRESS_FACTORS = (1, 2, 3)
INITIAL_CASH = Decimal("100000")

FULL_WINDOW_LABEL = "FULL_WINDOW_DEVELOPMENT"
CONCLUSION_LABEL = "HIST-EXP-UNVERIFIED"
BASELINE_LABEL = "B1_buy_hold_50_50"

#: 预注册低波阈值（因果常量，与 R3 core-satellite 的 SAT_VOL_THRESHOLD
#: 同源——不是全样本分位数）
LOW_VOL_THRESHOLD = 0.25

#: 计分段最小 stamps / pooled 最小收益数（零分母判据，预注册）
MIN_STAMPS_REQUIRED = 2
MIN_RETURNS_REQUIRED = 2


# ---------------------------------------------------------------------------
# 预注册因子规则（每因子一条固定因果规则，无参数搜索）
# ---------------------------------------------------------------------------

def _hold_positive(value: float | None) -> bool:
    return value is not None and value > 0.0


def _hold_low_vol(value: float | None) -> bool:
    return value is not None and value <= LOW_VOL_THRESHOLD


@dataclasses.dataclass(frozen=True)
class FactorRule:
    """One preregistered deterministic trading rule for one factor."""

    factor_name: str
    warmup_closes: int                       # 因子窗口 + 1 个收盘
    should_hold: Callable[..., bool]
    description: str
    #: prereg v2 cross-asset confirmation: "PAIR" resolves to the fixed
    #: 2-ETF partner of the hypothesis symbol (SPY<->QQQ); a literal
    #: pins the partner. None = single-stream rule (v1 semantics).
    other_symbol: str | None = None


#: the fixed pair universe (preregistered — the R7 registry is SPY/QQQ)
PAIR_PARTNER: Mapping[str, str] = {"SPY": "QQQ", "QQQ": "SPY"}
PAIR_SENTINEL = "PAIR"


def _hold_positive(value: float | None) -> bool:
    return value is not None and value > 0.0


def _hold_low_vol(value: float | None) -> bool:
    return value is not None and value <= LOW_VOL_THRESHOLD


def _hold_pair_positive(value: float | None,
                        other_value: float | None) -> bool:
    """Cross-asset confirmation: BOTH the symbol's and the partner's
    factor values must be defined and positive."""
    return _hold_positive(value) and _hold_positive(other_value)


FACTOR_RULES: Mapping[str, FactorRule] = {
    "momentum_20d": FactorRule(
        factor_name="momentum_20d", warmup_closes=MOMENTUM_WINDOW + 1,
        should_hold=_hold_positive,
        description="hold while momentum_20d > 0, else cash"),
    "mean_reversion_zscore_5d": FactorRule(
        factor_name="mean_reversion_zscore_5d", warmup_closes=MR_WINDOW + 1,
        should_hold=_hold_positive,
        description="hold while mean_reversion_zscore_5d > 0, else cash"),
    "realized_vol_20d": FactorRule(
        factor_name="realized_vol_20d", warmup_closes=VOL_WINDOW + 1,
        should_hold=_hold_low_vol,
        description=f"hold while realized_vol_20d <= {LOW_VOL_THRESHOLD}, "
                    "else cash"),
    # -- prereg v2（2026-12-13 指令 §4）新机制家族 -------------------------
    "regime_gate_mom20_tau020": FactorRule(
        factor_name="regime_gate_mom20_tau020", warmup_closes=VOL_WINDOW + 1,
        should_hold=_hold_positive,
        description="hold while gated momentum (vol<=0.20) > 0, else cash"),
    "regime_gate_mom20_tau025": FactorRule(
        factor_name="regime_gate_mom20_tau025", warmup_closes=VOL_WINDOW + 1,
        should_hold=_hold_positive,
        description="hold while gated momentum (vol<=0.25) > 0, else cash"),
    "regime_gate_mom20_tau030": FactorRule(
        factor_name="regime_gate_mom20_tau030", warmup_closes=VOL_WINDOW + 1,
        should_hold=_hold_positive,
        description="hold while gated momentum (vol<=0.30) > 0, else cash"),
    "xasset_mom20": FactorRule(
        factor_name="xasset_mom20", warmup_closes=MOMENTUM_WINDOW + 1,
        should_hold=_hold_pair_positive, other_symbol=PAIR_SENTINEL,
        description="hold while BOTH own and pair partner's momentum_20d "
                    "> 0, else cash"),
}


def run_factor_rule(eng: ResearchEngine, *, symbol: str, factor_name: str,
                    record: CurveRecorder) -> dict[str, object]:
    """Apply a registered factor through the shared cash and fill policy."""
    rule = FACTOR_RULES[factor_name]
    fn = FACTOR_LIBRARY[factor_name].fn
    if rule.other_symbol is None:
        return run_return_rule(eng, symbol=symbol, record=record,
                               warmup=rule.warmup_closes,
                               should_hold=lambda returns:
                               rule.should_hold(fn(returns)))
    other = (PAIR_PARTNER[symbol] if rule.other_symbol == PAIR_SENTINEL
             else rule.other_symbol)
    return run_return_rule(eng, symbol=symbol, record=record,
                           warmup=rule.warmup_closes,
                           should_hold=lambda returns, other_returns:
                           rule.should_hold(fn(returns), fn(other_returns)),
                           other_symbol=other)


# ---------------------------------------------------------------------------
# 三值判定（纯函数）与等基哈希核对
# ---------------------------------------------------------------------------

def evaluate_verdict(*, pooled_rets_x1: Sequence[float],
                     pooled_rets_x3: Sequence[float],
                     min_segment_stamps: int,
                     ) -> tuple[str, tuple[str, ...]]:
    """Preregistered three-valued verdict. Zero denominators first (they
    are INCONCLUSIVE, never a percentage), then the two declared
    criteria: pooled OOS Sharpe(x1) > 0 AND pooled OOS return(x3) >= 0.
    """
    reasons: list[str] = []
    if min_segment_stamps < MIN_STAMPS_REQUIRED:
        reasons.append(
            f"ZERO_DENOMINATOR:min_segment_stamps={min_segment_stamps}"
            f"<{MIN_STAMPS_REQUIRED}")
    if len(pooled_rets_x1) < MIN_RETURNS_REQUIRED:
        reasons.append(
            f"ZERO_DENOMINATOR:pooled_oos_returns_x1={len(pooled_rets_x1)}"
            f"<{MIN_RETURNS_REQUIRED}")
    if len(pooled_rets_x3) < MIN_RETURNS_REQUIRED:
        reasons.append(
            f"ZERO_DENOMINATOR:pooled_oos_returns_x3={len(pooled_rets_x3)}"
            f"<{MIN_RETURNS_REQUIRED}")
    if reasons:
        return "INCONCLUSIVE", tuple(reasons)

    mean = sum(pooled_rets_x1) / len(pooled_rets_x1)
    var = sum((r - mean) ** 2 for r in pooled_rets_x1) \
        / (len(pooled_rets_x1) - 1)
    std = math.sqrt(var)
    if std == 0.0:
        return "INCONCLUSIVE", ("ZERO_DENOMINATOR:zero_dispersion_x1",)
    sharpe_x1 = mean / std * math.sqrt(252.0)
    return_x3 = math.exp(sum(pooled_rets_x3)) - 1.0

    failures: list[str] = []
    if not sharpe_x1 > 0.0:
        failures.append(
            f"CRITERION_FAIL:pooled_oos_sharpe_x1={sharpe_x1:.4f}<=0")
    if not return_x3 >= 0.0:
        failures.append(
            f"CRITERION_FAIL:pooled_oos_return_x3={return_x3:.6f}<0")
    if failures:
        return "FAIL", tuple(failures)
    return "PASS", ()


def assert_equal_basis_hashes(contract: Mapping[str, str],
                              recorded_hashes: Sequence[Any]) -> None:
    """Every recorded arm hash must equal the contract's dataset_hash,
    and the contract itself must bind REAL hashes (no placeholders) —
    otherwise no verdict is produced (BasisMismatch). Accepts raw hash
    strings or SegmentScore objects (their ``dataset_hash`` is read)."""
    def _hash_of(h: Any) -> str:
        return str(getattr(h, "dataset_hash", h))

    arms: dict[str, Mapping[str, str]] = {"contract": dict(contract)}
    for i, h in enumerate(recorded_hashes):
        arms[f"arm_{i}"] = {**dict(contract), "dataset_hash": _hash_of(h)}
    assert_equal_basis(arms)


# ---------------------------------------------------------------------------
# 分段与实验
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class SegmentScore:
    """One scored WF segment (candidate or baseline, one cost level)."""

    label: str
    start: str
    end: str
    arm: str
    stamps: int
    daily_log_returns: tuple[float, ...]
    dataset_hash: str
    metrics: Mapping[str, object] | None = None   # None when stamps < 2


@dataclasses.dataclass(frozen=True)
class ExperimentOutcome:
    """Everything one hypothesis experiment archives (evidence JSON)."""

    hypothesis_id: str
    factor_name: str
    symbol: str
    statement: str
    verdict: str
    reasons: tuple[str, ...]
    contract: Mapping[str, str]
    verdict_inputs: Mapping[str, Any]
    oos_pooled: Mapping[str, Mapping[str, Any]]
    oos_segments: tuple[SegmentScore, ...]
    full_window_development: Mapping[str, Any]
    baseline_b1_full_window: Mapping[str, Any] | None
    evidence_path: str


def _day_start(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)


def _day_end(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, 23, 59,
                       tzinfo=dt.timezone.utc)


def _bars_between(bars: Mapping[str, Sequence],
                  start: dt.datetime, end: dt.datetime) -> dict[str, list]:
    return {s: [b for b in v if start <= b.ts_event_utc <= end]
            for s, v in bars.items()}


def _engine_for(bars: Mapping[str, Sequence], cost, ds_hash: str,
                code_sha: str, initial_cash: Decimal) -> ResearchEngine:
    eng = ResearchEngine(bars=bars, initial_cash=initial_cash, seed=0,
                         dataset_hash=ds_hash, code_hash=code_sha)
    eng.cost = cost
    return eng


def _score_segment(label: str, start: dt.date, end: dt.date, arm: str,
                   stamps, eng: ResearchEngine, initial_cash: Decimal,
                   ) -> SegmentScore:
    """Segment scoring (R3 method): period-start base, segment-scoped
    fees/turnover/DD, contiguous within-segment log returns only."""
    seg = [s for s in stamps if s[0] >= _day_start(start)]
    ds_hash = str(eng.run_id["dataset_hash"])
    if len(seg) < MIN_STAMPS_REQUIRED:
        return SegmentScore(label=label, start=start.isoformat(),
                            end=end.isoformat(), arm=arm, stamps=len(seg),
                            daily_log_returns=(), dataset_hash=ds_hash)
    rets = []
    for (_, e0, *_), (_, e1, *_) in zip(seg, seg[1:]):
        if e0 > 0 and e1 > 0:
            rets.append(math.log(float(e1) / float(e0)))
    metrics = curve_metrics(seg, initial_cash=initial_cash, eng=eng,
                            sessions=len(seg))
    return SegmentScore(label=label, start=start.isoformat(),
                        end=end.isoformat(), arm=arm, stamps=len(seg),
                        daily_log_returns=tuple(rets), dataset_hash=ds_hash,
                        metrics=metrics)


def _pooled_stats(rets: Sequence[float]) -> dict[str, Any]:
    pooled: dict[str, Any] = {"returns_count": len(rets), "sharpe": None,
                              "return": None}
    if len(rets) >= MIN_RETURNS_REQUIRED:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std > 0:
            pooled["sharpe"] = round(mean / std * math.sqrt(252.0), 4)
        pooled["return"] = round(math.exp(sum(rets)) - 1.0, 6)
    return pooled


def run_hypothesis_experiment(
    spec: HypothesisSpec, *,
    snapshot_dir: Path, repo_root: Path, output_dir: Path,
    window_start: dt.date = RESEARCH_WINDOW_START,
    window_end: dt.date = RESEARCH_WINDOW_END,
    folds: Sequence[tuple[str, dt.date, dt.date]] = WF_FOLDS,
    final_oos_start: dt.date = FINAL_OOS_START,
    stress_factors: Sequence[int] = STRESS_FACTORS,
    initial_cash: Decimal = INITIAL_CASH,
) -> ExperimentOutcome:
    """One hypothesis → equal-basis WF experiment → three-valued verdict.

    全窗口结果只进 ``FULL_WINDOW_DEVELOPMENT`` 段（结构性隔离：判定
    输入仅来自 WF 分段）；dataset_hash 不匹配在判定前 raise。
    """
    contract = build_basis_contract(
        snapshot_dir=Path(snapshot_dir), repo=Path(repo_root),
        window_start=window_start, window_end=window_end,
        initial_cash=initial_cash)
    ds_hash, code_sha = contract["dataset_hash"], contract["code_sha"]
    bundle = load_historical_snapshot(Path(snapshot_dir))
    baseline_symbols = tuple(sorted(bundle.bars))
    w0, w1 = _day_start(window_start), _day_end(window_end)
    window_bars = _bars_between(dict(bundle.bars), w0, w1)
    level_costs = {f: (DEFAULT_COST if f == 1 else stressed_cost(DEFAULT_COST, f))
                   for f in stress_factors}

    # -- candidate WF segments, one independent run per fold × level -----
    segments_by_level: dict[int, list[SegmentScore]] = {}
    for level in stress_factors:                     # cost multiplier
        scored: list[SegmentScore] = []
        for label, train_end, test_end in folds:
            scored.append(_run_candidate_segment(
                spec, window_bars, w0, _day_end(test_end), label, train_end,
                level_costs[level], ds_hash, code_sha, initial_cash))
        scored.append(_run_candidate_segment(
            spec, window_bars, w0, w1, "FINAL_OOS", final_oos_start,
            level_costs[level], ds_hash, code_sha, initial_cash))
        segments_by_level[level] = scored

    # -- full-window DEVELOPMENT runs (never verdict inputs) -------------
    fw_candidate = {
        f"x{level}": _run_candidate_full_window(
            spec, window_bars, level_costs[level], ds_hash, code_sha,
            initial_cash)
        for level in stress_factors}
    fw_baseline = {
        f"x{level}": _run_baseline_full_window(
            window_bars, baseline_symbols, level_costs[level], ds_hash,
            code_sha, initial_cash)
        for level in stress_factors}

    # -- equal-basis enforcement BEFORE any verdict ----------------------
    recorded = [s.dataset_hash
                for segs in segments_by_level.values() for s in segs]
    assert_equal_basis_hashes(contract, recorded)

    # -- verdict from PREREGISTERED criteria over WF/OOS inputs only -----
    rets_x1 = [r for s in segments_by_level[stress_factors[0]]
               for r in s.daily_log_returns]
    rets_x3 = [r for s in segments_by_level[stress_factors[-1]]
               for r in s.daily_log_returns]
    min_stamps = min(s.stamps for s in segments_by_level[stress_factors[0]]
                     + segments_by_level[stress_factors[-1]])
    verdict, reasons = evaluate_verdict(
        pooled_rets_x1=rets_x1, pooled_rets_x3=rets_x3,
        min_segment_stamps=min_stamps)

    oos_pooled = {
        f"x{f}": _pooled_stats([r for s in segments_by_level[f]
                                for r in s.daily_log_returns])
        for f in stress_factors}
    outcome = ExperimentOutcome(
        hypothesis_id=spec.hypothesis_id, factor_name=spec.factor_name,
        symbol=spec.symbol, statement=spec.statement, verdict=verdict,
        reasons=reasons, contract=contract,
        verdict_inputs={"pooled_rets_x1": list(rets_x1),
                        "pooled_rets_x3": list(rets_x3),
                        "min_segment_stamps": min_stamps},
        oos_pooled=oos_pooled,
        oos_segments=tuple(segments_by_level[stress_factors[0]]),
        full_window_development={
            "note": f"{FULL_WINDOW_LABEL} — 开发内全窗口结果，非 OOS，"
                    "不参与任何判定，不得改称未见数据",
            "candidate": fw_candidate,
            BASELINE_LABEL: fw_baseline,
            "same_symbol_buy_hold": {
                f"x{level}": _run_baseline_full_window(
                    window_bars, (spec.symbol,), level_costs[level], ds_hash,
                    code_sha, initial_cash)
                for level in stress_factors},
        },
        baseline_b1_full_window=fw_baseline,
        evidence_path=str(Path(output_dir) / "evidence"
                          / f"{spec.hypothesis_id}.json"))

    evidence_dir = Path(output_dir) / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / f"{spec.hypothesis_id}.json").write_text(
        json.dumps(_evidence_dict(spec, outcome, segments_by_level),
                   indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    return outcome


def _run_candidate_segment(
    spec: HypothesisSpec, window_bars: Mapping[str, Sequence],
    run_start: dt.datetime, run_end: dt.datetime, label: str,
    score_from: dt.date, cost, ds_hash: str, code_sha: str,
    initial_cash: Decimal,
) -> SegmentScore:
    bars = _bars_between(window_bars, run_start, run_end)
    eng = _engine_for(bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    run_factor_rule(eng, symbol=spec.symbol,
                    factor_name=spec.factor_name, record=rec)
    return _score_segment(label, score_from, run_end.date(), "candidate",
                          rec.stamps, eng, initial_cash)


def _run_candidate_full_window(spec: HypothesisSpec,
                               window_bars: Mapping[str, Sequence], cost,
                               ds_hash: str, code_sha: str,
                               initial_cash: Decimal) -> Mapping[str, object]:
    eng = _engine_for(window_bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    stats = run_factor_rule(eng, symbol=spec.symbol,
                            factor_name=spec.factor_name, record=rec)
    return {**curve_metrics(rec.stamps, initial_cash=initial_cash, eng=eng),
            "execution": stats}


def _run_baseline_full_window(window_bars: Mapping[str, Sequence],
                              symbols: Sequence[str], cost, ds_hash: str,
                              code_sha: str,
                              initial_cash: Decimal) -> Mapping[str, object]:
    eng = _engine_for(window_bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=symbols, record=rec)
    return curve_metrics(rec.stamps, initial_cash=initial_cash, eng=eng,
                         sessions=len(rec.stamps))


def _evidence_dict(spec: HypothesisSpec, outcome: ExperimentOutcome,
                   segments_by_level: Mapping[int, list[SegmentScore]],
                   ) -> dict[str, Any]:
    return {
        "conclusion_label": CONCLUSION_LABEL,
        "honesty_note": "历史实验 ≠ 策略有效性（UNVERIFIED，直至前向窗口）",
        "hypothesis_id": spec.hypothesis_id,
        "factor_name": spec.factor_name,
        "symbol": spec.symbol,
        "statement": spec.statement,
        "study_prereg": spec.study_prereg,
        "contract": dict(outcome.contract),
        "verdict": outcome.verdict,
        "reasons": list(outcome.reasons),
        "verdict_inputs": outcome.verdict_inputs,
        "oos_pooled": outcome.oos_pooled,
        "oos_segments": [
            {**dataclasses.asdict(s),
             "daily_log_returns": list(s.daily_log_returns),
             "metrics": dict(s.metrics) if s.metrics else None}
            for level, segs in segments_by_level.items()
            for s in segs],
        FULL_WINDOW_LABEL: outcome.full_window_development,
        "equal_basis_note": (
            "候选 arm 与 B1 基线在同一 research-window 快照、同一初始本金、"
            "同一成本模型、同一 next-open 执行下运行；dataset_hash 不匹配"
            "即拒绝出结论"),
        "limitations": [
            "raw prices, no corporate actions: no total-return/alpha claims",
            "PIT ASSUMED (next-open availability)",
            "EXPLORATORY basis; Holdout SEALED — 开发内证据永不改称 holdout",
            "固定规则无参数搜索；WF 分段仅计分，不选参",
        ],
    }
