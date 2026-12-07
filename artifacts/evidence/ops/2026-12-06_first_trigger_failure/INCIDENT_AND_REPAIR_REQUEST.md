# 事故与针对性修复申请 — 首次自动触发启动失败（2026-12-06）

- 事故时刻：2026-12-06 06:30:01 +02:00（任务真实触发）
- 发现时刻：2026-12-06 09:58 +02:00（操作者询问状态后的只读检查）
- 定性：**实质运营阻断**（夜间任务无法启动）——按 2026-12-05 运营裁决 §4
  提交针对性修复申请；**未申请任何代码/授权变更**。

## 事实链（只读取证）

| 项 | 实测 |
|---|---|
| 触发 | `Get-ScheduledTaskInfo`: LastRunTime=2026-12-06 06:30:01，LastTaskResult=**2147942402 (0x80070002, ERROR_FILE_NOT_FOUND)**，NumberOfMissedRuns=0，NextRunTime=2026-12-07 06:30 |
| 副作用 | **零运营写入**：`C:\shutu\runs\production\` 未创建；LLM 调用仍 2 次（12-01/12-02）；processed_sessions 仍 ["2026-12-01","2026-12-02"]；无 cockpit 产物；AUTH-A 配额未消耗 |
| 根因 | 任务动作 `Execute="pwsh.exe"`（裸名）。本机 pwsh **仅为 Store 别名**：`C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\pwsh.exe`（AppExecutionAlias → `C:\Program Files\WindowsApps\Microsoft.PowerShell_7.7.0.0_x64__8wekyb3d8bbwe\pwsh.exe`）；`C:\Program Files\PowerShell\7\` 不存在。Task Scheduler 启动环境 PATH 不含每用户 WindowsApps 目录 → 裸名解析失败 → 0x80070002 |
| 日志 | `Microsoft-Windows-TaskScheduler/Operational` 处于 **IsEnabled=False**（历史未启用，故无逐事件记录；LastRunTime/LastTaskResult 为触发证据） |
| 冻结完整性 | 冻结树未动：wrapper sha256 `4c82c26c…` 不变；worktree HEAD `e7e8171d37c1d07addaf736335f009ddb02abf8c`；`repo_worktree_clean=True`（今晨 WinPS 预检内实测） |
| 兼容性验证 | **WinPS 5.1**（5.1.26100.9818，系统自带路径 `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe`）下 `-VerifyOnly -ExpectedRepoSha e7e8171`：**exit 0，12 项预检全 True**，零写入、无网络（2026-12-06 实测） |

## 修复申请（仅调度动作，一行；冻结代码/授权/运行环境零变更）

将 `\ShutuDailyRun` 动作 Execute 由裸名 `pwsh.exe` 改为**完整路径**：

```powershell
$a = New-ScheduledTaskAction -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
     -Argument "-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171"
Set-ScheduledTask -TaskName "ShutuDailyRun" -Action $a
```

- 状态保持 Ready（Set-ScheduledTask 不改变启用态）；触发器/其余设置不动。
- 依据：系统二进制必可被调度器解析；已实测 wrapper 在 WinPS 5.1 下 VerifyOnly PASS。
- 诚实边界：VerifyOnly 覆盖参数/派生/预检/冻结门路径；正式各阶段在 5.1 的端到端
  兼容未实测（源码未见 PS7 专属语法，阶段均为 python 子进程）。若正式运行暴露
  5.1 差异，将按同一 §4 流程凭证据再提针对性申请。

## 备选方案（供裁决）

- B：Execute 改为完整别名路径 `C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\pwsh.exe`
  （留在 PS 7.7；别名路径稳定，但目标随 Store 更新漂移、APPEXECLINK 在调度器上下文
  的启动行为存在混合报告）。
- C：安装 MSI 版 PowerShell 7 —— 运行环境变更，需另行审批，非最小修复。

## 可选项（非必须）

启用 `Microsoft-Windows-TaskScheduler/Operational` 历史日志，为后续 §3 验收提供
逐事件触发证据（纯诊断日志设置，不影响运营行为）。

## 后续

修复获批并应用后，下一次真实触发 = **2026-12-07 06:30 +02:00**（12-06 为周日非交易日；
启动失败不计 MissedRuns，StartWhenAvailable 不会当日补启）。届时按 2026-12-05 运营
裁决 §3 十三项验收，目标会话 2026-12-03 起 CATCHUP 逐日补采。

## 处置记录（2026-12-06）

- 操作者裁决：批准方案 A（WinPS 5.1 完整路径）。
- 已应用（2026-12-06 上午 +02:00）：`Set-ScheduledTask -TaskName ShutuDailyRun -Action
  (New-ScheduledTaskAction -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
  -Argument "-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171")`
- 应用后实测：State=**Ready**；Execute=完整路径；Arguments 不变；NextRunTime
  2026-12-07 06:30:00 不变；LastTaskResult 仍为本晨 0x80070002（待下次运行清除）。
- 可选项（启用调度器 Operational 历史日志）未获批，保持禁用。
- 冻结代码/授权记录/运行环境：零变更。
