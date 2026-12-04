# R5–R7 Cockpit 最终验收修复 — 用户验收报告（2026-12-04）

分支 `repair/r4-research-integrity-learning`；本报告与证据同目录提交，生产树
（`C:\shutu`）除已披露的既有污染外未被本会话改动（会话级哈希门全程监督）。

## 状态矩阵

| 门 | 值 | 依据 |
|---|---|---|
| TEST_PRODUCTION_ISOLATION_GATE | **PASS** | 三层隔离：`runtime_isolation.py` 写入端互锁（pytest 拒写生产默认账本）+ `tests/conftest.py` 会话级 C:\shutu 内容哈希门 + `test_learning_blend._argv` 补齐 `--degradation-state`。RED 阶段实测：修复前测试确会写生产账本（门当场抓获 `CHANGED state/learning/degradation_daily.json`）；GREEN 阶段 77 个相关测试通过且账本哈希前后一致（`DB7BB67D…` 不变）。 |
| PRODUCTION_STATE_INTEGRITY_GATE | **PENDING_USER_CLEANUP_APPROVAL** | 生产账本 `degradation_daily.json` 现含 3 条目：1 条合法（2026-12-02 生产运行）+ 2 条测试合成（`as_of=2024-09-17` pytest-1599；`as_of=2024-01-02` 本次修复 RED 验证所写，均在 README 如实记录）。按指令 §2.6 未删改，原样证据已存 `degradation_daily_polluted_snapshot.json`（sha256 `DB7BB67D…`）。外科清除需用户批准。 |
| DATA_FRESHNESS_GATE | **PASS** | 运行状态区独立渲染六字段：displayed_run / latest_discovered_run / latest_complete_run / latest_run_completion_status / data_freshness_status / missing_sessions；存在更新不完整目录（forward_run_20261203）时 LATEST 置灰并明示"本页显示的数据不是最新业务数据"。AUTH-C 夜间产物布局（`runs/production/daily_cycle_*`）纳入发现（原缺陷：首次调度成功后页面将永远看不到它）。LICENSE 语义披露：attestation 标签与 LICENSE_NOT_VERIFIED 阻断同源同阶段（fail-closed 设计，非矛盾）。 |
| COCKPIT_UI_GATE | **PASS** | 真实浏览器（headless Edge）明暗双主题截图在案（charts canvas=2 实证 ECharts 本地渲染）；9/9 报告链接相对可解析；转义文本缺陷清零；最近 5 版本编号 V71–V75（原 V1–V5）；历史回放/真实前向版本数分列（74/1）；MOCK/SHADOW/PAPER/LIVE 模式标注；AM/PM 调度时间 ISO 复述修复。 |
| AUTH_C_STATUS | **INSTALLED / READY — 正式批准记录未在库** | 任务 `ShutuDailyRun`：Ready、启用、动作 `pwsh.exe -File C:\shutu\runs\run_production.ps1`、注册于 2026-12-04 09:37:44 EET、从未运行（LastTaskResult=267011）、NextRunTime=2026-12-05T06:30 EET（周六）。Principal=InteractiveToken（仅注册用户登录态运行：锁屏可、注销不可），StartWhenAvailable=true（睡眠/重启错窗补跑），时限 P1DT6H，IgnoreNew。AUTH-C 包（2026-12-03 提交、12-04 补采说明）在 `C:\shutu\state\`；repo 内无独立签批记录——本任务书知晓 12-05 首触发，视为口头知情，正式批准回执待补。 |
| SCHEDULER_AUTHORIZATION_GATE | **PASS_WITH_CONDITIONS** | 全机唯一 Shutu 任务即 ShutuDailyRun，范围与 AUTH-C 包一致（无越权自动执行能力发现）。条件：修复版 wrapper 的部署需用户批准（见 NEXT_ACTION-1）；验证用临时探针任务的尝试被会话权限正确拒绝，未绕过。 |
| AUTONOMOUS_OPERATION_VERIFIED | **NOT_STARTED** | 任务从未触发；首次真实触发 2026-12-05 06:30 EET（明日）。按指令不以测试代替运营证据。 |
| LEARNING_BLEND_FORWARD_STATUS | **NOT_STARTED** | `state/shadow/learning_blend/daily_state.json` 存在但 0 个已完成周期（首笔 PENDING 待其 fill session 开盘结算）。 |
| CHAMPION_CHALLENGER_FORWARD_STATUS | **NOT_STARTED** | `state/learning/challenger.json` 不存在（无前向判定记录）。 |
| REGRESSION_GATE | **PASS**（最终态复验详见下文） | 全量套件 + 修复后受影响套件复跑（数量见下）。发现一例**既有**缺陷（非本次引入）：`tests/fault_injection/test_a2_quantitative.py` 等 3 个测试就地重写已提交的 M2 证据日志（pid 每次变化）——已还原文件并披露，建议后续任务整改。 |
| PR8_STATUS | **CREATED / AWAITING_REVIEW** | 分支已推送；PR #8 建立指向 main；未合并。 |
| MERGE_GATE | **USER_PENDING** | 阶段门纪律：不代签、不提前合并。 |
| NEXT_ACTION | 见下节 | — |

## 回归证据（最终代码态）

- 全量 `pytest tests/`：后台完成（退出码 0，无失败）。该次运行早于最后两处
  cockpit 微修（DeepSeek endpoint 转义、AM/PM ISO 复述），故最终态复跑
  `tests/realops/test_cockpit.py`（全绿，含真实数据 no-fabrication 测试）+
  `tests/realops/test_scheduler_contract.py`（全绿）。其余套件不受这两处
  cockpit-only 修改影响。
- 生产隔离：全部运行期间 `C:\shutu` 无测试写入（会话门在位）。

## 修复清单（本分支）

1. **测试→生产隔离（P0）**：根因 = `TestRunLearningShadow._argv` 缺
   `--degradation-state`，脚本默认指向生产账本。修复 = argv 补齐 +
   `runtime_isolation.refuse_production_write_under_pytest`（degradation /
   challenger 两个写入端）+ conftest 会话哈希门 + 专项测试
   `test_production_isolation.py`（13 例）。
2. **数据最新性（P0）**：`discovery` 六字段 + LATEST 判定降级 + 生产布局
   发现 + `cockpit/freshness.py`（缺_session 规则：截至昨日，节假日/周末
   排除，日历解析 fail-soft）。
3. **调度核验与修复（P0）**：发现周末守卫永久阻断补采（包承诺 vs 脚本行为
   矛盾，首触发周六将空转）+ `$CycleExit` 证据 null（12-02 真实证据文件
   在案）+ 注释失实。修复于 repo 正本 `scripts/run_production.ps1`；
   **部署被会话权限拒绝，待批准**。-VerifyOnly 预检 PASS（目标 session
   2026-12-03，无网络）。快照扩展运行身份字段并如实披露 InteractiveToken
   无人值守边界。pwsh 本会话 spawn 异常（Store 别名），已用 WinPS 5.1 完成全部
   验证；包状态 Status=Ok（7.7.0）。
4. **展示修复（P1）**：编号/转义/回放前向分列/模式标注/时间披露/数据质量
   语义注，均见 COCKPIT_UI_GATE。

## NEXT_ACTION（按优先级）

1. **部署修复版 wrapper**（批准后一条命令）：
   `Copy-Item scripts\run_production.ps1 C:\shutu\runs\run_production.ps1`
   随后建议用户亲手跑 `pwsh -File C:\shutu\runs\run_production.ps1 -VerifyOnly`
   （顺带验证 pwsh 别名在调度上下文可用——本会话无法替代验证）。
   部署前证据已存 `run_production.deployed_before_fix.ps1`。
2. **污染账本清理决策**：批准后外科移除 `as_of=2024-09-17` 与
   `as_of=2024-01-02` 两条合成条目（保留 2026-12-02 合法条目；JSON 原子重写，
   清理前后哈希入证据）。不批准则保留现状（页面已可解释）。
3. **明日（12-05）06:30 首触发后**：核验 `runs/production/` 证据 +
   cockpit 自动刷新 + 补采 12-03 成功（AUTH-A 12-03 独立额度 0/6）。
4. **补 AUTH-C 正式批准回执**（repo 内记录）。
5. **后续任务**：M2 证据日志就地重写整改（重定向 tmp）；空目录
   `forward_run_20261203`（12-03 09:51 中断残留）可由用户决定归档——
   页面现已如实披露其为"最新发现但不完整"。

## 安全边界回执（未变动）

HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED；
DeepSeek 启用（账本实况 $0.016905/$20.00，14/1000 次；月帽关闭）；
AUTH-A 原限制不变；无任何真实券商订单；未伪造业务成功证据。
