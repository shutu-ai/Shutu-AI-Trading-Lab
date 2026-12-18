# 2026-12-14（周一）交易日运营核查清单

依据 2026-12-13 指令第五节。今天（12-13，周日）逐项给出精确命令/路径与期望值；
执行时逐条打勾并留档到 `artifacts/evidence/ops/2026-12-14_trading_day_verification/`。

**口径提醒**：周末（12-12 周六 / 12-13 周日）不得计为前向交易会话；
历史回放（HIST-EXP / HIST-EXP-UNVERIFIED）、真实前向模拟（PAPER 模拟账户，
PENDING_FORWARD_WINDOW）、真实资金交易（PROHIBITED，永不）三者不得混称。

## 0. 前置事实（2026-12-13 快照）

- 本分支 `research/fund-chain-audit` **尚未合并/部署**。周一核查默认运行在
  已部署版本上；若操作者在周一前合并并重冻结，A2/A3 的新字段
  （`skipped`、`FILL_BLOCKED_OVERDRAFT_GUARD`）才会出现——没有出现不是故障，
  是版本事实，如实记录即可。
- 生产学习权重 `versions.json` sha256 前缀 `cf1a05d8d0fde537`（12-13 只读校验），
  `last_version = 496489236af3a3eb`（训练口径为 PR40 之前；Cash V2 候选已在
  `C:\shutu\state\learning\versions_candidate_cashv2_2026-12-13.json`，晋升被禁，
  仅候选）。
- R7 登记簿：hypotheses 56 行（40 旧 + 8 v2 注册 + 8 生命周期），
  experiments 28 行（20 + 8 v2），`supersession_cash_v2.jsonl` 20 行（12-13 写入）。

## 1. 四个正式任务版本与状态

命令（用 `powershell.exe` 或 `schtasks`，**勿用 pwsh Store 别名**）：

```
schtasks /query /tn ShutuDailyRun /v /fo LIST
schtasks /query /tn ShutuOpsVerifier /v /fo LIST
schtasks /query /tn ShutuR10Runtime /v /fo LIST
schtasks /query /tn ShutuR7Research /v /fo LIST
powershell.exe -NoProfile -Command "Export-ScheduledTask -TaskName ShutuDailyRun"
```

期望：
- 4 个任务 Status = Ready（非 Disabled/Running 卡死）；
- 每任务 Command = `...pwsh.exe -File C:\shutu\ops_repo\scripts\<对应 ps1>`，
  ops_repo 处于已部署冻结 SHA（当前预期 336f761 波次；与 12-13 重冻结记录一致即通过，
  出现非预期版本 = 漂移，停下上报）；
- Last Run Time 与 12-13 日计划一致（周末无交易会话触发，R10/Verifier 仍按自身计划跑）。

## 2. 正常交易日行情采集与决策

- 快照采集：`C:\shutu\data\merged\production_<2026121x_*>` 出现 12-14 新目录
  （或当日合并目录更新），manifest `status=COLLECTED`。
- 决策链：`C:\shutu\runs\production\`（或 forward_run_*) 下 12-14 会话记录：
  `decision_status ∈ {PENDING, EXECUTED, NO_TRADE}`，交易日**不应**出现
  `CALENDAR_BLOCKED`；`reasons` 可读。
- 主账户 daily_state：`C:\shutu\state\` 下主循环 daily_state.json 的
  processed_sessions 含 2026-12-14。

## 3. 实际资金预留、成交与账本一致性

七账户（`C:\shutu\state\shadow\<account>\daily_state.json → exec`）：

```
B1_buy_hold_50_50        现金基线 105.95（12-13 读数）
core_satellite_70_30     192.57
vol_target_10            16384.60
group_b_ai_fixed         40000.00（未开账）
group_b_no_ai            40000.00（对照组，未开账）
group_c_ai_adaptive      40000.00（未开账）
learning_blend           11203.70
```

逐账户核对：
- `exec.cash >= 0`（硬性：不得为负；负数 = 立即停下上报，不得自行修账）；
- `conservation ok=true`（cash = initial − Σsigned_notional − fees）；
- 12-14 会话若有买单：成交成本 ≤ 决策时可用现金（已部署版本由
  `INSUFFICIENT_SETTLED_FUNDS` 把关）；若已部署本分支 A2/A3，另核
  `cycle_records[].skipped` 与 `FILL_BLOCKED_OVERDRAFT_GUARD` 记录；
- `positions` 与 fill_log 回放一致（重启时 `_reconcile_problems` 无 HALT）。

## 4. 无成交时原因明确

每账户 12-14 记录的 `reasons` / `no_trade_reasons` 非空且可读
（`PENDING_NEXT_SESSION_OPEN` / `MISSING_MARK:*` / `SCORE_BELOW_MIN` /
`INSUFFICIENT_CASH_FOR_BUY`（本分支后）等）。空白原因 = 核查不通过项。

补充（2026-12-13 审查建议）：本分支 A3 部署后，被透支闸门挡下的买单会以
ACKED 状态滞留于 FakeBroker（MOCK_ONLY 域内惰性、永不自动成交）。核查
`exec/state` 或 OMS journal 中 ACKED 且无后续 fill 的订单数，记录其
intent/coid 清单——数量单调增长即为异常信号，上报操作者。

## 5. 学习与自主研究的执行口径

- `C:\shutu\state\learning\challenger.json`：12-14（或下一评估日）的
  `bases.challenger / bases.incumbent` 应为 **`engine_default_cost_cash_v2`**
  （PR40 起代码常量强制；若仍显示 `engine_default_cost_v1` = 状态文件尚未
  被新代码评估刷新，如实记录，不视为故障）。
- `versions.json` sha256 仍为 `cf1a05d8d0fde537` 前缀（本分支不触碰生产权重；
  任何变化 = 立即上报）。
- R7 下一 AI 轮（ShutuR7Research 触发， cadence ≥7 天）：其 prompt 历史应含
  `cash_v2_supersession` 块（本分支合并部署后生效）；同 id 原样重提仍被拒绝。

## 6. Cockpit 与 OpsVerifier 自动更新

- `C:\shutu\state\cockpit\reports`（E4 生产路径）12-14 早晨刷新产物存在；
- ShutuOpsVerifier 夜间 00:20 运行结果 PASS（`C:\shutu\ops_local` 产物）；
- cockpit 页面 shadow_accounts 指向最新
  `forward_run_*/daily_cycle/shadow/shadow_accounts.json`。

## 7. 周末纪律

- `C:\shutu\runs\forward_run_*` 与 `C:\shutu\state\shadow\*\daily_state.json`
  的 processed_sessions：**不含** 2026-12-12 / 2026-12-13（周末无会话）；
- 周末运行的任务只有 R10 采集类（如有）；其产物不得被标为交易会话证据。

## 汇总判定

- 全部通过 → `PASS_WITH_SCOPE`（前向窗口仍 PENDING_FORWARD_WINDOW）；
- 任何一项失败 → 该项记 `FAILED:<reason>`，不影响其他项；账本类失败（§3）
  = 最高优先级，立即停机上报操作者，不得自动恢复。
