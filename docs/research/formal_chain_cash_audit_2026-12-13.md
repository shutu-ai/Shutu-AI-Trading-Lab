# 正式资金链七项能力审计（2026-12-13）

依据当日指令第二节：检查 ResearchEngine 与正式日线决策、OMS、FakeBroker 及七个影子账户之间的实际调用关系，逐项确认正式模拟交易的资金管理能力。**结论先行：七项中五项已具备（本文件给出代码级证据），两项存在真实缺口（成交时自动缩量、手续费预留），最小修复见本分支 A2/A3 任务。**

执行后端：`EXECUTION_BACKEND = FAKE_BROKER`、`BROKER_BEHAVIOR = MOCK_ONLY`（`src/trading_lab/business/mockexec.py:74-75`）。本文全部结论均为 MOCK_ONLY 域内事实，不构成对真实券商行为的任何断言（BROKER_BEHAVIOR_UNVERIFIED）。

## 一、调用关系（实际链路，无第二条实现）

```
七个影子账户（C:\shutu\state\shadow\）
  B1_buy_hold_50_50 / core_satellite_70_30 / vol_target_10
      ← scripts/run_shadow_accounts.py → build_shadow_decision（business/shadow.py）
  group_b_ai_fixed / group_b_no_ai / group_c_ai_adaptive
      ← scripts/run_ai_group_books.py（apply_decision 接缝）
  learning_blend
      ← scripts/run_learning_daily.py
  全部 → DailyWorkflow（business/daily.py）
      → ContinuousMockRunner.step（business/continuous.py，目标→订单推导）
      → MockExecutionStack.submit（business/mockexec.py）
      → RiskEngine.evaluate（risk/engine.py）→ OmsEngine.submit（oms/engine.py）
      → BrokerEgress → FakeBroker（brokers/fake.py）→ process_fill → MockAccountLedger
```

七个账户共用同一条链，每账户一个独立 state 目录，无共享账本、无第二 OMS。ResearchEngine（`business/research_execution.py`，PR40 修复）只服务研究驱动器，与正式链无运行时依赖；两链共享的是同一纪律来源（决策时预算封顶），不是共享代码路径。

## 二、七项能力逐项核实

### 1. 账户总体资金预算 —— 已具备

- 账本恒等：`MockAccountLedger.equity = cash + Σ qty×mark`，缺价即 fail-closed（`mockexec.py:142-152`）。
- 风险政策三重封顶：gross/net/single-symbol 均按 equity 百分比判定（`risk/engine.py:197-209`），初始资金 `MOCK_INITIAL_CASH = 40000`（`mockexec.py:81`），单笔上限 `max_single_order_notional_usd`（`mockexec.py:297`）。
- 收盘恒等核对：`conservation_report` 断言 `cash = initial − Σsigned_notional − fees`（`mockexec.py:168-184`），并在会话结束（`daily.py:371`）与重启恢复（`daily.py:247-250`）两处执行。

### 2. 多订单资金预留 —— 等价能力（顺序同步执行）

- 同一批次内逐腿 `submit → apply_mock_fill` 串行（`continuous.py:250-262`）：下一腿 RiskEngine 判定时，`exposure_provider` 读到的已是前一腿落账后的现金。
- 买腿硬闸门：`require_settled_funds`（政策位 `mockexec.py:304`）下 `notional > settled_cash → REJECT INSUFFICIENT_SETTLED_FUNDS`（`risk/engine.py:210-212`）。
- 跨批次：决策永远 PENDING，`_drain_pending` 按会话顺序逐条消费（`daily.py:504-527`）；FakeBroker 同步成交，MOCK_ONLY 域内不存在在途未入账窗口。

### 3. 成交时自动缩量 —— **真实缺口（A2/A3 修复）**

- 正式链股数在决策价定死：`shares = floor(|delta| / decision_price)`（`continuous.py:238-239`），封单 USD notional 后不再按成交现实缩量。
- 落账按**真实股数 × 真实开盘价**（`mockexec.py:433-434`），账本无现金下限检查——`apply_mock_fill` 仅拒绝空头持仓（`mockexec.py:133-135`），不拒绝负现金。
- 对照：研究面已在 PR40 修复同一缺口——`affordable = max(0, min(cash_limit, free) − fee) // price`，余量记 CANCEL（`research_execution.py:77-91`）。正式链未同步。
- 量化现实：B1_buy_hold_50_50 生产现金 105.95（2026-12-13 读数），持仓约 40 股/腿；开盘较决策价跳空 ≈$2.6/股即可把现金记为负——透支。PR40 复核记录的同型开盘涨幅为 +0.516% 至 +7.404%（`docs/research/strategy_cash_repair_v2.md:17`）。

### 4. 手续费预留 —— **真实缺口（A2 修复）**

