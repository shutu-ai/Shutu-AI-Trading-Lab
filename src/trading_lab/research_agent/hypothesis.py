"""R7 C线 Phase 2 — 研究假设生成（最小、确定性起步）.

设计权威：``docs/plans/R7_research_agent_design.md`` §3 S1；
预注册：``configs/r7_prereg.yaml``（hypothesis_enumeration 段）。

纪律（先声明后执行）：

- **确定性枚举**：本轮假设 = ``factor_library`` 预注册因子 × universe
  符号的全组合 − 登记簿中已存在的组合（任何状态都算已登记）。同一
  输入永远得到同一枚举（无 LLM、无时钟、无随机数）。
- **LLM 参与如实标注**：S1 设计里的 LLM 通道（DeepSeek 网关四道防线）
  是 Phase 3——本轮假设全部来自预注册模板库，无任何 LLM 参与。
- **hypothesis_id 是内容哈希**：canonical digest 绑定（因子、符号、
  假设句子、预注册版本）——假设文本或判据版本变化 → 新 id → 新实验。
- **试验数上限预注册**：每轮 ``MAX_TRIALS_PER_ROUND`` = 12；超出上限
  的组合不运行，如实披露为 deferred（下一轮输入）。
- **登记先于实验**：枚举产出即以 HYPOTHESIFIED 状态追加进
  ``HypothesisLedger``（append-only 哈希链），之后才能被 S3 验证。

诚实性：登记的假设是"待检验命题"，不是发现；VALIDATED 只是 HIST-EXP
层结论（历史实验 ≠ 策略有效性，UNVERIFIED 直至前向窗口）。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence

from trading_lab.research_agent.experiment_registry import (
    HYPOTHESIZED,
    HypothesisLedger,
    HypothesisRecord,
)
from trading_lab.security.canonical import canonical_digest

__all__ = [
    "MAX_TRIALS_PER_ROUND",
    "STATEMENT_TEMPLATES",
    "STUDY_PREREG",
    "STUDY_PREREG_V2",
    "HypothesisSpec",
    "enumerate_unverified",
    "hypothesis_id_for",
    "register_hypotheses",
]

#: 判据/模板的预注册版本标签——变化即新假设 id（commit 先于运行）
STUDY_PREREG = "r7-c-line-prereg-v1"
#: prereg v2（2026-12-13 指令 §4）——仅作用于新机制家族；v1 家族 id 不变
STUDY_PREREG_V2 = "r7-c-line-prereg-v2"

#: 本轮试验数上限（预注册，如实登记；超出者如实披露 deferred）
MAX_TRIALS_PER_ROUND = 12

#: 预注册假设模板库——键与 factor_library 的注册因子一一对应（模板
#: 扩张 = 因子扩张，同走人工评审 PR）。{symbol} 由枚举绑定；跨资产
#: 模板另用 {other}（固定配对标的，枚举解析）。
STATEMENT_TEMPLATES: Mapping[str, str] = {
    "momentum_20d": (
        "{symbol} 20 日动量具有时序预测力：动量(∏(1+r)−1, 20d) > 0 时持有 "
        "{symbol}，否则现金；检验窗口=全样本 WF（R3 分段，3 折+最终 OOS），"
        "成本压力 x1/x2/x3"),
    "mean_reversion_zscore_5d": (
        "{symbol} 5 日均值回复具有时序预测力：z-score(取负, 5d) > 0（最新日"
        "跑输窗口）时持有 {symbol}，否则现金；检验窗口=全样本 WF（R3 分段，"
        "3 折+最终 OOS），成本压力 x1/x2/x3"),
    "realized_vol_20d": (
        "{symbol} 低波动状态具有时序预测力：20d 实现波动(年化) <= 0.25 时"
        "持有 {symbol}，否则现金；检验窗口=全样本 WF（R3 分段，3 折+最终 "
        "OOS），成本压力 x1/x2/x3"),
    # -- prereg v2 新机制家族（市场状态门控 / 跨资产确认）-----------------
    "regime_gate_mom20_tau020": (
        "{symbol} 20 日动量的低波动门控具有时序预测力：20d 实现波动(年化) "
        "<= 0.20 且动量(∏(1+r)−1, 20d) > 0 时持有 {symbol}，否则现金；"
        "检验窗口=全样本 WF（R3 分段，3 折+最终 OOS），成本压力 x1/x2/x3"),
    "regime_gate_mom20_tau025": (
        "{symbol} 20 日动量的低波动门控具有时序预测力：20d 实现波动(年化) "
        "<= 0.25 且动量(∏(1+r)−1, 20d) > 0 时持有 {symbol}，否则现金；"
        "检验窗口=全样本 WF（R3 分段，3 折+最终 OOS），成本压力 x1/x2/x3"),
    "regime_gate_mom20_tau030": (
        "{symbol} 20 日动量的低波动门控具有时序预测力：20d 实现波动(年化) "
        "<= 0.30 且动量(∏(1+r)−1, 20d) > 0 时持有 {symbol}，否则现金；"
        "检验窗口=全样本 WF（R3 分段，3 折+最终 OOS），成本压力 x1/x2/x3"),
    "xasset_mom20": (
        "{symbol} 与其固定配对标的 {other} 的 20 日动量同时为正具有联合时序"
        "预测力：两侧动量(∏(1+r)−1, 20d) 同时 > 0 时持有 {symbol}，否则现金；"
        "配对标的在同一引擎同一时点按 PIT 读取；检验窗口=全样本 WF（R3 分段，"
        "3 折+最终 OOS），成本压力 x1/x2/x3"),
}

#: 固定配对宇宙（R7 登记范围仅 SPY/QQQ；预注册，不随枚举扩展）
PAIR_PARTNER: Mapping[str, str] = {"SPY": "QQQ", "QQQ": "SPY"}

#: 家族级预注册标签：新机制家族用 v2，库家族保持 v1（旧 id 不变）
FACTOR_PREREG: Mapping[str, str] = {
    "regime_gate_mom20_tau020": STUDY_PREREG_V2,
    "regime_gate_mom20_tau025": STUDY_PREREG_V2,
    "regime_gate_mom20_tau030": STUDY_PREREG_V2,
    "xasset_mom20": STUDY_PREREG_V2,
}


@dataclasses.dataclass(frozen=True)
class HypothesisSpec:
    """One enumerated hypothesis, immutable — id binds the full content."""

    hypothesis_id: str
    factor_name: str
    symbol: str
    statement: str
    study_prereg: str


def hypothesis_id_for(factor_name: str, symbol: str, statement: str,
                      study_prereg: str = STUDY_PREREG) -> str:
    """Deterministic content hash (sha256 hex over canonical JSON)."""
    return canonical_digest({
        "factor_name": factor_name,
        "symbol": symbol,
        "statement": statement,
        "study_prereg": study_prereg,
    })


def enumerate_unverified(
    *, symbols: Sequence[str], ledger: HypothesisLedger,
    factor_names: Sequence[str] | None = None,
    trial_cap: int = MAX_TRIALS_PER_ROUND,
) -> tuple[list[HypothesisSpec], int]:
    """Deterministic enumeration of factor × symbol hypotheses that are
    not yet registered (any status counts as registered).

    Returns ``(specs, deferred)``: at most ``trial_cap`` specs in
    deterministic order (factor registration order × sorted symbols) and
    the honestly disclosed count of combinations deferred to later
    rounds. Verification happens through the ledger's own verify-before-
    read — a tampered ledger refuses to serve (never enumerate over an
    unverified history).
    """
    names = tuple(factor_names) if factor_names is not None \
        else _factor_registration_order()
    registered = set(ledger.latest_by_id())
    specs: list[HypothesisSpec] = []
    deferred = 0
    for factor_name in names:                       # registration order
        statement_tpl = STATEMENT_TEMPLATES[factor_name]
        for symbol in sorted(symbols):
            statement = statement_tpl.format(
                symbol=symbol, other=PAIR_PARTNER.get(symbol, ""))
            hid = hypothesis_id_for(
                factor_name, symbol, statement,
                study_prereg=FACTOR_PREREG.get(factor_name, STUDY_PREREG))
            if hid in registered:
                continue
            if len(specs) >= trial_cap:
                deferred += 1
                continue
            specs.append(HypothesisSpec(
                hypothesis_id=hid, factor_name=factor_name, symbol=symbol,
                statement=statement,
                study_prereg=FACTOR_PREREG.get(factor_name, STUDY_PREREG)))
    return specs, deferred


def register_hypotheses(ledger: HypothesisLedger,
                        specs: Sequence[HypothesisSpec],
                        ) -> list[HypothesisRecord]:
    """Append every spec as a HYPOTHESIZED record (registration BEFORE
    any experiment; the ledger enforces verify-before-append and refuses
    duplicate ids)."""
    records: list[HypothesisRecord] = []
    for spec in specs:
        records.append(ledger.append(HypothesisRecord(
            hypothesis_id=spec.hypothesis_id,
            factor_name=spec.factor_name,
            symbol=spec.symbol,
            statement=spec.statement,
            status=HYPOTHESIZED,
        )))
    return records


def _factor_registration_order() -> tuple[str, ...]:
    """Import inside the function keeps hypothesis.py free of any import
    cycle surprise and pins the order to the library's own declaration."""
    from trading_lab.research_agent.factor_library import list_factors
    return list_factors()
