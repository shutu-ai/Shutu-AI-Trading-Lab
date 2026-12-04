# AUTH-C 正式批准 + 调度启用包（操作者签批流程）

> 本包由 readiness-gate 会话准备（2026-12-04）。**签名与执行都是操作者的步骤** —
> 指令 §2 明确禁止以任何 Ready/Disabled 状态或代理签批代替正式授权。

## 当前状态（会话结束时）

| 项 | 状态 |
|---|---|
| 修复版 wrapper | 已部署 `C:\shutu\runs\run_production.ps1`，sha256 `881AC921…` == 正本 @ e7ff240（哈希核验 + 部署路径 -VerifyOnly 退出 0，无网络无写入） |
| 调度任务 | **Disabled**（定义保留；`Enable-ScheduledTask` 一条命令恢复） |
| AUTH-A 记录 | `AUTH-A-CONTINUOUS-20261130` 有效（SPY/QQQ，窗口至 2026-12-31，每日额度 6，覆盖目标 12-03） |
| 退化账本 | 已批准清理完成（1 条目 2026-12-02，逐字节原样；前/后哈希与批准依据在案） |

## 操作者步骤（按序）

### 1.（可选，建议）亲手验证部署路径预检

```powershell
pwsh -File C:\shutu\runs\run_production.ps1 -VerifyOnly
# 期望：全部 [preflight] True、"PASS — target session: 2026-12-03; no network sent"、exit 0
# 顺带验证 Store 别名 pwsh 在你的交互环境可用
```

### 2. 签署 AUTH-C 正式批准记录（repo 内回执）

创建 `C:\shutu\state\AUTH-C_formal_approval_20261205.md`（或 repo 内
`artifacts/evidence/ops/2026-12-05_readiness_gate/`），内容至少包含并签批：

> **AUTH-C 正式批准**
> 批准人：jabin（账户所有者）　日期：2026-12-＿＿
> 批准对象：计划任务 `\ShutuDailyRun`（动作 `pwsh.exe -File
> C:\shutu\runs\run_production.ps1`，sha256 `881AC921…`）每日 06:30 本地无人值守运行。
> 批准范围：与 `AUTH-C_scheduling_package.md`（2026-12-03）一致；AUTH-A 连续授权
> `AUTH-A-CONTINUOUS-20261130` 不变；DeepSeek 1000 次/$20 不变；月帽关闭；
> PAPER/LIVE 仍被禁止；HOLDOUT=SEALED 不变。
> 已知边界：InteractiveToken（注销夜不触发）；补采自快照窗口次一交易日
> （当前目标 2026-12-03）起逐日、每运行一采集；所有运行写入
> `C:\shutu\runs\production\` 独立证据。
> 签名：＿＿＿＿＿＿

### 3. 启用调度

```powershell
Enable-ScheduledTask -TaskName "ShutuDailyRun"
Get-ScheduledTask -TaskName "ShutuDailyRun"          # 期望 State: Ready
pwsh -NoProfile -File cockpit\refresh.ps1 -NoOpen    # 快照应显示 Ready + 真实 NextRunTime
```

（refresh.ps1 已按终审修复：Ready 状态保留 NextRunTime；仅 Disabled 清空并注明原因。）

### 4. 首触发后核对（下一次 06:30 或 StartWhenAvailable 补跑）

- `C:\shutu\runs\production\daily_cycle_<stamp>\` 出现，`evidence\acceptance_evidence_<stamp>.json`
  内 `run_mode=CATCHUP`、`target_session=2026-12-03`、`decision_asof=2026-12-03T14:30:00+00:00`；
- AUTH-A 当日预算 0/6 → 1/6（12-03 一采集）；
- cockpit 自动出现在运行状态区（发现规则已覆盖生产布局）；
- 后续逐日补采 12-04 → 12-05…（每运行一采集，PENDING 按次一开盘结算）。

### 回滚

```powershell
Disable-ScheduledTask -TaskName "ShutuDailyRun"
Copy-Item "artifacts\evidence\ops\2026-12-05_readiness_gate\run_production.deployed_before_readiness_gate.ps1" C:\shutu\runs\run_production.ps1 -Force
```
