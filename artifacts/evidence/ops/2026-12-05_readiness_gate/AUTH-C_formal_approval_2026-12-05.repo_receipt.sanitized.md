> SANITIZED ARCHIVAL COPY (2026-12-05): the local machine-user SID is redacted as [REDACTED-SANITIZED-SID-20261205]; the untouched original stays local (untracked). Every other byte is identical to the original.

# AUTH-C 正式批准

> 本记录由 2026-12-05 冻结部署结果生成。**签名栏留空——仅账户所有者本人签署**
> （指令 §2/§3：禁止以任何 Ready/Disabled 状态或代理签批代替正式授权）。
> 签署前调度任务保持 **Disabled**；签署后由操作者执行启用步骤
> （AUTH_C_ENABLEMENT_PACKAGE.md「操作者步骤 §2」）。

批准人：jabin（账户所有者）　　日期：2026-12-＿＿

## 代码版本 / 哈希（实测值）

| 项 | 值 |
|---|---|
| 已验收代码 | FINAL_CODE_SHA `8455ea4`，PR #8 头 `7cfcac349cacc2919c139179d7a9e3baa0a6af1d` |
| 合并后 main SHA（完整） | `e7e8171d37c1d07addaf736335f009ddb02abf8c`（true merge；`8455ea4`/`7cfcac3` 均为祖先） |
| 代码树一致性 | main 树 `876524523ba6c418f03585f27749c4a8fd3bf489` == 已验收 PR 头树（逐位一致） |
| CI | PR run `47413016954` PASS（裁决基线）；main run `47497622809` PASS（合并后实测） |
| 冻结工作树 | `C:\shutu\ops_repo` @ `e7e8171d37c1d07addaf736335f009ddb02abf8c`（detached，`git status` 干净） |
| wrapper sha256（冻结树工作字节） | `4C82C26CF80EF27B5572F5677B73BE29E294BB0ADA62E8C313B6B2BE98B31A8A` |
| wrapper 内容身份 | git blob `1ac631bb6956e07442b4f9426505849f08f17d41` == 已验收 main 内容（冻结树检出为 CRLF smudge 形式，原始 blob 为 LF 形式 `db5520b7…`；同一 blob，执行语义相同） |
| Python 解释器 | `C:\shutu\ops_repo\.venv\Scripts\python.exe`（CPython 3.13.15，独立冻结 venv） |
| 依赖版本（pip freeze 实录） | pydantic 2.14.4 / pydantic_core 2.50.5 / annotated-types 0.8.0 / PyYAML 6.0.4 / cryptography 50.0.2 (+cffi 2.1.1, pycparser 3.12) / typing-extensions 4.16.0 / typing-inspection 0.4.5 / tzdata 2026.6 —— 与开发运行时依赖逐一同版 |

## SHA 绑定格式披露（签署前请知悉）

任务动作中的冻结门令牌为 7 位 `e7e8171`：已验收冻结门以 `git rev-parse --short HEAD`
与 `-ExpectedRepoSha` 精确比较（`run_production.ps1` 预检与冻结门两处），绑定 40 位
完整 SHA 会使每次运行 `REPO_SHA_MISMATCH` BLOCKED(5)。**完整 SHA
`e7e8171d37c1d07addaf736335f009ddb02abf8c` 是本记录的批准身份**；两者在同一冻结树
上是同一提交的确定性映射。如要求动作字符串本身使用 40 位完整 SHA，需要一行代码
变更并重新验收——签署前请就此裁决（维持现绑定 / 暂停启用等待变更）。

## 批准对象

计划任务 `\ShutuDailyRun`，动作：
`pwsh.exe -File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171`

- 触发：每日 06:30 本地时间（UTC+02:00）CalendarTrigger，DaysInterval=1；
  StartWhenAvailable=true；IgnoreNew；ExecutionTimeLimit P1DT6H；
  InteractiveToken（本机用户 SID [REDACTED-SANITIZED-SID-20261205]）。
- 当前状态：**Disabled**（部署核验 `-VerifyOnly` 已 PASS，exit 0，12 项预检全 True，
  含 repo_sha_match / repo_worktree_clean / auth_scope_covers_target）。
- 派生目标会话（预检实测）：`2026-12-03`（过去会话 → 首次真实运行按 CATCHUP
  语义执行，逐日补采、每运行一采集，AUTH-A 限额不变）。

## 运行范围

- 与 `AUTH-C_scheduling_package.md`（2026-12-03）一致。
- AUTH-A 连续授权 `AUTH-A-CONTINUOUS-20261130` 不变：SPY/QQQ，窗口至
  2026-12-31，每日额度 6。
- DeepSeek 授权不变：1000 次 / $20；月费上限功能保持关闭。
- PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED；HOLDOUT=SEALED 不变。

## 时限

自签署日起至 **2026-12-31**（AUTH-A 窗口终点，先到者为准）。

**续期条款（签署前请知悉）**：本授权对应的不少于 20 个有效前向交易日的观察期
可能跨越 AUTH-A 授权期限。授权**不得自动扩大**：如观察期将越过 2026-12-31，
须在到期前**另行提交续期申请并由本人签批**；未获续签则授权到期即止
（后续触发被授权门以 AUTH_SCOPE_NOT_COVERED 拒绝并如实入证）。

## 停止条件（任一触发即停，无需重新批准的操作）

1. 账本守恒破坏或 HALT 未解除；
2. AUTH-A 额度耗尽或授权窗口越界被拒；
3. LLM 费用逼近 $20 上限；
4. 冻结门 BLOCKED（代码漂移：REPO_SHA_MISMATCH / REPO_WORKTREE_DIRTY）；
5. 连续 3 个交易日 PARTIAL / ABORTED；
6. 任何 P0 安全事件。

## 已知边界

- InteractiveToken：注销状态下夜间不触发（StartWhenAvailable 在下次登录时补跑）。
- 补采自快照窗口次一交易日起逐日、每运行一采集；错过的调度证据不补造。
- 所有运行写入 `C:\shutu\runs\production\` 独立证据；Cockpit 产物写入
  `C:\shutu\state\cockpit\`；均不进入冻结工作树。
- 冻结树纪律：`C:\shutu\ops_repo` 内不得创建或修改任何文件（含编辑器临时文件）；
  工作树一旦变脏，冻结门以 REPO_WORKTREE_DIRTY BLOCKED(5)。

## 部署核验凭据（2026-12-05 实测）

- 冻结工作树创建 @ 完整 SHA；blob 级内容与已验收 main 一致。
- `-VerifyOnly`：exit 0，全部 `[preflight] True`（12 项），no network sent，零写入。
- 旧部署副本已退役：`C:\shutu\runs\run_production.superseded_20261205.ps1`
  （sha256 `881ac921e159f41f79dfbdc6032e2e3fd642d4aa66d618ab3349ba3106f292b5`，
  与包记录一致）；备份：证据目录 `run_production.deployed_before_readiness_gate.ps1`。
- 部署全记录：`artifacts/evidence/ops/2026-12-05_readiness_gate/deployment_executed_20261205.json`
  （repo 内回执副本同目录）。

## 签名

签名：＿＿＿＿Jabin＿＿＿＿＿＿＿＿

日期：2026-12-＿05＿
