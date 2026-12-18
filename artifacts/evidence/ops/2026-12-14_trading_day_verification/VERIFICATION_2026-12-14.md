# 2026-12-14 交易日核查记录（指令§5）

核查执行：2026-12-15 09:03–09:40（本地），依据 `docs/ops/verification_2026-12-14.md`。
生产部署版本：**336f761**（PR40 波次；本 PR #41 未部署，符合预期）。

## 逐项结果

| # | 项 | 结果 | 证据 |
|---|---|---|---|
| 1 | 四任务版本与状态 | **PASS_WITH_SCOPE** | 四任务均 pinned 336f761（verifier 记录）；但见运行时事故 A/B |
| 2 | 交易日采集与决策 | **PASS** | `daily_cycle_20261214_043002/` 完整；主账决策 asof 12-14，目标=全现金（`ma_cross_trend` 选现金），decision_hash befec68d…；`last_snapshot_session=2026-12-14`；E4 报告 9/9 段（`e4_daily_business_report_2026-12-14.json`）；DeepSeek 真实参与（audit rows=169，total_cost=$0.1447，cap $20） |
| 3 | 资金预留/成交/账本一致 | **PASS** | 七账户 `daily_state.json` 全部含 12-14 会话；**cash ≥ 0 全体**；**conservation OK ×7**（cash=initial−Σ±notional−fees 复算）；持仓非负；`vol_target_10` EXECUTED（16384.60→15675.97）；**`group_c_ai_adaptive` 首次成交**（40000→26174.05，2 fills） |
| 4 | 无成交原因明确 | **PASS** | 主账 `PENDING_NEXT_SESSION_OPEN`；各影子账 reasons 均非空可读 |
| 5 | 执行口径 | **PASS** | `challenger.json` as_of **2026-12-14** 双方 basis = **`engine_default_cost_cash_v2`**（PR40 口径切换已实盘生效）；`versions.json` sha256 `cf1a05d8d0fde537` 与 12-13 只读快照一致（生产权重未动）；R7 登记簿 56 hypotheses / 28 experiments（v2 轮追加完好） |
| 6 | Cockpit 与 OpsVerifier | **ANOMALY** | Cockpit E4 12-14 在位 ✓；**OpsVerifier 12-15 00:20 exit 1（ANOMALY）**：R10 综合视图 locked_at 2026-12-11，age 78.2h > 36h，单源 [fed_press]——"synthesis pipeline stopped?"（见事故 A） |
| 7 | 周末纪律 | **PASS** | 全部状态文件 processed_sessions 无 2026-12-12/13 |

## 运行时事故（操作者处置域，未自动恢复）

### A. ShutuR10Runtime 卡死（验证器 ANOMALY 的根因）
- pwsh **PID 20008 自 2026-12-14 00:00:01 存活至今（33h+）**——12-14 实例未退出；
- 12-15 00:00:01 触发被拒：LastTaskResult **2147946720 (0x800710E0, ERROR_REQUEST_REFUSED)**；
- 后果：R10 融合视图 12-11 后未再更新（verifier ANOMALY 实证）。

### B. ShutuDailyRun 12-15 晨运卡死
- pwsh **PID 34548 自 06:30:01 存活**；心跳最后 `2026-12-15T06:59:54Z`（=08:59:54 本地）后冻结；
- `runs/production/daily_cycle_20261215_043002/` **不存在**（freeze_check 声称的日志路径亦无）；
- `acceptance_evidence.json` 冻结于 `status: RUNNING`、`sessions_decided: []`；
- 后果一：12-15 会话未决策（影子账的 12-14 PENDING 决策将顺延至下一成功会话执行）；
- 后果二：**TEST_PRODUCTION_ISOLATION_GATE 视 PID 34548 为活跃，全部本地 pytest 被拒**（readiness-gate §7）；
- 后果三（预测）：23:30 触发大概率同样被实例策略拒绝，除非先清 pid 34548。

### 处置建议（操作者）
1. 检查 PID 34548 / 20008 的控制台输出后终止两进程（本会话不代操作，遵循"账本外运行级失败不自动恢复"）；
2. 终止后重跑今日链（或等 23:30 触发清理后再触发）；
3. R10 恢复 repin 后，验证器应回到 PASS_WITH_SCOPE；
4. 本地全量 pytest 在 PID 退出后补跑（远端 CI ubuntu 已 PASS：roster-pin 修复 f689d83，run 49484819206）。

## 诚实边界

历史回放 / 真实前向模拟（PAPER/FAKE_BROKER, MOCK_ONLY）/ 真实资金交易（PROHIBITED）三者未混称；
`HOLDOUT=SEALED`；本核查未修改任何生产状态文件（全部只读取证）。
