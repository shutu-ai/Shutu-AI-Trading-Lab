# 资金链核实与自主研究改进（2026-12-13 指令）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **状态补记（2026-12-24）**：全部任务（A1–A4 / B1–B3 / C1–C3 / D1）已交付并经 PR #41 合入 main（merge `17e11d6`，2026-12-18）。C3 实际注册 8 试验（cap 12：7 PASS / 1 FAIL）。生产重冻结因夜间 runbook 误报延迟至 12-23 晚间会话（`62bd3fa`）——见 `artifacts/evidence/ops/2026-12-18_night_runbook_false_block/`。

**Goal:** 依据 2026-12-13 指令：核实正式资金管理全链路七项能力（证据或最小修复）、建立 20 条策略 Cash V2 证据替代关系与 R6 候选权重、扩展研究质量维度与新机制家族、备妥 2026-12-14 运营核查。

**Architecture:** 正式链 = DailyWorkflow → ContinuousMockRunner.step → MockExecutionStack（真实 SchemaGate→RiskEngine→OMS→FakeBroker），七个影子账户共用（3 固定 + group_b_ai_fixed / group_b_no_ai / group_c_ai_adaptive / learning_blend）。研究链 = ResearchEngine（PR40 已修复，`research-cash-v2`）。修复复用 PR40 已验证的纪律（决策时现金封顶 + 最后一道透支闸门），不建平行资金模块。

**Tech Stack:** Python 3.11 + pydantic + sqlite（OMS journal）；pytest；Decimal 全程。

**Spec:** 用户指令 2026-12-13（六个部分）；PR40 设计文档 `docs/research/strategy_cash_repair_v2.md`；`configs/r7_prereg.yaml`。

## Global Constraints

- HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE_TRADING=PROHIBITED。
- 不 push、不合并、不改生产学习权重文件 `C:/shutu/state/learning/versions.json`（完成后核对 hash 不变）。
- 不重新初始化任何正式账户 / 历史研究登记 / 学习登记；登记簿只追加，永不改写。
- 不得透支；不得强制产生交易；固定数量订单的严格资金拒绝机制（RiskEngine `INSUFFICIENT_SETTLED_FUNDS`）保持权威不动。
- 本计划所有任务零 LLM 调用（DeepSeek 预算不动）。
- 冻结身份包（backtest/contracts/security/validation）不改一字；`scripts/check_architecture.py` 必须保持 0 违规。
- pytest 用 worktree venv：`.venv/Scripts/python.exe -m pytest`；全量跑后恢复被测试改写的 3 份 M2 证据日志再提交（见 memory）。
- 阈值先声明后执行：本计划声明的全部阈值如下，不得事后放宽——
  - 买腿 sizing 现金封顶：`budget = ledger.cash − MOCK_COMMISSION_PER_FILL (1.00)`，股数 `floor(min(|delta|, budget)/决策价)`（ROUND_DOWN，与现状一致）。
  - 透支闸门：`needed = |shares|×成交价 + 1.00`，`ledger.cash − needed < 0` 即阻断成交。
  - 符号检验沿用 `replay_research_cash.paired_months`：Bonferroni ×20，调整后 p ≤ 0.05 才 FLAG，≥12 个非平局月。
  - 市场状态分段：SPY 滚动 20d 年化波动按研究窗口内三分位切 LOW/MID/HIGH（方法预注册，分位值由窗口数据确定性导出）。
- 新 prereg 版本号 = 新 hypothesis_id；旧 20 条登记与判定永不改写。

## Review Focus

1. **跳空高开成交**：开盘价 > 决策价时，正式链绝不允许静默把账本记成负现金——闸门必须在该笔成交落账（broker/OMS/ledger 任何一处）之前拦截。→ Task A3 测试。
2. **满仓账户下一笔买入**（如 B1 现金≈105.95、单笔约 40 股 SPY）：缩量或拒单必须**带原因记录**，不允许静默跳过。→ Task A2 测试。
3. **替代关系文件被篡改/截断**：`load_research_history` 必须整体拒读（与现有登记簿同款 verify-before-read），不允许静默部分读入。→ Task B2 测试。
4. **候选权重推导误触生产文件**：派生过程对 `versions.json` 只读，提交前后 hash 必须一致。→ Task B3 测试。
5. **新机制家族与旧登记簿冲突**：新枚举不得复用旧 hypothesis_id、不得改动旧判定；同 id 原样重提仍然拒绝。→ Task C2 测试。

