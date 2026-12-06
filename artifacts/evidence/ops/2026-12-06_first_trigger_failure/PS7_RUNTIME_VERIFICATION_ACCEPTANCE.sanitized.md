> SANITIZED ARCHIVAL COPY (2026-12-06): machine identity (hostname) redacted as [REDACTED-IDENTITY-20261206]; untouched originals stay local (untracked) or in the ops state tree. No other bytes differ.

# PS7 运行时验证验收 — 2026-12-06（操作者裁决《OPS Incident — PowerShell 7 Runtime Verification》执行记录）

## 交付矩阵

```
POWERSHELL_VERSION       = 7.7.0（经裁决给定绝对路径实测；进程实际宿主
                           C:\Program Files\WindowsApps\Microsoft.PowerShell_7.7.0.0_x64__8wekyb3d8bbwe\pwsh.exe）
ABSOLUTE_PATH_GATE       = PASS（C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\
                           Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe 存在；
                           全路径 CreateProcess 于用户会话可启动）
SCHEDULER_PROBE_GATE     = PASS（临时任务 ShutuPwshPathProbe，同一 SID
                           S-1-5-21-…-1001 + LogonType Interactive；LastTaskResult=0；
                           进程路径实测=上述包内宿主；运行身份 [REDACTED-IDENTITY-20261206]）
UTF8_JSON_COMPATIBILITY  = PASS（probe utf8_json_write=true；has_bom=False；roundtrip_ok=True；
                           UTF8Encoding($false) 写入 + 字节级 BOM 检查 + 反序列化回读）
VERIFY_ONLY_GATE         = PASS（经绝对路径执行冻结 wrapper -VerifyOnly -ExpectedRepoSha e7e8171：
                           exit 0，12 项预检全 True，目标会话 2026-12-03，零写入无网络）
FROZEN_CODE_INTEGRITY    = INTACT（wrapper sha256 4C82C26C… 不变；worktree HEAD
                           e7e8171d37c1d07addaf736335f009ddb02abf8c；零代码变更）
SCHEDULER_STATUS         = READY（Execute=C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\
                           Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe；Arguments 不变：
                           -File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171；
                           触发器/其余设置不变）
NEXT_RUN_TIME            = 2026-12-07 06:30:00 (+02:00)
```

## 执行序列（全程只读或单点调度变更）

1. Gate1 路径+版本：绝对路径存在（链接→包内宿主）；`-NoProfile -Command` 实测 7.7.0，进程路径=包内宿主。
2. Gate2 VerifyOnly：exit 0 / 12 True / 零写入。
3. Gate3/4 探针：`ShutuPwshPathProbe`（Once @ 注册+90s，同一 Principal）→ 10:25:38 触发，
   exit 0，结果 JSON 四项全 PASS（版本/进程路径/身份/UTF-8 无 BOM JSON 写入）。
4. Item5 变更：`Set-ScheduledTask` 仅换 Execute；State=Ready；Arguments/触发器/其余设置逐字未动；
   NextRunTime 2026-12-07 06:30:00 不变。
5. Item8 清理：`Unregister-ScheduledTask -Confirm:$false` → 探针任务已删除；
   探针脚本与结果 JSON 归档于本目录（probe.ps1.archived / probe_result.archived.json）。
6. 冻结完整性复验：wrapper 哈希与 worktree HEAD 不变（见矩阵）。

## Item7 — AUTH-C 覆盖评估

- 签署版 AUTH-C（sha256 `dc5a0120…`）批准对象字面为：动作
  `pwsh.exe -File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e7e8171`。
- 本次变更：宿主程序**同一 pwsh 7.7.0**，仅路径形式由裸名改为绝对路径；
  批准实质（代码 SHA、冻结树、脚本路径、冻结门令牌、触发时间、运行身份、
  范围/额度/停止条件）**全部不变**。
- 判定：**实质覆盖，字面偏差**（记录中动作串未包含绝对路径形式）。
- 建议：将本裁决、本验收记录与探针证据作为 AUTH-C 附加记录（rider）存放于
  `C:\shutu\state\`，待操作者下次签署时并入正本；签署正本未由本会话改动。

## 边界确认

未安装/升级任何软件；未改冻结运营代码；未创建 PR；未手动触发正式任务；
AUTH-A/DeepSeek 零消耗；未重新部署；未启动新开发阶段。今日晨间 WinPS 5.1
修复（同日早些批准）被本裁决的 PS7 绝对路径方案取代——两版动作仅宿主路径不同。
