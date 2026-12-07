# R10 G0–G4 统一实验协议 v2(研究线)

> Status: DRAFT v2 — 2026-12-07。数据接口见 `src/trading_lab/validation/protocol_r10.py`(frozen dataclasses)。前置版本纪律沿用 `validation/protocol.py`(协议哈希冻结、阈值先声明后执行、NOT_SETTABLE 驱动 INCONCLUSIVE)。

## 1. 五组公平对照(T0-R1 P0-A 统一定义)

| 组 | 数据组成 | 可用时间规则 |
|---|---|---|
| G0 | 日线基准 | 日线 vendor 可用时间 |
| G1 | 日线 + 实时分钟/聚合 bar | bar 分钟收盘准入(`bars_r10` 语义) |
| G2 | 日线 + 多源结构化事件(MarketEvent) | 事件 `actual_available_at`(PIT 硬边界,strict ≤) |
| G3 | 日线 + 实时 bar + 多源事件(**无新增 LLM 分析**) | 逐输入取 min(bar 收盘, 事件 actual_available) |
| G4 | G3 输入 + LLM 结构化综合研判(传输门内) | G3 输入 + `analysis_generated_at ≥ 事件 actual_available` |

- **所有组共享同一条日线基准**(同一历史、同一成交规则、同一成本模型)——组间唯一差异是信息增量。
- **G4 − G3 = LLM 独立增量**(分析层以下输入完全一致)。

## 2. 可用时间与 PIT

- 各组输入一律过 PIT 边界:事件 strict ≤ `actual_available_at`;bar 分钟收盘前不可入历史(P1-D);修订按可见性优先解析(P0-A)。
- 数据集全部入 SnapshotManifest lineage(沿用现有纪律);ALFRED 日粒度不得冒充盘中 PIT。

## 3. 成本与等基

- 离线阶段全部使用模拟预算账本(`intel/sim_budget.py`,行级 OFFLINE_SIMULATION);未来真实阶段统一接全局 `CostLedger`,不另立真实账本。
- 成本压力作为显式维度:G4 报告增量时必须同时报告其模拟成本;零 LLM 预算场景等同 G3。

## 4. 消融与增量判定

- 消融序列:G4→G3(去 LLM)、G4→G1(去多源)、G4→G2(去实时行情)。
- 可容许结果仅三种(INCREMENT / NO_INCREMENT / INCONCLUSIVE);**禁止因功能数量增加而宣称策略有效性提升**;零样本分母报 INCONCLUSIVE 而非 0%。
- 前向窗口要求:真实增量结论需 PENDING_FORWARD_WINDOW 解除后按前向样本判定;离线 sim 结论一律标注 OFFLINE_SIMULATION,不得外推。

## 5. Holdout 与晋升

- Holdout = SEALED:本协议任何字段不引用、不请求 holdout 访问。
- 不自动晋升;任何晋升需独立签批。

## 6. 与现有协议的关系

- M3 现行协议(`configs/evaluation_protocol.yaml` + `validation/protocol.py`)继续约束既有实验身份;本 v2 是 R10 多尺度臂的扩展定义,实验真正注册时并入同一 YAML 注册表并重算协议哈希(新版本 = 新哈希,不静默改阈)。