---

## 现状核实结论（Phase A 的证据基础，已在本会话确认）

七项能力对照正式链现状：

| 能力 | 现状 | 处置 |
|---|---|---|
| 账户总体资金预算 | 有：RiskPolicy gross/net/single 封顶 vs equity（`risk/engine.py:197-209`），初始 40000 | A1 出证据 |
| 多订单资金预留 | 等价于顺序同步执行：`step()` 逐腿 submit→fill 后下一腿的 `INSUFFICIENT_SETTLED_FUNDS`（`risk/engine.py:210-212`）看到的是更新后现金 | A1 出证据 |
| 成交时自动缩量 | **真实缺口**：股数在决策价定死，账本按真实股数×真实开盘价落账（`mockexec.py:433-434`），无现金下限检查；跳空可穿透 | A2+A3 最小修复 |
| 手续费预留 | **缺口**：$1/笔仅在成交时扣，sizing 不预留；满额部署时现金可为 −$1/笔 | A2 修复 |
| 未结算资金隔离 | 形式成立：FakeBroker 同步成交无未结算窗口（`fake.py:141-155`），`require_settled_funds` 守买路径 | A1 出证据 |
| 真实持仓 vs 目标核对 | 有：`step()` 逐日按账本持仓重推 delta + `_reconcile_problems` + conservation（`daily.py:226-265`） | A1 出证据 |
| 拒单/部分成交后再协调 | 有：拒单记录 reasons，下一会话由新决策对真实持仓重推 delta 自愈 | A1 出证据 |

生产佐证（2026-12-13 实测）：B1 现金 105.95 / core_satellite 192.57 / vol_target 16384.60 / learning_blend 11203.70；三个 group_* 账户 40000.00（从未成交）。B1 的现金缓冲≈1/40 股 SPY 波动，跳空 ≈$2.6 即可穿透 → 缺口现实且迫近。

---

### Task A1: 正式链七项能力审计证据

**Files:**
- Create: `docs/research/formal_chain_cash_audit_2026-12-13.md`

**Interfaces:** 无代码接口；纯文档 + 引用上面"现状核实结论"表的精确行号。

- [ ] **Step 1**: 写审计文档：七项能力表（含 `file:line` 引用）、生产七账户现金快照、缺口定性（缩量/费用预留）与修复指向（A2/A3）。按仓库诚实性规范标注 `MOCK_ONLY`、`UNVERIFIED`（远端未复核前）。
- [ ] **Step 2**: 自查：表中每一行都有可点开的代码引用；无"预计""应该"字样。
- [ ] **Step 3**: Commit `docs(research): formal-chain cash capability audit (7 capabilities, 2 gaps identified)`。

### Task A2: 买腿 sizing 现金封顶 + 费用预留 + 跳过原因记录

**Files:**
- Modify: `src/trading_lab/business/continuous.py`（`step()` sizing 循环 + `_record()`）
- Test: `tests/realops/test_formal_cash_guard.py`（新建）

**Interfaces:**
- Consumes: `MOCK_COMMISSION_PER_FILL`（`business/mockexec.py`，需新增 import）
- Produces: `step()` 返回的 outcomes 语义不变；`_record()` 输出 dict 新增键 `"skipped": list[dict]`（每项 `{"symbol": str, "reason": str}`）。reason 取值：`NO_DECISION_PRICE` / `DUST_DELTA` / `INSUFFICIENT_CASH_FOR_BUY`（三种，预注册于此）。跳过不产生订单、不产生 fill。

- [ ] **Step 1: 写失败测试**（`tests/realops/test_formal_cash_guard.py`）：

