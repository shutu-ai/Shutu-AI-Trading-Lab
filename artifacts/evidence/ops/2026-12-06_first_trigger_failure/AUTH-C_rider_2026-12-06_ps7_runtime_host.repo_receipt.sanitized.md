> SANITIZED ARCHIVAL COPY (2026-12-06): machine identity (hostname) redacted as [REDACTED-IDENTITY-20261206]; untouched originals stay local (untracked) or in the ops state tree. No other bytes differ.

# AUTH-C 补充授权附件（rider）— 2026-12-06 运行宿主路径变更

> 本附件依据操作者 2026-12-06 裁决《OPS Incident — PowerShell 7 Runtime Verification》
> 及同日后续批准（"接受 PowerShell 7.7.0 绝对路径作为正式调度运行宿主。批准将本次
> 运行环境修复裁决及验收记录作为 AUTH-C 补充授权附件，保留原始签署文件不变。"）创建。
> 签署正本 `AUTH-C_formal_approval_2026-12-05.md`（sha256
> `dc5a01206f5fb7cb21938cd634923ad051a3f7a3f05a34c86c10b95f7f2c051b`）**保持原样未动**；
> 本附件为其补充，不替代、不修改正本任何条款。

## 变更事实（2026-12-06）

- 事故：2026-12-06 06:30:01 首次自动触发启动失败（0x80070002
  ERROR_FILE_NOT_FOUND）：任务动作宿主为裸名 `pwsh.exe`（Store 别名），
  Task Scheduler 启动环境 PATH 无法解析每用户 WindowsApps 目录。
- 运行宿主（批准后正式形态）：`C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe`
  （PowerShell **7.7.0**；实际宿主进程
  `C:\Program Files\WindowsApps\Microsoft.PowerShell_7.7.0.0_x64__8wekyb3d8bbwe\pwsh.exe`）。
- 任务动作（批准后）：
  - Execute：上述 PS7 绝对路径
  - Arguments：`-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171`
  - 其余与正本批准对象一致：每日 06:30 (+02:00) CalendarTrigger、StartWhenAvailable、
    IgnoreNew、P1DT6H、InteractiveToken（同一本机用户）、State=Ready。

## 验收凭据

- 调度器探针（同一运行身份 + LogonType）：exit 0；进程路径实测=包内宿主；
  运行身份 `[REDACTED-IDENTITY-20261206]`；UTF-8 无 BOM JSON 写入 PASS（has_bom=False, roundtrip_ok=True）。
- `-VerifyOnly` 经绝对路径：exit 0，12 项预检全 True，目标会话 2026-12-03，零写入无网络。
- 冻结代码零变更：wrapper sha256 `4C82C26CF80EF27B5572F5677B73BE29E294BB0ADA62E8C313B6B2BE98B31A8A`；
  worktree HEAD `e7e8171d37c1d07addaf736335f009ddb02abf8c`。

## 覆盖判定

正本批准对象字面宿主为裸名 `pwsh.exe`；本附件将其明确为上述 PS7 绝对路径（同一
解释器 7.7.0）。其余实质——代码 SHA、冻结树、脚本路径、冻结门令牌、触发时间、
运行身份、范围/额度/停止条件/时限——**全部不变**。正本 + 本附件合并后，批准对象
与实际调度动作完全一致。

## 证据指针（repo 内归档）

- 事故与修复：`artifacts/evidence/ops/2026-12-06_first_trigger_failure/INCIDENT_AND_REPAIR_REQUEST.md`
- 验收记录：同目录 `PS7_RUNTIME_VERIFICATION_ACCEPTANCE.sanitized.md`
- 探针脚本/结果：同目录 `probe.ps1.archived` / `probe_result.archived.sanitized.json`

## 签署

批准依据：操作者裁决 2026-12-06（本附件首段引文，原文已被批准创建本附件）。
签名（可选会签）：＿＿＿＿＿＿＿＿＿＿　　日期：2026-12-＿
