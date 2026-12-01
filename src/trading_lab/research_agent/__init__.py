"""R7 C线 — AI 自主研究闭环（C线独占模块，见 docs/plans/R7_research_agent_design.md）.

Phase 1 骨架：预注册确定性因子库（纯函数）+ append-only 实验
登记簿。Phase 2（本轮）：确定性假设枚举（无 LLM——LLM 通道是
Phase 3，经 DeepSeek 网关，另行审批）+ 等基契约独立 WF 验证 +
假设生命周期账本（HYPOTHESIZED → VALIDATED/ARCHIVED）。

诚实性：本包产出的任何判定（PASS/FAIL/INCONCLUSIVE）都是 HIST-EXP
层的历史实验结论 ≠ 策略有效性（UNVERIFIED，直至前向窗口）；
全窗口结果仅以 FULL_WINDOW_DEVELOPMENT 标注，不参与判定。
"""

from trading_lab.research_agent.experiment_registry import (
    ARCHIVED,
    GENESIS,
    HYPOTHESIZED,
    HYPOTHESIS_STATUSES,
    VALIDATED,
    VERDICTS,
    ExperimentRecord,
    ExperimentRegistry,
    HypothesisLedger,
    HypothesisRecord,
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
from trading_lab.research_agent.hypothesis import (
    MAX_TRIALS_PER_ROUND,
    STATEMENT_TEMPLATES,
    STUDY_PREREG,
    HypothesisSpec,
    enumerate_unverified,
    hypothesis_id_for,
    register_hypotheses,
)

__all__ = [
    "ARCHIVED",
    "FACTOR_LIBRARY",
    "GENESIS",
    "HYPOTHESIZED",
    "HYPOTHESIS_STATUSES",
    "HypothesisLedger",
    "HypothesisRecord",
    "HypothesisSpec",
    "MAX_TRIALS_PER_ROUND",
    "FactorSpec",
    "STATEMENT_TEMPLATES",
    "STUDY_PREREG",
    "VERDICTS",
    "VALIDATED",
    "ExperimentRecord",
    "ExperimentRegistry",
    "RegistryIntegrityError",
    "compute_factor",
    "enumerate_unverified",
    "hypothesis_id_for",
    "list_factors",
    "mean_reversion_zscore_5d",
    "momentum_20d",
    "realized_vol_20d",
    "register_hypotheses",
]
