# AUTH-C 正式批准 + 调度启用包（操作者签批流程）

> 本包由 readiness-gate 会话准备（2026-12-04），2026-12-05 放行检查轮更新：
> 正式调度改为**冻结版本部署**（M9）——不再运行 `C:\shutu\runs\` 的散装
> 副本、不依赖可能被 Claude Code / Codex 修改的开发工作树。
> **签名与执行都是操作者的步骤** — 指令 §2 明确禁止以任何 Ready/Disabled
> 状态或代理签批代替正式授权。

## 当前状态（放行检查轮结束时）

| 项 | 状态 |
|---|---|
| 调度任务 | **Disabled**（定义保留；启用见下） |
| `C:\shutu\runs\run_production.ps1` | sha256 `881AC921…`（@ e7ff240 正本）— **已被冻结部署方案取代**，见下；合并后按 §版本冻结部署 更换任务动作 |
| AUTH-A 记录 | `AUTH-A-CONTINUOUS-20261130` 有效（SPY/QQQ，窗口至 2026-12-31，每日额度 6） |
| 退化账本 | 已批准清理完成（1 条目 2026-12-02，逐字节原样；前/后哈希与批准依据在案） |

## 版本冻结部署（M9 — 合并 PR #8 后由操作者按序执行）

1. **创建冻结工作树**（detached，指向已合并的 main SHA）：

```powershell
$SHA = git -C C:\dev-projects\Shutu-AI-Trading-Lab rev-parse --short main   # 合并后执行
git -C C:\dev-projects\Shutu-AI-Trading-Lab worktree add --detach C:\shutu\ops_repo $SHA
git -C C:\shutu\ops_repo status --porcelain          # 期望：空输出（干净）
git -C C:\shutu\ops_repo rev-parse --short HEAD      # 期望：==$SHA
```

2. **核验哈希**（正本 ↔ 冻结工作树一致 + 记录入 AUTH-C 表）：

```powershell
Get-FileHash C:\dev-projects\Shutu-AI-Trading-Lab\scripts\run_production.ps1 -Algorithm SHA256
Get-FileHash C:\shutu\ops_repo\scripts\run_production.ps1 -Algorithm SHA256   # 两者必须相同
```

3. **更新任务动作**（冻结工作树 + 期望 SHA；wrapper 的 `-RepoRoot`
   默认按脚本位置自解析，无需再传）：

```powershell
$a = New-ScheduledTaskAction -Execute "pwsh.exe" `
     -Argument "-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha $SHA"
Set-ScheduledTask -TaskName "ShutuDailyRun" -Action $a
```

   `-Python` 说明：默认解析到 `C:\shutu\ops_repo\.venv\Scripts\python.exe`
   （冻结树内优先）。建议就地建冻结 venv
   （`python -m venv C:\shutu\ops_repo\.venv` + 安装 `pyproject.toml` 依赖）；
   若机器无外网不可行，可显式加
   `-Python C:\dev-projects\...\business-mvp-v01\.venv\Scripts\python.exe`
   ——代码身份仍由冻结树决定（脚本以自身位置解析 `src` 导入），
   但须把解释器与依赖版本（`pip freeze` 摘要）记入 AUTH-C 批准记录。

4. **冻结路径预检**（无网络、零写入；冻结校验纳入预检）：

```powershell
pwsh -File C:\shutu\ops_repo\scripts\run_production.ps1 -VerifyOnly -ExpectedRepoSha $SHA
# 期望：全部 [preflight] True（含 repo_sha_match / repo_worktree_clean）、exit 0
```

5. **退役旧部署副本**（避免误用；备份已在本证据目录）：

