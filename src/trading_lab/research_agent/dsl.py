"""R7 C线 Phase 3 — 受控研究 DSL（AI 假设的唯一合法形态）.

设计权威：``docs/plans/R7_research_agent_design.md`` §3 S1/S2；
预注册：本轮 commit（``AI_PREREG_VERSION``，commit 先于任何运行）。

硬边界（先声明后执行）：

- **AI 输出只是 DSL 数据，永远不是代码**：假设必须落在本模块的
  pydantic 闭集 schema 内（``DslHypothesis``，``extra="forbid"``），
  由本模块的纯函数解释执行——任何 DSL 外的输出在解析侧 fail-closed
  （``research_agent.hypothesis_gen``），到不了本模块。
- **禁止 eval/exec/compile/__import__**：因子计算是预注册公式族的
  纯函数实现（stdlib ``math``，与 ``factor_library`` 同一口径），
  规则 = 闭集词表（``gt``/``lte``）+ 有界参数，解释器是普通函数
  调用，没有任何字符串求值路径。
- **参数有界**：窗口与阈值落在本模块声明的区间内（越界 = 不在
  DSL 内 = 拒绝）。检验配置（``TestConfig``）只能回读本轮预注册
  标签——窗口/折/判据/成本压力全部是代码常量（沿用 Phase 2 的
  ``validate.py`` 预注册常量），AI 不可改。
- **独立验证层只读复用**：等基契约、三值判定、等基哈希核对全部
  import 自 ``research_agent.validate`` / ``business.basis_contract``
  ——本模块不修改任何验证层代码（假设生成侧与验证侧的隔离）。
- **诚实失败语义**：因子值 ``None``（样本不足/数学无定义）→ 不
  持有（现金）；组合腿任一 ``None`` → 整体 ``None``——绝不用部分
  数据猜一个信号。实验异常如实登记 INCONCLUSIVE（运行器侧）。

历史实验 ≠ 策略有效性：本模块产出可回测规则与 HIST-EXP 判定输入，
不是交易信号，更不是盈利证据（UNVERIFIED，直至前向窗口）。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from trading_lab.backtest.engine import BacktestEngine, DEFAULT_COST
from trading_lab.business.basis_contract import build_basis_contract
from trading_lab.business.research import (
    CurveRecorder,
    curve_metrics,
    max_affordable_qty,
    run_buy_hold,
    stressed_cost,
)
from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.research_agent.factor_library import ANNUALIZATION_DAYS
from trading_lab.research_agent.hypothesis import hypothesis_id_for
from trading_lab.security.canonical import canonical_digest
from trading_lab.research_agent.validate import (
    BASELINE_LABEL,
    CONCLUSION_LABEL,
    FINAL_OOS_START,
    FULL_WINDOW_LABEL,
    INITIAL_CASH,
    MIN_RETURNS_REQUIRED,
    MIN_STAMPS_REQUIRED,
    RESEARCH_WINDOW_END,
    RESEARCH_WINDOW_START,
    STRESS_FACTORS,
    WF_FOLDS,
    ExperimentOutcome,
    SegmentScore,
    assert_equal_basis_hashes,
    evaluate_verdict,
)

__all__ = [
    "AI_PREREG_VERSION",
    "COMBO_LEG_WEIGHT_BOUNDS",
    "COMBO_THRESHOLD_BOUNDS",
    "FACTOR_KIND_LABELS",
    "FACTOR_TYPE_LABELS",
    "OPERATOR_SYMBOLS",
    "THRESHOLD_BOUNDS",
    "WINDOW_BOUNDS",
    "CompiledRule",
    "DslHypothesis",
    "FactorKind",
    "FactorType",
    "LegSpec",
    "TestConfig",
    "compile_hypothesis",
    "dsl_hypothesis_id",
    "mean_reversion_zscore",
    "momentum",
    "realized_vol",
    "render_statement",
    "rendered_factor_name",
    "run_dsl_experiment",
    "run_dsl_rule",
]

# ---------------------------------------------------------------------------
# 预注册标签与参数边界（commit 先于运行；变化 = 新假设 id = 新实验）
# ---------------------------------------------------------------------------

#: AI 假设轮的预注册版本（进入 hypothesis_id 绑定；与 Phase 2 模板轮
#: 的 ``hypothesis.STUDY_PREREG`` 区分——两轮假设空间互不相交）
AI_PREREG_VERSION = "r7-c-line-ai-prereg-v1"

#: 检验配置只能回读本标签（AI 自定窗口/折/判据不在 DSL 内）
PREREG_LABELS = (AI_PREREG_VERSION,)

#: 因子窗口边界（自然日历无关，按可用收盘数计）
WINDOW_BOUNDS: Mapping[str, tuple[int, int]] = {
    "momentum": (5, 60),
    "mean_reversion": (2, 30),
    "vol": (5, 60),
}

#: 阈值边界（因子量纲：动量≈比率、z-score≈标准差倍数、波动≈年化）
THRESHOLD_BOUNDS: Mapping[str, tuple[float, float]] = {
    "momentum": (-0.50, 0.50),
    "mean_reversion": (-3.0, 3.0),
    "vol": (0.05, 2.00),
}

#: 组合腿权重边界（编译时按权重和归一，量纲无自由度）
COMBO_LEG_WEIGHT_BOUNDS = (0.05, 2.00)
#: 组合得分阈值边界（得分 = Σ(wᵢ·fᵢ)/Σwᵢ ∈ 腿因子值域的有界组合）
COMBO_THRESHOLD_BOUNDS = (-20.0, 20.0)
COMBO_LEG_MIN, COMBO_LEG_MAX = 2, 3

#: 闭集算子——持有条件只有两种形态
OPERATOR_SYMBOLS = {"gt": ">", "lte": "<="}

FACTOR_TYPE_LABELS: Mapping[str, str] = {
    "momentum": "动量(∏(1+r)−1",
    "mean_reversion": "均值回复 z-score(取负",
    "vol": "年化实现波动",
}
FACTOR_KIND_LABELS = FACTOR_TYPE_LABELS  # 组合腿复用同一词表


# ---------------------------------------------------------------------------
# 因子公式族（参数化窗口的纯函数；与 factor_library 同一口径）
# ---------------------------------------------------------------------------

def _validated(returns: Sequence[float]) -> list[float]:
    values = [float(x) for x in returns]
    for x in values:
        if not math.isfinite(x):
            raise ValueError(f"daily returns must all be finite, got {x!r}")
    return values


def _sample_std(window: Sequence[float]) -> float:
    n = len(window)
    mean = sum(window) / n
    var = sum((x - mean) ** 2 for x in window) / (n - 1)
    return math.sqrt(var)


def momentum(daily_returns: Sequence[float], window: int) -> float | None:
    """∏(1+r)−1 over the last ``window`` returns; 任一 r ≤ −1 或样本
    不足 → None（缺数据不是零）。"""
    values = _validated(daily_returns)
    if len(values) < window:
        return None
    gross = 1.0
    for r in values[-window:]:
        if r <= -1.0:
            return None
        gross *= 1.0 + r
    return gross - 1.0


def mean_reversion_zscore(daily_returns: Sequence[float],
                          window: int) -> float | None:
    """−(最新收益 − 窗口均值)/窗口样本标准差（ddof=1）；std=0 或样本
    不足 → None。正值 = 最新跑输（预期回补）。"""
    values = _validated(daily_returns)
    if len(values) < window:
        return None
    tail = values[-window:]
    mean = sum(tail) / window
    std = _sample_std(tail)
    if std == 0.0:
        return None
    return -((tail[-1] - mean) / std)


def realized_vol(daily_returns: Sequence[float], window: int) -> float | None:
    """最近 ``window`` 个日收益的样本标准差 × √252（年化）；std=0 →
    0.0（定义值）；样本不足 → None。"""
    values = _validated(daily_returns)
    if len(values) < window:
        return None
    return _sample_std(values[-window:]) * math.sqrt(ANNUALIZATION_DAYS)


_FACTOR_FNS: Mapping[str, Callable[[Sequence[float], int], float | None]] = {
    "momentum": momentum,
    "mean_reversion": mean_reversion_zscore,
    "vol": realized_vol,
}


# ---------------------------------------------------------------------------
# DSL schema（pydantic 闭集：extra=forbid + 词表 + 有界参数）
# ---------------------------------------------------------------------------

class _Closed(BaseModel):
    """Same closed-world style as business.providers (frozen, forbid)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class FactorKind(StrEnum):
    """组合腿的因子种类（不含 combo——腿不可再嵌套组合）。"""

    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    VOL = "vol"


