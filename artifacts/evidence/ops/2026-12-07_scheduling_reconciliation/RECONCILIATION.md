# 调度实况对账 — 2026-12-07（工作单 §2）

- 查询方式：`Get-ScheduledTask` / `Get-ScheduledTaskInfo` **现场实时查询**（非 12-04 快照），
  存档：`task_query_20261207.sanitized.json`（queried_at_utc=2026-12-07T09:10:36Z）。
- `Microsoft-Windows-TaskScheduler/Operational` 历史日志 **IsEnabled=False**（2026-12-06
  实测，未获批启用）——逐事件触发记录不存在；本对账以 Task Info + 运行目录证据为准，
  与 12-07 验收第 1 项披露一致。

## 现场实测（2026-12-07 09:10Z）

| 项 | 值 |
|---|---|
| State | **Ready（未停用）** |
| Execute | `C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe`（PS 7.7.0 绝对路径，经 12-06 AUTH-C rider 批准） |
| Arguments | `-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171` |
| LastRunTime / Result | 2026-12-07 06:30:01 (+02:00) / **7（PARTIAL，learning_blend_shadow 可选阶段失败）** |
| NextRunTime / MissedRuns | 2026-12-08 06:30:00 / 0 |
| LogonType | InteractiveToken（本查询渲染为 "Interactive" —— CIM/WinPS 拼写差异，见 `cockpit/refresh.ps1` 归一化注释，同一事实） |

## 12-05 / 12-06 / 12-07 触发来源与结果对照

| 日期 | 触发 | 结果 | 证据 |
|---|---|---|---|
| 12-05（周六） | **无触发**：任务于 10:26 部署且须 AUTH-C 签署后启用，06:30 触发时点已过；MissedRuns=0 | 合规无运行 | `deployment_executed_20261205(.sanitized).json`、AUTH-C 签署回执 |
| 12-06（周日） | 真实自动触发 06:30:01 | **启动失败 0x80070002**（裸名 `pwsh.exe` 调度器 PATH 不可解析）；零运营写入 | `INCIDENT_AND_REPAIR_REQUEST.md`；同日两次修复：晨间方案 A（WinPS 5.1 完整路径）→ 操作者再裁决改 PS7 7.7.0 绝对路径（调度器探针 exit 0、`-VerifyOnly` 12 项全 True、AUTH-C rider 记录） |
| 12-07（周一） | 真实自动触发 06:30:01（经 rider 批准的 PS7 绝对路径） | 脚本真实执行，**PARTIAL exit 7**——主决策链全部成功；可选阶段 `learning_blend_shadow` exit 5（`TargetPortfolio` 权重和 1.000000004 精确校验拒绝）+ challenger `fspath(None)`（fail-soft） | `2026-12-07_first_autonomous_run_acceptance/ACCEPTANCE_20261207.md`、`C:\shutu\runs\production\daily_cycle_20261207_043002\` |

## 结论

1. **任务未被停用**——无需恢复授权；冻结门令牌 `e7e8171` 与冻结树一致（12-07 运行 `freeze_check` exit 0 为证）。
2. 触发来源全部为 Task Scheduler 真实自动触发；无任何手工启动冒充（12-06 的 `ShutuPwshPathProbe` 为独立临时探针任务，事后已注销，见验收记录 Item8）。
3. 停用历史仅一段：12-04 16:09 运营性停用（有证据）→ 12-05 AUTH-C 签署后按启用包步骤重新启用。
4. 风险披露（不改变现状）：运行宿主为 Store 别名绝对路径（rider 已批准）；Store 更新理论上可迁移包家族路径——若 06:30 触发再现 0x80070002，按 12-06 事故同流程凭证据再提修复申请。

## 证据入库决定（本目录提交范围）

- 提交：本文件 + `task_query_20261207.sanitized.json` + `2026-12-07_first_autonomous_run_acceptance/ACCEPTANCE_20261207.md`（无 SID/密钥，检查通过）。
- 保持 local-only（未跟踪，SID 原文）：`AUTH-C_formal_approval_2026-12-05.repo_receipt.md`、`deployment_executed_20261205.json`、`task_definition_before_freeze_deployment.xml`、`PS7_RUNTIME_VERIFICATION_ACCEPTANCE.md`、`probe_result.archived.json`——其 `.sanitized` 副本均已入库（2026-12-05/06 先例纪律）。