```python
# 复用 tests/realops 里现成的 ContinuousMockRunner/DailyWorkflow fixture 构造方式
# （参照 test_research_cash.py / test_ai_cycle.py 的最小账户构造）
def test_buy_sizing_capped_at_cash_minus_fee(): ...
    # 账户现金 C < 目标 delta，构造决策使 |delta| > C−1.00
    # 断言：提交订单的 order_notional_usd ≤ C − 1.00；无 FILL_BLOCKED；现金 ≥ 0

def test_unaffordable_buy_records_skip_reason(): ...
    # budget < 一股决策价 → 无该腿订单；record["skipped"] 含
    # {"symbol": ..., "reason": "INSUFFICIENT_CASH_FOR_BUY"}

def test_dust_and_no_price_skips_recorded(): ...
    # |delta| < min_notional → DUST_DELTA；marks 缺价 → NO_DECISION_PRICE
    # 两者均出现在 record["skipped"]，且原有 continue 行为不变
```

- [ ] **Step 2**: `.venv/Scripts/python.exe -m pytest tests/realops/test_formal_cash_guard.py -v` → FAIL（skipped 键不存在 / 未封顶）。
- [ ] **Step 3**: 实现：`step()` 买分支在现有 `shares = floor(|delta|/decision_price)` 后叠加
  `budget = ledger.cash − MOCK_COMMISSION_PER_FILL`；`budget ≤ 0 或 floor(min(|delta|, budget)/price) < 1` → 记 `INSUFFICIENT_CASH_FOR_BUY` 跳过；否则 `shares = min(shares, floor(min(|delta|, budget)/price))`。卖腿不变（卖出释放现金，`shares = min(shares, held)` 原样）。三处静默 `continue`（无价/尘埃/现金不足）改为收集进 `skipped` 并写入 `_record`。
- [ ] **Step 4**: 测试 PASS + 既有回归：`.venv/Scripts/python.exe -m pytest tests/realops -k "continuous or daily or cockpit or research_cash" -q` → 全绿（cockpit 数字溯源测试特别关注）。
- [ ] **Step 5**: Commit `fix(ops): budget-capped buy sizing with fee reserve and recorded skip reasons (formal chain)`。

### Task A3: 账本透支闸门（成交前最后防线）

**Files:**
- Modify: `src/trading_lab/business/mockexec.py`（`MockExecutionStack.apply_mock_fill` + 新常量）
- Modify: `src/trading_lab/business/daily.py:560`（terminal 元组 + refusals 归类）
- Test: `tests/realops/test_formal_cash_guard.py`（追加）

**Interfaces:**
- Produces: 常量 `FILL_BLOCKED_OVERDRAFT_GUARD = "FILL_BLOCKED_OVERDRAFT_GUARD"`（`mockexec.py`，加入 `__all__`）。当买腿 `ledger.cash < |shares|×price + MOCK_COMMISSION_PER_FILL` 时：**broker/OMS/ledger 三处均不落账**（订单保持 ACKED，由下一会话按既有再协调自愈），返回的 `ExecutionOutcome` 带 `outcome_state=FILL_BLOCKED_OVERDRAFT_GUARD`、`risk_reasons` 含 `"OVERDRAFT_GUARD:cash=…,needed=…"`。`daily.py` 的 terminal 集合收编该状态为 refusal。

- [ ] **Step 1: 写失败测试**：

```python
def test_gap_up_overdraft_blocked_before_any_book_write(): ...
    # 现金恰好覆盖决策价订单，构造 fill 价高于决策价使 needed > cash
    # 断言：outcome_state == FILL_BLOCKED_OVERDRAFT_GUARD；
    #       ledger.cash 不变；broker.get_order(coid).state == "ACKED"（未 FILLED）；
    #       fill_log 长度不变；reasons 含 OVERDRAFT_GUARD 前缀

def test_sell_fill_never_blocked(): ...
    # 卖腿不受闸门约束（释放现金），FILLED 正常

def test_daily_record_counts_blocked_as_refusal(): ...
    # _execute_pending 产出的 block：refusals 计数含该状态，
    # reasons 列表带 "FILL_BLOCKED_OVERDRAFT_GUARD:OVERDRAFT_GUARD:..."
```