class FactorType(StrEnum):
    """假设的因子类型闭集。"""

    MOMENTUM = "momentum"
    MEAN_REVERSION = "mean_reversion"
    VOL = "vol"
    COMBO = "combo"


class TestConfig(_Closed):
    """检验配置：只能回读本轮预注册标签。窗口/折/判据/成本压力/本金
    是代码常量（Phase 2 validate.py 预注册），AI 无任何自由度——试图
    携带其它检验配置 = 不在 DSL 内 = 解析侧拒绝。"""

    study_prereg: str

    @field_validator("study_prereg")
    @classmethod
    def _prereg_is_this_round(cls, v: str) -> str:
        if v not in PREREG_LABELS:
            raise ValueError(
                f"test_config.study_prereg must be exactly {PREREG_LABELS[0]!r}"
                f" (custom test configs are outside the DSL), got {v[:60]!r}")
        return v


def _finite_number(field: str, v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(
            f"{field} must be a finite number, got {type(v).__name__}")
    value = float(v)
    if not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return value


def _window_int(field: str, v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{field} must be an int, got {type(v).__name__}")
    return v


def _check_param_bounds(kind: str, window: Any, threshold: Any) -> tuple[int, float]:
    lo_w, hi_w = WINDOW_BOUNDS[kind]
    win = _window_int(f"{kind} window", window)
    if not lo_w <= win <= hi_w:
        raise ValueError(
            f"{kind} window must be in [{lo_w}, {hi_w}], got {win}")
    lo_t, hi_t = THRESHOLD_BOUNDS[kind]
    thr = _finite_number(f"{kind} threshold", threshold)
    if not lo_t <= thr <= hi_t:
        raise ValueError(
            f"{kind} threshold must be in [{lo_t}, {hi_t}], got {thr}")
    return win, thr


class LegSpec(_Closed):
    """组合腿：一种非组合因子 + 自身参数 + 权重。"""

    factor_kind: FactorKind
    window: Any
    threshold: Any
    operator: str
    weight: Any

    @model_validator(mode="after")
    def _bounds(self) -> "LegSpec":
        if self.operator not in OPERATOR_SYMBOLS:
            raise ValueError(
                f"operator must be one of {sorted(OPERATOR_SYMBOLS)}, "
                f"got {self.operator!r}")
        _check_param_bounds(self.factor_kind.value, self.window,
                            self.threshold)
        lo, hi = COMBO_LEG_WEIGHT_BOUNDS
        w = _finite_number("leg weight", self.weight)
        if not lo <= w <= hi:
            raise ValueError(
                f"leg weight must be in [{lo}, {hi}], got {w}")
        return self


_NAME_PATTERN = r"^[A-Za-z0-9_\-]{1,64}$"
_SYMBOL_PATTERN = r"^[A-Z0-9.\-]{1,12}$"


def _no_control_chars(v: str) -> str:
    for ch in v:
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            raise ValueError(
                "control characters are outside the DSL (rejected, not "
                "cleaned)")
    return v


class DslHypothesis(_Closed):
    """一个受控研究 DSL 假设——AI 输出的唯一合法形态。

    闭集词表 + 有界参数 + ``extra="forbid"``：任何 schema 外的字段
    （更不用说可执行代码字段）都让校验失败 → 解析侧 fail-closed。
    """

    hypothesis_name: str = Field(pattern=_NAME_PATTERN)
    factor_type: FactorType
    window: Any = None                # 非 combo 必填；combo 必须 None
    threshold: Any
    operator: str
    symbol: str = Field(pattern=_SYMBOL_PATTERN)
    legs: tuple[LegSpec, ...] = ()
    test_config: TestConfig
    rationale: str

    @field_validator("operator")
    @classmethod
    def _operator_closed(cls, v: str) -> str:
        if v not in OPERATOR_SYMBOLS:
            raise ValueError(
                f"operator must be one of {sorted(OPERATOR_SYMBOLS)}, "
                f"got {v!r}")
        return v

    @field_validator("rationale")
    @classmethod
    def _rationale_bounded(cls, v: str) -> str:
        _no_control_chars(v)
        text = v.strip()
        if not 1 <= len(text) <= 500:
            raise ValueError(
                f"rationale must be 1..500 chars (got {len(text)}) — "
                "state the testable reasoning compactly")
        return text

    @model_validator(mode="after")
    def _type_specific_params(self) -> "DslHypothesis":
        if self.factor_type is FactorType.COMBO:
            if self.window is not None:
                raise ValueError(
                    "combo hypotheses take no top-level window (legs carry "
                    "their own windows); window must be null")
            if not COMBO_LEG_MIN <= len(self.legs) <= COMBO_LEG_MAX:
                raise ValueError(
                    f"combo requires {COMBO_LEG_MIN}..{COMBO_LEG_MAX} legs, "
                    f"got {len(self.legs)}")
            thr = _finite_number("combo threshold", self.threshold)
            lo, hi = COMBO_THRESHOLD_BOUNDS
            if not lo <= thr <= hi:
                raise ValueError(
                    f"combo threshold must be in [{lo}, {hi}] "
                    "(weight-normalized score scale), got {thr}")
        else:
            if self.legs:
                raise ValueError(
                    "legs are only valid on factor_type=combo (must be [] "
                    "otherwise)")
            _check_param_bounds(self.factor_type.value, self.window,
                                self.threshold)
        return self


# ---------------------------------------------------------------------------
# 编译：DSL 假设 → 可回测规则（解释执行，无字符串求值）
# ---------------------------------------------------------------------------

def rendered_factor_name(hyp: DslHypothesis) -> str:
    """Deterministic bounded-length factor name bound to the rule
    content (hypothesis_name 仅供人读，不进 id 绑定)."""
    content = {
        "factor_type": str(hyp.factor_type.value),
        "window": hyp.window,
        "threshold": hyp.threshold,
        "operator": hyp.operator,
        "legs": [
            {"factor_kind": str(leg.factor_kind.value), "window": leg.window,
             "threshold": leg.threshold, "operator": leg.operator,
             "weight": leg.weight}
            for leg in hyp.legs
        ],
        "test_config": {"study_prereg": hyp.test_config.study_prereg},
    }
    return f"ai_{hyp.factor_type.value}_{canonical_digest(content)[:12]}"


def _leg_description(leg: LegSpec) -> str:
    op = OPERATOR_SYMBOLS[leg.operator]
    label = FACTOR_KIND_LABELS[str(leg.factor_kind.value)]
    return f"{label}, {leg.window}d) {op} {leg.threshold} (w={leg.weight})"


def render_rule_clause(hyp: DslHypothesis) -> str:
    """Name-free deterministic rule sentence — THE id-binding content.

    ``hypothesis_name`` 是 AI 起的人读标签，绝不进入 id 绑定：同一
    规则换名重提必须得到同一 hypothesis_id（否则重命名即可绕过全部
    去重层）。展示用完整句子见 ``render_statement``。"""
    op = OPERATOR_SYMBOLS[hyp.operator]
    if hyp.factor_type is FactorType.COMBO:
        legs = "；腿: " + " + ".join(_leg_description(l) for l in hyp.legs)
        rule = (f"组合得分 Σ(wᵢ·fᵢ)/Σwᵢ {op} {hyp.threshold} 时持有"
                f"（{len(hyp.legs)} 腿加权归一）{legs}")
    else:
        label = FACTOR_TYPE_LABELS[str(hyp.factor_type.value)]
        rule = f"{label}, {hyp.window}d) {op} {hyp.threshold} 时持有"
    return (f"{hyp.symbol} {rule}，否则现金；检验=预注册等基 WF（R3 分段"
            f"，3 折+最终 OOS），成本压力 x1/x2/x3")


def render_statement(hyp: DslHypothesis, factor_name: str) -> str:
    """Display sentence (carries the human label; NOT id-bound — the id
    binds only ``render_rule_clause`` + factor_name + symbol)."""
    return (f"AI 假设 [{hyp.hypothesis_name}/{factor_name}]: "
            + render_rule_clause(hyp))


def dsl_hypothesis_id(hyp: DslHypothesis) -> str:
    """Content hash over NAME-FREE testable content: the rendered factor
    name (binds the full rule content) + symbol + rule clause. Same rule
    re-proposed under a renamed label → same id → refused as duplicate
    (a re-test must change parameters, not the label)."""
    return hypothesis_id_for(rendered_factor_name(hyp), hyp.symbol,
                             render_rule_clause(hyp),
                             study_prereg=AI_PREREG_VERSION)


@dataclasses.dataclass(frozen=True)
class CompiledRule:
    """One compiled DSL hypothesis: an interpreter closure + metadata.

    ``should_hold`` 是全函数：因子值 ``None`` → False（现金，缺数据
    不猜）；分数按腿权重和归一（组合无自由量纲）。"""

    hypothesis: DslHypothesis
    factor_name: str
    statement: str
    warmup_closes: int
    should_hold: Callable[[Sequence[float]], bool]
    description: str


def compile_hypothesis(hyp: DslHypothesis) -> CompiledRule:
    """DSL 假设 → 规则闭包。所有边界已在 schema 校验（解析侧），
    这里只做确定性解释——不可能出现字符串求值路径。"""
    op_fn = {"gt": lambda s, t: s > t,
             "lte": lambda s, t: s <= t}[hyp.operator]
    threshold = float(hyp.threshold)

    if hyp.factor_type is FactorType.COMBO:
        legs = hyp.legs
        total_w = math.fsum(float(l.weight) for l in legs)
        windows = [int(l.window) for l in legs]

        def score(returns: Sequence[float]) -> float | None:
            values = [_FACTOR_FNS[str(l.factor_kind.value)](returns,
                                                            int(l.window))
                      for l in legs]
            if any(v is None for v in values):
                return None                      # 任一腿缺数据 → 不猜
            return math.fsum(float(l.weight) * float(v)
                             for l, v in zip(legs, values)) / total_w

        warmup = max(windows) + 1
        desc = ("combo(" + " + ".join(_leg_description(l)
                                      for l in legs) + ")")
    else:
        fn = _FACTOR_FNS[str(hyp.factor_type.value)]
        window = int(hyp.window)                 # type: ignore[arg-type]

        def score(returns: Sequence[float]) -> float | None:
            return fn(returns, window)

        warmup = window + 1
        desc = (f"{hyp.factor_type.value}(window={window}) "
                f"{hyp.operator} {threshold}")

    factor_name = rendered_factor_name(hyp)

    def should_hold(returns: Sequence[float]) -> bool:
        value = score(returns)
        return value is not None and op_fn(value, threshold)

    return CompiledRule(
        hypothesis=hyp, factor_name=factor_name,
        statement=render_statement(hyp, factor_name),
        warmup_closes=warmup, should_hold=should_hold, description=desc)


# ---------------------------------------------------------------------------
# 驱动器（与 validate.run_factor_rule 同一状态机形状，B2 模式）
# ---------------------------------------------------------------------------

def run_dsl_rule(eng: BacktestEngine, *, symbol: str, rule: CompiledRule,
                 record: CurveRecorder) -> dict[str, object]:
    """Candidate arm: compiled-rule all-in/cash switch on ``symbol``.

    决策状态（decided_hold）只在翻转时下单——PIT 收盘经
    ``available_closes`` 读取（决策只用已可用收盘，成交在下一 stamp
    开盘）；仓位规模用 ``max_affordable_qty``（同一 SIZING_BUFFER/
    成本口径）；曲线逐 stamp 同步记录（先记录后归档）。"""
    decided_hold: bool | None = None
    decisions = 0
    for ts in eng.timeline:
        eng.run_to(ts)
        closes = [float(b.close) for b in eng.available_closes(symbol, ts)]
        if len(closes) < rule.warmup_closes:
            record.stamp(ts)
            continue
        returns = [b / a - 1.0 for a, b in zip(closes, closes[1:])]
        target = rule.should_hold(returns)
        held = eng.account.positions.get(symbol, Decimal("0")) > 0
        entry = decided_hold is None or target != decided_hold
        marks = eng.mark_prices(ts)
        price = marks.get(symbol)
        if entry and target and not held and price is not None:
            qty = max_affordable_qty(eng.account.cash_available, price,
                                     eng.cost)
            if qty > 0:
                eng.submit(decision_at=ts, symbol=symbol, side="buy",
                           qty=Decimal(qty))
                decisions += 1
        elif entry and not target and held:
            held_qty = eng.account.positions.get(symbol, Decimal("0"))
            if held_qty > 0:
                eng.submit(decision_at=ts, symbol=symbol, side="sell",
                           qty=held_qty)
                decisions += 1
        decided_hold = target
        record.stamp(ts)
    eng.run_to_end()
    record.stamp(eng.timeline[-1])
    return {"decisions": decisions,
            "rejects": sum(1 for e in eng.events if e.kind == "REJECT"),
            "held_at_end": decided_hold is True}


# ---------------------------------------------------------------------------
# 等基独立实验（镜像 validate.run_hypothesis_experiment；验证层只读）
# ---------------------------------------------------------------------------

def _day_start(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)


def _day_end(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, 23, 59,
                       tzinfo=dt.timezone.utc)


def _bars_between(bars: Mapping[str, Sequence], start: dt.datetime,
                  end: dt.datetime) -> dict[str, list]:
    return {s: [b for b in v if start <= b.ts_event_utc <= end]
            for s, v in bars.items()}


def _engine_for(bars: Mapping[str, Sequence], cost, ds_hash: str,
                code_sha: str, initial_cash: Decimal) -> BacktestEngine:
    eng = BacktestEngine(bars=bars, initial_cash=initial_cash, seed=0,
                         dataset_hash=ds_hash, code_hash=code_sha)
    eng.cost = cost
    return eng


def _score_segment(label: str, start: dt.date, end: dt.date, arm: str,
                   stamps, eng: BacktestEngine, initial_cash: Decimal,
                   ) -> SegmentScore:
    """R3 scoring: period-start base, segment-scoped deltas, contiguous
    within-segment log returns only（与 validate._score_segment 同法）。"""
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
    if len(rets) >= MIN_RETURNS_REQUIRED:      # 预注册常量与 validate 同源
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std > 0:
            pooled["sharpe"] = round(mean / std * math.sqrt(252.0), 4)
        pooled["return"] = round(math.exp(sum(rets)) - 1.0, 6)
    return pooled


def run_dsl_experiment(
    hyp: DslHypothesis, *, snapshot_dir: Path, repo_root: Path,
    output_dir: Path,
    provenance: Mapping[str, str] | None = None,
    window_start: dt.date = RESEARCH_WINDOW_START,
    window_end: dt.date = RESEARCH_WINDOW_END,
    folds: Sequence[tuple[str, dt.date, dt.date]] = WF_FOLDS,
    final_oos_start: dt.date = FINAL_OOS_START,
    stress_factors: Sequence[int] = STRESS_FACTORS,
    initial_cash: Decimal = INITIAL_CASH,
) -> ExperimentOutcome:
    """One DSL hypothesis → equal-basis WF experiment → three-valued
    verdict（同一预注册判据；全窗口结果结构性隔离，不进判定）。"""
    rule = compile_hypothesis(hyp)
    contract = build_basis_contract(
        snapshot_dir=Path(snapshot_dir), repo=Path(repo_root),
        window_start=window_start, window_end=window_end,
        initial_cash=initial_cash)
    ds_hash, code_sha = contract["dataset_hash"], contract["code_sha"]
    bundle = load_historical_snapshot(Path(snapshot_dir))
    baseline_symbols = tuple(sorted(bundle.bars))
    w0, w1 = _day_start(window_start), _day_end(window_end)
    window_bars = _bars_between(dict(bundle.bars), w0, w1)
    level_costs = {f: (DEFAULT_COST if f == 1
                       else stressed_cost(DEFAULT_COST, f))
                   for f in stress_factors}

    segments_by_level: dict[int, list[SegmentScore]] = {}
    for level in stress_factors:
        scored: list[SegmentScore] = []
        for label, train_end, test_end in folds:
            scored.append(_run_segment(rule, hyp.symbol, window_bars, w0,
                                       _day_end(test_end), label, train_end,
                                       level_costs[level], ds_hash, code_sha,
                                       initial_cash))
        scored.append(_run_segment(rule, hyp.symbol, window_bars, w0, w1,
                                   "FINAL_OOS", final_oos_start,
                                   level_costs[level], ds_hash, code_sha,
                                   initial_cash))
        segments_by_level[level] = scored

    fw_candidate = {
        f"x{level}": _run_full_window(rule, hyp.symbol, window_bars,
                                      level_costs[level], ds_hash, code_sha,
                                      initial_cash)
        for level in stress_factors}
    fw_baseline = {
        f"x{level}": _run_baseline(window_bars, baseline_symbols,
                                   level_costs[level], ds_hash, code_sha,
                                   initial_cash)
        for level in stress_factors}

    recorded = [s.dataset_hash
                for segs in segments_by_level.values() for s in segs]
    assert_equal_basis_hashes(contract, recorded)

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
        hypothesis_id=dsl_hypothesis_id(hyp), factor_name=rule.factor_name,
        symbol=hyp.symbol, statement=rule.statement, verdict=verdict,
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
        },
        baseline_b1_full_window=fw_baseline,
        evidence_path=str(Path(output_dir) / "evidence"
                          / f"{dsl_hypothesis_id(hyp)}.json"))

    evidence_dir = Path(output_dir) / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / f"{dsl_hypothesis_id(hyp)}.json").write_text(
        json.dumps(
            _evidence_dict(hyp, rule, outcome, segments_by_level, provenance),
            indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    return outcome


def _run_segment(rule: CompiledRule, symbol: str,
                 window_bars: Mapping[str, Sequence], run_start: dt.datetime,
                 run_end: dt.datetime, label: str, score_from: dt.date,
                 cost, ds_hash: str, code_sha: str, initial_cash: Decimal,
                 ) -> SegmentScore:
    bars = _bars_between(window_bars, run_start, run_end)
    eng = _engine_for(bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    run_dsl_rule(eng, symbol=symbol, rule=rule, record=rec)
    return _score_segment(label, score_from, run_end.date(), "candidate",
                          rec.stamps, eng, initial_cash)


def _run_full_window(rule: CompiledRule, symbol: str,
                     window_bars: Mapping[str, Sequence], cost, ds_hash: str,
                     code_sha: str,
                     initial_cash: Decimal) -> Mapping[str, object]:
    eng = _engine_for(window_bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    run_dsl_rule(eng, symbol=symbol, rule=rule, record=rec)
    return curve_metrics(rec.stamps, initial_cash=initial_cash, eng=eng,
                         sessions=len(rec.stamps))


def _run_baseline(window_bars: Mapping[str, Sequence],
                  symbols: Sequence[str], cost, ds_hash: str, code_sha: str,
                  initial_cash: Decimal) -> Mapping[str, object]:
    eng = _engine_for(window_bars, cost, ds_hash, code_sha, initial_cash)
    rec = CurveRecorder(eng)
    run_buy_hold(eng, symbols=symbols, record=rec)
    return curve_metrics(rec.stamps, initial_cash=initial_cash, eng=eng,
                         sessions=len(rec.stamps))


def _evidence_dict(hyp: DslHypothesis, rule: CompiledRule,
                   outcome: ExperimentOutcome,
                   segments_by_level: Mapping[int, list[SegmentScore]],
                   provenance: Mapping[str, str] | None,
                   ) -> dict[str, Any]:
    return {
        "conclusion_label": CONCLUSION_LABEL,
        "honesty_note": "历史实验 ≠ 策略有效性（UNVERIFIED，直至前向窗口）",
        "origin": "AI_GENERATED_DSL — 假设由 LLM 经 DeepSeek 网关提出，"
                  "落在受控研究 DSL 内由本模块解释执行；DSL 外输出在解析"
                  "侧 fail-closed；无任何 AI 代码被执行",
        "ai_provenance": dict(provenance) if provenance else {},
        "hypothesis_id": outcome.hypothesis_id,
        "dsl": {
            "hypothesis_name": hyp.hypothesis_name,
            "factor_type": str(hyp.factor_type.value),
            "window": hyp.window,
            "threshold": hyp.threshold,
            "operator": hyp.operator,
            "symbol": hyp.symbol,
            "legs": [dict(factor_kind=str(l.factor_kind.value),
                          window=l.window, threshold=l.threshold,
                          operator=l.operator, weight=l.weight)
                     for l in hyp.legs],
            "test_config": {"study_prereg": hyp.test_config.study_prereg},
            "rationale": hyp.rationale,
            "factor_name": rule.factor_name,
            "compiled_description": rule.description,
            "warmup_closes": rule.warmup_closes,
        },
        "statement": outcome.statement,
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
            "DSL 参数有界、一次运行无参数搜索；WF 分段仅计分，不选参",
            "AI 假设 ∈ 受控研究 DSL；独立验证层（validate.py/basis_contract)"
            "未被假设生成侧修改",
        ],
    }
