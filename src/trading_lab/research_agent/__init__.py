"""R7 C线 — AI 自主研究闭环（C线独占模块，见 docs/plans/R7_research_agent_design.md）.

Phase 1 最小骨架：预注册确定性因子库（纯函数）+ append-only 实验
登记簿。Phase 2 计划组件（hypothesis.py / validate.py / loop.py）
尚不存在——本包当前只包含已交付的骨架。

诚实性：本包产出的任何判定（PASS/FAIL/INCONCLUSIVE）都是 HIST-EXP
层的历史实验结论 ≠ 策略有效性（UNVERIFIED，直至前向窗口）。
"""

from trading_lab.research_agent.experiment_registry import (
    GENESIS,
    VERDICTS,
    ExperimentRecord,
    ExperimentRegistry,
    RegistryIntegrityError,
)
from trading_lab.research_agent.factor_library import (
    FACTOR_LIBRARY,
    FactorSpec,
    compute_factor,
    list_factors,
    mean_reversion_zscore_5d,
    momentum_20d,
    realized_vol_20d,
)

__all__ = [
    "FACTOR_LIBRARY",
    "GENESIS",
    "FactorSpec",
    "VERDICTS",
    "ExperimentRecord",
    "ExperimentRegistry",
    "RegistryIntegrityError",
    "compute_factor",
    "list_factors",
    "mean_reversion_zscore_5d",
    "momentum_20d",
    "realized_vol_20d",
]