- 佣金 `MOCK_COMMISSION_PER_FILL = 1.00`（`mockexec.py:83`）仅在成交落账时扣（`mockexec.py:128-129`）；sizing（`continuous.py:238-243`）与资金检查（`risk/engine.py:210-212`）均不预留。
- 满额部署场景（现金 == 订单 notional，如 B1/core_satellite 全额投资目标）即使零跳空也会以 −$1/笔穿透。生产未见负数仅因 ROUND_DOWN 留下的取整尘埃恰好掩盖（B1 105.95 ≈ 尘埃+费用余量）。

### 5. 未结算资金隔离 —— 形式成立

- FakeBroker 成交同步入账、无 T+N 结算延迟（`fake.py:141-155`）；账本 `settled_cash_usd ≡ cash`（`mockexec.py:165`）——MOCK_ONLY 域内不存在未结算资金，隔离退化为恒真。
- `require_settled_funds` 检查（`risk/engine.py:210-212`）在真实后端接入时即为结算资金闸门；卖腿豁免有明示注释与语义（`risk/engine.py:117-124`）。

### 6. 真实持仓与目标持仓核对 —— 已具备

- 逐会话：`step()` 以 `ledger.positions` 为基准重推每腿 delta（`continuous.py:227-232`）。
- 跨重启：`_reconcile_problems` 校验现金恒等、持仓 vs 成交日志回放、FILLED outcome 数 vs fill_log 长度，任一失败 HALT 锁存（`daily.py:226-265, 756-777`）。
- 风险面：concentration/exposure 检查以 `symbol_exposure_usd` 实测值为输入（`risk/engine.py:205-209`）。

### 7. 拒单及部分成交后的重新协调 —— 已具备

- 拒单：RiskEngine REJECT 原因逐条入记录（`daily.py:560-566`），不重试不旁路（`continuous.py:23-25`）。
- 部分成交：FakeBroker `filled >= qty → FILLED else PARTIALLY_FILLED`（`fake.py:150-153`）；USD 累计封顶于封单余量，绝不 OVERFILL（`mockexec.py:410-424`）。
- 再协调：拒单/部分成交后账本持仓即真实状态，下一会话新决策的 delta 推导天然再同步（`continuous.py:227-232`）——结构性自愈，无需专门补偿代码。

## 三、生产七账户快照（2026-12-13 实测 `daily_state.json → exec.cash`）

| 账户 | 现金 | 备注 |
|---|---:|---|
| B1_buy_hold_50_50 | 105.95 | 缓冲 ≈ 1/40 股 SPY 波动，跳空敏感 |
| core_satellite_70_30 | 192.57 | 满仓档（INVESTED 时 cash_weight=0） |
| vol_target_10 | 16384.60 | 部分部署 |
| group_b_ai_fixed | 40000.00 | 从未成交 |
| group_b_no_ai | 40000.00 | 从未成交（对照组） |
| group_c_ai_adaptive | 40000.00 | 从未成交 |
| learning_blend | 11203.70 | 部分部署 |

七个账户均无历史负现金记录——缺口尚未触发，属未爆弹而非历史事故。

## 四、处置与状态

- 缺口修复（最小改动，复用 PR40 纪律，不建平行资金模块），**已实现并测试**：
  - **A2（提交 37736b3）**：买腿 sizing 按 `cash − 1.00` 预算封顶缩量（`continuous.py` step()），三种跳过（`NO_DECISION_PRICE` / `DUST_DELTA` / `INSUFFICIENT_CASH_FOR_BUY`）全部记入 cycle record 的 `skipped` 列表——无成交时原因明确可读。
  - **A3（提交 68520a9）**：成交前透支闸门（`mockexec.apply_mock_fill`）：买腿 `cash < |shares|×成交价 + 1.00` 时 broker/OMS/ledger 三处均不落账，订单保持 ACKED，`DailyWorkflow` 记录将其计为拒单（`FILL_BLOCKED_OVERDRAFT_GUARD:OVERDRAFT_GUARD:cash=…,needed=…`），下一会话按真实持仓再协调自愈。
  - 固定数量订单的严格资金拒绝（`INSUFFICIENT_SETTLED_FUNDS`）保持权威不动；不透支、不强制产生交易。
  - 测试：`tests/business/test_formal_cash_guard.py`（6 项：费用预留封顶、跳过原因、尘埃/缺价记录、跳空阻断三账本不动、卖腿不设闸、日层拒单归类），连同 `tests/business` + `tests/fault_injection` 全量回归通过。
- 五项已具备能力仅出证据，不改代码。

状态标注：`DOCUMENTED + TESTED(LOCAL)` + `MOCK_ONLY`；远端 CI 复核后可升格。判定输入、阈值与登记簿未受本审计影响。