- [ ] **Step 2**: 测试 FAIL。
- [ ] **Step 3**: 实现：`apply_mock_fill` 在 `self._refs.broker.apply_fill(...)` **之前**计算 `needed` 并比对 `self.ledger.cash`（仅 side=="buy"）；命中即构造不落账的 outcome 返回（notes 含 `backend/behavior` 标注与现金明细）。`daily.py` terminal 元组扩为 `("FILLED", "PARTIALLY_FILLED", "REJECTED", "HALT_NEW_RISK", FILL_BLOCKED_OVERDRAFT_GUARD)`——切片计数语义随之正确。
- [ ] **Step 4**: 测试 PASS + 回归 `tests/realops`（含 fault_injection 相关：`.venv/Scripts/python.exe -m pytest tests/realops tests/fault_injection -q`）。
- [ ] **Step 5**: Commit `fix(ops): overdraft guard blocks cash-negative fills before any book write`。

### Task A4: 架构与身份校验 + 审计文档收尾

- [ ] **Step 1**: `.venv/Scripts/python.exe scripts/check_architecture.py` → 0 违规。
- [ ] **Step 2**: 冻结身份回归（backtest/contracts/security/validation 身份断言所在测试子集）+ 全量 `.venv/Scripts/python.exe -m pytest -q`（注意跑完恢复 M2 三份证据日志）。
- [ ] **Step 3**: A1 文档补记测试证据（通过的命令与计数），状态从 UNVERIFIED 升为 `DOCUMENTED+TESTED(LOCAL)`。
- [ ] **Step 4**: Commit `docs(research): fund-chain audit finalized with local regression evidence`。

---

### Task B1: Cash V2 回放产物固化

**Files:**
- Create: `artifacts/evidence/ops/2026-12-13_cash_v2_supersession/`（replay stdout JSON + README）

**Interfaces:** 无代码改动；产物供 B2/B3 引用（写明各文件 sha256）。

- [ ] **Step 1**: 确认输入在位：4 个证据目录（`artifacts/evidence/r7/{cycle_20261201,ai_cycle_20261202_round1,ai_cycle_20261202_round2}/evidence` + `C:/shutu/runs/r7/ai_cycle_20261210_120408/evidence`）与两份快照（`C:/shutu/data/merged/research_window_2020-07-27_2026-11-27`、`production_20261210_043002`）。
- [ ] **Step 2**: 逐目录运行 `scripts/replay_research_cash.py`（每份 `--evidence` 一次、每份 `--snapshot` 一次），stdout 存入上述证据目录；核对每组输出含现金恒等检查通过字段，且汇总表与 `docs/research/strategy_cash_repair_v2.md` 的 20 行判定一致（18 PASS / 2 FAIL；QQQ 25 日低波动 +109.74% 等）。
- [ ] **Step 3**: 写 README（运行命令、代码 hash `ca59979…`、HIST-EXP-UNVERIFIED 标注、边界照抄原文档第 63 行）。
- [ ] **Step 4**: Commit `evidence(r7): durable cash-v2 replay outputs (20 hypotheses, 3 cost tiers)`。

### Task B2: 替代关系登记 + R7 历史读取接线

**Files:**
- Create: `scripts/register_cash_v2_supersession.py`
- Create: `<registry_dir>/supersession_cash_v2.jsonl`（运行产物；registry_dir 取下一轮 R7 实际读取的登记目录——执行时从 ShutuR7Research 计划任务参数确认，预期 `C:/shutu/state/r7/registry/`；仓库侧同步一份到 B1 证据目录）
- Modify: `src/trading_lab/research_agent/hypothesis_gen.py`（`load_research_history`）
- Modify: `scripts/run_r7_ai_cycle.py` + `scripts/run_r7_research_cycle.py`（调用点传入 registry 同目录的替代文件路径）
- Test: `tests/realops/test_cash_v2_supersession.py`（新建）