```powershell
Rename-Item C:\shutu\runs\run_production.ps1 run_production.superseded_20261205.ps1
```

   运行期防御已入库：任务运行时 `-ExpectedRepoSha` 冻结门在任何阶段前
   核验 HEAD==批准 SHA 且工作树干净，任何漂移 → BLOCKED(5) 并入证
   （`freeze_check` 阶段）；Cockpit 产物改写到 `C:\shutu\state\cockpit\`
   （运营输出），不弄脏冻结树。

## 操作者步骤（冻结部署完成后）

> ⚠️ **冻结树纪律**：从冻结部署起，**不得在 `C:\shutu\ops_repo` 内创建或修改
> 任何文件**（包括编辑器临时文件）——工作树一旦变脏，下一次夜间运行会被
> 冻结门以 `REPO_WORKTREE_DIRTY` BLOCKED(5)，直到恢复干净。

### 1. 签署 AUTH-C 正式批准记录

创建 **`C:\shutu\state\AUTH-C_formal_approval_<日期>.md`**（运营状态树，
绝不放在冻结工作树内），随后可提交一份副本到开发工作树
`C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\evidence\ops\2026-12-05_readiness_gate\`
作 repo 内回执。内容至少包含并签批（§5 要求：完整哈希、代码版本、
运行范围、时限、停止条件）：

> **AUTH-C 正式批准**
> 批准人：jabin（账户所有者）　日期：2026-12-＿＿
> **代码版本 / 哈希**：合并后 main SHA `＿＿＿＿＿＿`；冻结工作树
> `C:\shutu\ops_repo` @ 该 SHA（`git status` 干净）；wrapper sha256
> `＿＿＿＿＿＿`；Python 解释器 `＿＿＿＿` 及依赖摘要 `＿＿＿＿`。
> **批准对象**：计划任务 `\ShutuDailyRun`（动作 `pwsh.exe -File
> C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha ＿＿＿`）
> 每日 06:30 本地无人值守运行。
> **运行范围**：与 `AUTH-C_scheduling_package.md`（2026-12-03）一致；
> AUTH-A 连续授权 `AUTH-A-CONTINUOUS-20261130` 不变（SPY/QQQ，窗口至
> 2026-12-31，每日额度 6）；DeepSeek 1000 次/$20 不变；月帽关闭；
> PAPER/LIVE 仍被禁止；HOLDOUT=SEALED 不变。
> **时限**：自签署日起至 2026-12-31（AUTH-A 窗口终点，先到者为准）；
> 到期前须重新核验并续签。
> **停止条件**（任一触发即停，无需重新批准的操作）：账本守恒破坏或
> HALT 未解除；AUTH-A 额度耗尽或授权窗口越界被拒；LLM 费用逼近
> $20 上限；冻结门 BLOCKED（代码漂移）；连续 3 个交易日 PARTIAL/
> ABORTED；任何 P0 安全事件。
> 已知边界：InteractiveToken（注销夜不触发）；补采自快照窗口次一交易日
> 起逐日、每运行一采集；所有运行写入 `C:\shutu\runs\production\` 独立证据。
> 签名：＿＿＿＿＿＿

### 2. 启用调度

```powershell
Enable-ScheduledTask -TaskName "ShutuDailyRun"
Get-ScheduledTask -TaskName "ShutuDailyRun"          # 期望 State: Ready
pwsh -NoProfile -File C:\shutu\ops_repo\cockpit\refresh.ps1 -NoOpen
# 快照应显示 Ready + 真实 NextRunTime（产物在 C:\shutu\state\cockpit\）
```

（refresh.ps1 的 Ready/Disabled NextRunTime 语义不变；`-RepoCopy` 可在
开发树内刷新 repo 内证据副本，冻结树上不要用。）

### 3. 首触发后核对（下一次 06:30 或 StartWhenAvailable 补跑）

- `C:\shutu\runs\production\daily_cycle_<stamp>\` 出现，
  `evidence\acceptance_evidence_<stamp>.json` 含 `run_mode=CATCHUP`、
  `target_session=<当日目标>`、`decision_asof=<有界 asof>`、
  `production_git_sha==批准 SHA`、`freeze_check` 阶段 exit 0；
- AUTH-A 当日预算 0/6 → 1/6（目标日一采集）；
- cockpit 自动出现在运行状态区（`C:\shutu\state\cockpit\index.html`）；
- 后续逐日补采（每运行一采集，PENDING 按次一开盘结算）。

### 回滚

```powershell
Disable-ScheduledTask -TaskName "ShutuDailyRun"
# 如需恢复旧动作（退役副本仍在）：
#   Set-ScheduledTask -TaskName "ShutuDailyRun" -Action (New-ScheduledTaskAction -Execute "pwsh.exe" -Argument "-File C:\shutu\runs\run_production.deployed_before_readiness_gate.ps1")
# 或恢复到本包之前的部署形态（从开发工作树根目录执行）：
Copy-Item "C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\evidence\ops\2026-12-05_readiness_gate\run_production.deployed_before_readiness_gate.ps1" C:\shutu\runs\run_production.ps1 -Force
```
