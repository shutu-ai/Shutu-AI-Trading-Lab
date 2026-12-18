"""R7 C线 Phase 1 — 预注册确定性因子库（纯函数）.

设计权威：``docs/plans/R7_research_agent_design.md`` §3 S2。

纪律（先声明后执行）：
- 因子公式只能经人工评审的 git PR 追加——预注册 = commit 先于实验。
  本 Phase 1 恰好预注册 3 个因子：20d 动量、5d 均值回复 z-score、
  20d 实现波动；任何新增都是对 ``FACTOR_LIBRARY`` 的扩张，必须过 PR。
- 纯函数：只依赖 stdlib ``math``，不导入任何 trading_lab 平面；同一
  输入永远得到同一输出（无时钟/随机数/模块状态）；绝不修改输入序列。
- 诚实失败语义：样本不足 → ``None``（缺数据不是零）；数学无定义
  （std=0 的 z-score、累计毛收益 ≤ 0 的动量）→ ``None``；实现波动
  std=0 → ``0.0``（定义值）。非有限输入（NaN/inf）→ ``ValueError``
  （边界校验，快速失败）。
- 符号约定（预注册）：``mean_reversion_zscore_5d`` 取负——正值表示
  最新收益跑输窗口均值（均值回复假设下预期回补）。

历史实验 ≠ 策略有效性：本库输出的是因子值，不是交易信号，更不是
盈利证据（UNVERIFIED，直至前向窗口）。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

__all__ = [
    "ANNUALIZATION_DAYS",
    "FACTOR_LIBRARY",
    "FactorSpec",
    "MR_WINDOW",
    "MOMENTUM_WINDOW",
    "REGIME_TAUS",
    "VOL_WINDOW",
    "compute_factor",
    "gated_momentum",
    "list_factors",
    "mean_reversion_zscore_5d",
    "momentum_20d",
    "realized_vol_20d",
    "xasset_momentum_20d",
]

MOMENTUM_WINDOW = 20
MR_WINDOW = 5
VOL_WINDOW = 20
ANNUALIZATION_DAYS = 252.0


def _validated(daily_returns: Sequence[float]) -> list[float]:
    """Copy the input (never mutate it) and reject non-finite values."""
    values = [float(x) for x in daily_returns]
    for x in values:
        if not math.isfinite(x):
            raise ValueError(
                f"daily returns must all be finite, got {x!r}")
    return values


def _sample_std(window: Sequence[float]) -> float:
    """Sample standard deviation (ddof=1) — the repo-wide convention
    (business.research uses the same denominator)."""
    n = len(window)
    mean = sum(window) / n
    var = sum((x - mean) ** 2 for x in window) / (n - 1)
    return math.sqrt(var)


def momentum_20d(daily_returns: Sequence[float]) -> float | None:
    """20d 动量：最近 20 个日收益的累积毛收益 − 1（∏(1+rᵢ) − 1）。

    任一 rᵢ ≤ −1 使毛收益无意义 → None；样本不足 → None。
    """
    values = _validated(daily_returns)
    if len(values) < MOMENTUM_WINDOW:
        return None
    gross = 1.0
    for r in values[-MOMENTUM_WINDOW:]:
        if r <= -1.0:
            return None
        gross *= 1.0 + r
    return gross - 1.0


def mean_reversion_zscore_5d(daily_returns: Sequence[float]) -> float | None:
    """5d 均值回复 z-score：−(最新收益 − 窗口均值)/窗口样本标准差。

    正值 = 最新一天跑输（预期回补）；std=0（无离散度）时 z-score
    无定义 → None；样本不足 → None。
    """
    values = _validated(daily_returns)
    if len(values) < MR_WINDOW:
        return None
    window = values[-MR_WINDOW:]
    mean = sum(window) / MR_WINDOW
    std = _sample_std(window)
    if std == 0.0:
        return None
    return -((window[-1] - mean) / std)


def realized_vol_20d(daily_returns: Sequence[float]) -> float | None:
    """20d 实现波动：最近 20 个日收益的样本标准差 × √252（年化）。

    恒定收益 → 0.0（定义值）；样本不足 → None。与
    ``business.research._spy_trailing_vol`` 同一口径（ddof=1, √252）。
    """
    values = _validated(daily_returns)
    if len(values) < VOL_WINDOW:
        return None
    return _sample_std(values[-VOL_WINDOW:]) * math.sqrt(ANNUALIZATION_DAYS)


#: prereg v2（2026-12-13 指令 §4）：市场状态门控动量的三个预注册 τ 档
REGIME_TAUS = (0.20, 0.25, 0.30)


def gated_momentum(tau: float) -> Callable[[Sequence[float]], float | None]:
    """市场状态门控动量（复合因子）：仅当同一收益流的 20d 年化实现波动
    ≤ ``tau`` 时返回 momentum_20d 值，否则 ``None``（缺信号 = 持有判定
    为假，走既有 hold-positive 规则路径，无需新管线）。

    门控在因子值内部完成，两路子因子取自同一收益流（同一 PIT 序列），
    不引入第二价格源；样本不足或任一路子因子无定义 → ``None``。
    """
    def fn(daily_returns: Sequence[float]) -> float | None:
        mom = momentum_20d(daily_returns)
        if mom is None:
            return None
        vol = realized_vol_20d(daily_returns)
        if vol is None or vol > tau:
            return None
        return mom
    return fn


def xasset_momentum_20d(daily_returns: Sequence[float]) -> float | None:
    """跨资产确认因子：本标的侧的 20d 动量（配对标的侧由规则层在
    同一引擎同一时点上读取，见 ``validate.FactorRule.other_symbol``）。

    本函数只依赖本标的收益流；确认语义 = 双侧动量同时 > 0。
    """
    return momentum_20d(daily_returns)


@dataclass(frozen=True)
class FactorSpec:
    """One preregistered factor: pure function + preregistered window."""

    name: str
    fn: Callable[[Sequence[float]], float | None]
    window: int
    description: str
    preregistered: bool = True


FACTOR_LIBRARY: Mapping[str, FactorSpec] = {
    "momentum_20d": FactorSpec(
        name="momentum_20d",
        fn=momentum_20d,
        window=MOMENTUM_WINDOW,
        description="cumulative gross return of the last 20 daily "
                    "returns minus 1 (∏(1+r)−1)",
    ),
    "mean_reversion_zscore_5d": FactorSpec(
        name="mean_reversion_zscore_5d",
        fn=mean_reversion_zscore_5d,
        window=MR_WINDOW,
        description="negative z-score of the latest return vs the "
                    "5-day window (positive = underperformance, "
                    "expected rebound)",
    ),
    "realized_vol_20d": FactorSpec(
        name="realized_vol_20d",
        fn=realized_vol_20d,
        window=VOL_WINDOW,
        description="annualized (×√252) sample std of the last 20 "
                    "daily returns",
    ),
    # -- prereg v2（2026-12-13 指令 §4）新机制家族 -------------------------
    "regime_gate_mom20_tau020": FactorSpec(
        name="regime_gate_mom20_tau020",
        fn=gated_momentum(REGIME_TAUS[0]), window=VOL_WINDOW,
        description="momentum_20d only while 20d annualized vol <= 0.20 "
                    "(regime gate inside the factor value)",
    ),
    "regime_gate_mom20_tau025": FactorSpec(
        name="regime_gate_mom20_tau025",
        fn=gated_momentum(REGIME_TAUS[1]), window=VOL_WINDOW,
        description="momentum_20d only while 20d annualized vol <= 0.25 "
                    "(regime gate inside the factor value)",
    ),
    "regime_gate_mom20_tau030": FactorSpec(
        name="regime_gate_mom20_tau030",
        fn=gated_momentum(REGIME_TAUS[2]), window=VOL_WINDOW,
        description="momentum_20d only while 20d annualized vol <= 0.30 "
                    "(regime gate inside the factor value)",
    ),
    "xasset_mom20": FactorSpec(
        name="xasset_mom20",
        fn=xasset_momentum_20d, window=MOMENTUM_WINDOW,
        description="own momentum_20d; the rule layer additionally "
                    "requires the fixed pair partner's momentum_20d > 0 "
                    "at the same stamp (pair-confirm semantics)",
    ),
}


def list_factors() -> tuple[str, ...]:
    """The preregistered factor names, in registration order."""
    return tuple(FACTOR_LIBRARY)


def compute_factor(name: str,
                   daily_returns: Sequence[float]) -> float | None:
    """Dispatch by preregistered name; unknown names are a KeyError."""
    return FACTOR_LIBRARY[name].fn(daily_returns)