**Interfaces:**
- Produces: 追加式 jsonl 记录 schema（sort_keys、无空格分隔符，与登记簿同款链式字段 `seq/ts_utc/prev_digest/digest`），内容字段：
  `{hypothesis_id, factor_name, symbol, old_verdict, old_status, cash_v2_verdict, cash_v2_return_regular, cash_v2_max_drawdown, same_symbol_buy_hold_return, benchmark_5050_return, evidence_ref, replay_code_sha, superseded_at}`
  digest 复用 `experiment_registry._entry_digest`（同包既有实现，不复制）。
- Produces: `load_research_history(*, experiments, hypotheses, max_entries=30, supersession_path: Path | None = None) -> dict`——文件存在则全链校验后注入返回 dict 新键 `"cash_v2_supersession": {"count": N, "entries": [...最新 20], "disclosure": "…旧判定已被 research-cash-v2 回放替代，公平基准=同标的买入持有与各半 50/50…"}`；文件缺失 → 键缺席（向后兼容）；链损坏 → 与登记簿同款整体拒绝异常。**verdict 判定机与旧记录一律不改。**

- [ ] **Step 1: 写失败测试**：`register` 幂等（重复运行不新增行）；链校验拒绝中段删行/改字段；`load_research_history` 注入键、缺文件无键、篡改整体抛 `RegistryIntegrityError`。
- [ ] **Step 2**: FAIL 确认。
- [ ] **Step 3**: 实现 script（读取 B1 的 20 行汇总 → 生成链式 jsonl，幂等 keyed by hypothesis_id）+ `load_research_history` 扩展（verify-before-read 模式照抄 `ExperimentRegistry._parse_verified`）。
- [ ] **Step 4**: PASS + 回归 `tests/realops/test_ai_cycle.py tests/realops/test_r7_research_cycle.py tests/realops/test_r4_research_integrity.py`。
- [ ] **Step 5**: 运行 script 写生产登记目录 + 仓库证据副本；`C:/shutu/state/learning/versions.json`、登记簿既有文件 hash 前后比对不变。
- [ ] **Step 6**: Commit `feat(r7): cash-v2 supersession register wired into research history (append-only)`。

### Task B3: R6 候选权重（Cash V2 口径，不覆盖生产）

**Files:**
- Create: `scripts/derive_candidate_weights_cashv2.py`
- Create: `C:/shutu/state/learning/versions_candidate_cashv2_<date>.json` + 仓库证据副本（B1 目录）
- Test: `tests/realops/test_candidate_weights_cashv2.py`

**Interfaces:**
- Consumes: `strategy_learning.incumbent_engine` 同款的 `strategy_daily_returns` 流（PR40 后即 Cash V2 基）+ `versions.json` 里的 `learning_method=inverse_vol_weights` 定义（只读）。
- Produces: 候选文件 schema = `learning_versions_v1` 同构，顶层增 `"status": "CANDIDATE_NOT_IN_PRODUCTION"` 与 `"basis": "engine_default_cost_cash_v2"`；权重 = 同一 inverse-vol 公式在 Cash V2 流上的再推导；**不写 `versions.json`、不写 challenger.json、不触发任何晋升**。

- [ ] **Step 1: 写失败测试**：派生只读生产文件（前后 hash 相等断言）；候选文件含 basis 与 status 字段；权重公式与旧法一致（同一测试向量上旧公式=新公式，仅输入流不同）。
- [ ] **Step 2**: FAIL。
- [ ] **Step 3**: 实现并运行：产出候选文件 + README（训练窗口、basis、与生产 `496489236af3a3eb` 差异表、晋升须走既有 operator 签批门）。
- [ ] **Step 4**: PASS + Commit `feat(r6): cash-v2 candidate learning weights (production untouched, promotion gated)`。

---

### Task C1: 研究质量七维度指标模块

**Files:**
- Create: `src/trading_lab/research_agent/research_metrics.py`
- Test: `tests/realops/test_research_metrics.py`（新建）

**Interfaces:**
- Consumes: `replay_research_cash.paired_months`（**迁入**本模块，replay 脚本改为 import——单一实现）；证据 dict 里的 `same_symbol_buy_hold` / 分段日收益。
- Produces（全部纯函数，零 IO，零阈值常量以外的输入假设）:
  - `max_drawdown_pct(daily_log_returns: Sequence[float]) -> float | None`（None=样本不足，如实返回）
  - `risk_adjusted_summary(daily: Sequence[tuple[dt.date, float]]) -> dict`（sharpe/Sortino/marr，零分母 → None）
  - `vol_regime_by_day(spy_closes: Sequence[tuple[dt.date, Decimal]], window: int = 20) -> dict[dt.date, str]`（LOW/MID/HIGH，窗口内三分位）
  - `regime_stability(daily, regime_by_day) -> dict[str, float | None]`（每状态日收益均值/Sharpe，无分母 → None）
  - `cost_sensitivity(returns_by_level: Mapping[int, float]) -> dict`（x1→x3 衰减、单调性 flag）
  - `trade_sample_stats(fills: Sequence[Mapping[str, object]]) -> dict`（n、胜率、单笔均值；n<30 如实标注 insufficient）
  - `ai_incremental(candidate_daily, control_daily) -> dict`（即 `paired_months` 的组间版，control = `group_b_no_ai` 流）
  - `seven_dimension_report(outcome_evidence: Mapping, spy_closes, fills, control_daily) -> dict`——聚合以上，逐维度带 `HIST-EXP-UNVERIFIED` 标注槽位。

- [ ] **Step 1: 写失败测试**（每函数一个已知输入→精确输出用例 + 一个零分母→None 用例；`paired_months` 迁移后原 replay 用例数值不变，如最小调整后 p=0.2701 场景的合成向量）。
- [ ] **Step 2**: FAIL → **Step 3**: 实现 → **Step 4**: PASS + `replay_research_cash.py` 改 import 后其现有测试仍绿。
- [ ] **Step 5**: Commit `feat(r7): preregistered seven-dimension research metrics (pure, honest zero-denominators)`。

### Task C2: 新机制家族预注册（prereg v2）

**Files:**
- Create: `configs/r7_prereg_v2.yaml`
- Modify: `src/trading_lab/research_agent/hypothesis.py`（模板家族 + 枚举）
- Modify: `src/trading_lab/research_agent/dsl.py`（新 factor 渲染 + 界）
- Modify: `src/trading_lab/research_agent/validate.py`（新 factor 计算函数；七维度报告字段并入 evidence dict，**判定输入不变**）
- Test: `tests/realops/test_prereg_v2_families.py`

**Interfaces:**
- 新家族（本轮交付两个能落在现有 hold/exit 规则驱动器上的；另两个如实登记为"需驱动器扩展，后续家族"）：
  1. `regime_gate_<base>`：`enter = base条件 AND 滚动20d年化波动 ≤ τ`（τ ∈ {0.20, 0.25, 0.30}），`exit` 取反。
  2. `xasset_confirm_<sym>`：`enter = 本因子 > 0 AND 另一标的同因子 > 0`，`exit` 任一转负。
  - 登记（不实现、不改判定机）：`dynamic_size_voltarget`（仓位=f(vol)，需驱动器支持数量函数）、`ai_event_gate`（信息事件驱动，需研究面接入 info 通道）——prereg v2 中明确标注 `REQUIRES_DRIVER_EXTENSION`。
- 参数界沿用 `THRESHOLD_BOUNDS`/`WINDOW_BOUNDS` 风格；`prereg_version: r7-c-line-prereg-v2` → 新 hypothesis_id；trial cap 12/轮不变。

- [ ] **Step 1: 写失败测试**：新枚举确定性（同输入两次枚举同序同 id）；与旧 40 条登记 id 零交集；同 id 原样重提仍被拒；cap=12 生效。
- [ ] **Step 2**: FAIL → **Step 3**: 实现 → **Step 4**: PASS + 旧判定回归（`test_r7_research_cycle.py`）。
- [ ] **Step 5**: Commit `feat(r7): prereg v2 mechanism families (regime-gated, cross-asset) + deferred driver-extension families`。

### Task C3: 确定性研究一轮（无 LLM）

**Files:**
- Create: `artifacts/evidence/r7/cycle_<v2date>/`（运行产物）+ 登记簿追加（生产 registry 目录）

**Interfaces:** Consumes `scripts/run_r7_research_cycle.py --prereg configs/r7_prereg_v2.yaml`（若该脚本读死 `configs/r7_prereg.yaml`，加 `--prereg` 参数，默认值不变——向后兼容）。

- [ ] **Step 1**: 加 `--prereg` 参数 + 默认行为不变的回归确认。
- [ ] **Step 2**: 跑一轮（research window 快照），产出 evidence + 报告 JSON/HTML；登记簿只追加；标注 HIST-EXP-UNVERIFIED；不触 HOLDOUT、不触晋升。
- [ ] **Step 3**: 报告附七维度报告（C1 模块）作为新增 evidence 字段。
- [ ] **Step 4**: Commit `feat(r7): deterministic prereg-v2 research round (12 trials, no LLM, registry append-only)`。

---

### Task D1: 2026-12-14 运营核查包

**Files:**
- Create: `docs/ops/verification_2026-12-14.md`

**Interfaces:** 无代码；每条核查项给出精确命令/路径与期望值。

- [ ] **Step 1**: 写核查文档，覆盖指令第五节全部要点：
  1. 四任务版本与状态：`schtasks /query /tn <ShutuDailyRun|ShutuOpsVerifier|ShutuR10Runtime|ShutuR7Research> /v`（用 `powershell.exe`，勿用 pwsh Store 别名）；版本引用 = 本分支合入后的 main SHA（填实际值）。
  2. 交易日采集与决策：`C:/shutu/runs/production|forward_run_*/daily_cycle` 当日记录、`decision_status`、`CALENDAR_BLOCKED` 不应出现于交易日。
  3. 资金事实：各影子账户 `daily_state.json` → `exec.cash ≥ 0`、`conservation ok=true`、新 `skipped`/`FILL_BLOCKED_OVERDRAFT_GUARD` 记录复核。
  4. 无成交原因：`record["skipped"]` 与 `no_trade_reasons` 非空且可读。
  5. 执行口径：`challenger.json` 下次评估的 `bases` 应为 `engine_default_cost_cash_v2`；`versions.json` hash 与 12-13 快照一致。
  6. Cockpit 与 OpsVerifier 自动更新时间戳（`C:/shutu/state/cockpit/reports`）。
  7. 周末纪律：12-12/12-13 无新 forward 会话计数（`runs/forward_run_*` 无新目录）；区分历史回放 / 真实前向模拟 / 真实资金（=永久禁止）三行声明。
- [ ] **Step 2**: Commit `docs(ops): 2026-12-14 trading-day verification checklist (evidence paths + expected values)`。

---

## Self-Review 记录

- **覆盖**：指令§2→A1–A4；§3→B1–B3；§4→C1–C3；§5→D1；§6→Global Constraints。逐条有着落。
- **接口一致性**：`skipped` 记录键（A2）→ D1 第 4 项引用；`FILL_BLOCKED_OVERDRAFT_GUARD`（A3）→ D1 第 3 项；`supersession_cash_v2.jsonl`（B2）→ `load_research_history` 注入键 → C3 报告上下文；`seven_dimension_report`（C1）→ C3 evidence 字段。已对齐。
- **比例**：修复代码预计 ~120 行 + 测试 ~250 行；计划不抄实现体，只钉签名/常量/判据。
- **Review Focus 五项**均有 owning task 测试（A2/A3/B2/B3/C2）。
- **诚实边界**：C3 产出仍为 HIST-EXP-UNVERIFIED；七维度不进入判定输入（阈值不改）；R6 候选不覆盖生产；全部零 LLM 调用。
