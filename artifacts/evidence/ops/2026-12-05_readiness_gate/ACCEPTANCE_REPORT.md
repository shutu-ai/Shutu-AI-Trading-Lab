# R5–R7 Final Operational Readiness Gate — 验收报告（2026-12-05）

分支 `repair/r4-research-integrity-learning` → PR #8（未合并）；本报告与证据同目录提交。
代码验收与实际运营验收分列（§11 纪律）；前向运行证据一律 NOT_STARTED，不以模拟替代。

## §11 交付矩阵

| 门 | 值 | 依据 |
|---|---|---|
| TEST_PRODUCTION_ISOLATION_GATE | **PASS** | 三层 + 事故加固（v2）：解析失败 fail-closed、生产根前缀拒绝、子进程拒绝（真实 subprocess 测试）+ conftest 会话哈希门 + 活跃运营测试禁令（`production_run_active`）。测试：`test_production_isolation.py`（13）+ `test_production_isolation_v2.py`（9）全绿。 |
| PRODUCTION_STATE_INTEGRITY_GATE | **RESOLVED（操作者批准后外科清理完成）** | 2026-12-04T17:59Z 执行：两条 pytest 合成条目移除、2026-12-02 逐字保留、顶层按写入方形状重建；前 `DB7BB67D…` → 后 `BAF34FFA…`，备份+批准依据+diff 全部落证（`cleanup_executed_20261204T175903Z.json`）；清理后核验：challenger.json 不存在（如实 NOT_STARTED）、versions.json 未触碰。 |
| AUTH_C_FORMAL_APPROVAL | **PENDING（缺正式批准记录）** | 仓库内无独立签批回执（沿用 12-04 结论）；调度器已按 §2 指令禁用（定义保留，证据完整）；不得以 Ready/Disabled 状态代替正式授权——启用与回执均为操作者步骤。 |
| TEMPORAL_INTEGRITY_GATE | **PASS** | 补采决策绑定目标会话的**有界 asof**（`next_trading_day --session`：max(前bar可用时刻, ET 午夜)），晚到信息事件被 `max(available,received)≤asof` PIT 过滤排除；同会话不同时刻共享同一信息帧；`asof=UtcNow` 导致的永久 CALENDAR_BLOCKED 锁死缺陷已消除。测试：helper 8 例 + 场景 6 例（RED→GREEN，真实路径）。 |
| CATCHUP_GATE | **PASS** | 周六补周三：update 窗口=目标日（AUTH-A 节流不变）、决策有界帧、run_mode=CATCHUP 入证据；多日漏跑逐日补（一运行一采集）；merge 先于决策完成的缺口由最旧优先回填循环消除。测试：`test_wrapper_temporal.py`（9）+ 恢复矩阵（6）。 |
| BUSINESS_SUCCESS_SEMANTICS_GATE | **PASS** | 状态契约：COMPLETED(0)/PARTIAL(7)/ABORTED(6)/BLOCKED(5)/NO_OP(0)；关键阶段 update/merge/每个 daily_cycle，失败不被掩盖；可选阶段失败→PARTIAL；NOT_DUE/PENDING 为合法状态入证据；数据未发布=NO_BARS_FOR_TARGET_SESSION 诚实中止；幂等回放失配→PARTIAL。测试：`test_wrapper_semantics.py`（16）。 |
| CRASH_RECOVERY_GATE | **PASS** | 六个中断点矩阵：每运行独立 per-stamp 证据（不覆盖）；恢复运行不跳过未完成会话、不重复决策；数据进度（merged manifest）与业务进度（processed sessions）独立可追踪；业务级 fill-once/守恒/HALT 由真实状态机场景证明（Task 2）。 |
| SCHEDULER_PREFLIGHT_GATE | **PASS** | `-VerifyOnly` 退出 0（目标 2026-12-03、无网络、零写入）；授权范围核验纳入预检；记录缺失/窗口不含目标/种类错/额度不足均 BLOCKED(5) 且零阶段调用。 |
| DEPLOYMENT_GATE | **APPROVED + DEPLOYED** | 操作者批准后部署（2026-12-04T17:59:50Z）：旧版 `0D687D09…` 备份（`run_production.deployed_before_readiness_gate.ps1`）→ 部署 `881AC921…` == 正本 @ e7ff240（哈希核验）→ 部署路径 `-VerifyOnly` 退出 0（目标 2026-12-03，无网络无写入）。调度器仍 Disabled。 |
| COCKPIT_UI_GATE | **PASS** | 真实浏览器（headless Chromium）明暗双主题截图在案（2 canvas ECharts 本地渲染、零 console 错误）；Disabled 状态如实渲染（"已禁用（不会触发）"警示 chip，陈旧 NextRunTime 不再显示为绿色）；LogonType 归一化为任务 XML 词汇（双 PowerShell 版本一致），InteractiveToken 披露在 pwsh 渲染下同样触发。 |
| REGRESSION_GATE | **PASS** | 修复通过后全量 `pytest tests/`：**2176 passed / 0 failed / 1 skipped（810.9s）**；M2 pid-churn 证据日志按惯例还原后提交；凭据审计干净。 |
| CI_GATE | **PASS**（双平台绿，run 47389176268 @ head 5e303ff） | ubuntu 1m50s + windows 11m5s；https://github.com/shutu-ai/Shutu-AI-Trading-Lab/actions/runs/47389176268 |
| PR8_STATUS | **OPEN / UPDATED**（未合并） | cb118fb..5e303ff 已推送至现有 PR #8；正文已更新为 readiness-gate 摘要；合并门未动。 |
| CODE_MERGE_GATE | **USER_PENDING** | 阶段门纪律：不代签、不提前合并。 |
| AUTONOMOUS_OPERATION_VERIFIED | **NOT_STARTED** | 任务从未真实触发（注册以来未运行；现处 Disabled）；按指令不以测试代替运营证据。 |
| LEARNING_BLEND_FORWARD_STATUS | **NOT_STARTED** | `state/shadow/learning_blend/daily_state.json` 0 个已完成周期（首笔 PENDING 待其 fill session 开盘结算）。 |
| CHAMPION_CHALLENGER_FORWARD_STATUS | **NOT_STARTED** | `state/learning/challenger.json` 不存在（无前向判定记录）。 |
| NEXT_ACTION | 见下节 | — |

## 代码验收（本轮交付）

0. **终审（fresh-context reviewer）**：1 Critical + 5 Important + 10 minors。
   Critical/Important 全部以 RED→GREEN 测试修复（统一 NORMAL 夜恢复循环、
   LLM 与信息文件成对降级、每次运行独立抓取目录、影子账本逐会话跟进、
   撤除瞄准真实账本的活弹测试、refresh 以 Disabled 键控）；10 minors 记录
   在案不修复（单次修复纪律）。终审复核确认：PIT 无前视、授权顺序不可绕
   过、v2 interlock 单元+子进程双证、canonical sha 与 PR head 一致。
   修复通过后全量回归 2176/0 + 双平台 CI 绿。

1. **§2 调度安全**：ShutuDailyRun Disabled（XML+前后状态证据、定义保留、恢复路径成文）；`CURRENT_DATA_AUTHORIZED=SIGNED` 仅在 value-blind 记录核验（kind/symbols/窗口/每日额度）通过后设置——顺序 pin 进合同测试；记录缺失/不覆盖目标 → BLOCKED(5) 零调用。
2. **§3 时间语义**：六字段入证据（target_session / execution_started_at / decision_asof / information_available_at / market_data_cutoff / pending_execution_session）；12-05 周六触发补 12-03 场景经真实执行路径离线证明；发现并修复 `ConvertFrom-Json` 本地时区静默改写 asof 的严重缺陷（14:30Z → 16:30 本地）。
3. **§4 成功语义**：见 BUSINESS_SUCCESS_SEMANTICS_GATE。
4. **§5 恢复**：见 CRASH_RECOVERY_GATE；每周期验收证据独立保存（per-stamp + 兼容副本）。
5. **§6 清理**：方案已提交（待批准）；**事故披露**：2026-12-04T15:11Z 测试误执行真实清理 → 当场从脚本自带备份逐字节恢复（操作者批准），加固三件套入库。清理不触碰 LLM 费用账本/AUTH-A 账本/订单账本。
6. **§7 隔离**：v2 interlock（fail-closed + 根前缀 + 子进程）+ 活跃运营禁令。
7. **§8 部署前**：核验文件在案；部署/启用仍为操作者批准步骤。
8. **§9 合并门**：证据凭据审计干净（无 key 形态串、无本机用户路径入 diff）；中间产物清零；仅更新 PR #8。

## NEXT_ACTION（操作者签批流程，已备妥 `AUTH_C_ENABLEMENT_PACKAGE.md`）

1. ~~部署修复版 wrapper~~ **已完成**（批准后部署，哈希核验 `881AC921…`）。
2. ~~§6 清理~~ **已完成**（批准后外科清理，前后哈希+批准依据落证）。
3. **AUTH-C 正式批准回执**：操作者按包内模板签署（repo 内记录）。
4. **重新启用 ShutuDailyRun**：`Enable-ScheduledTask`（签名后执行；包内含
   启用后验证与回滚命令）。
5. **前向证据**（首触发后自动积累，不在本轮）：AUTONOMOUS_OPERATION /
   LEARNING_BLEND / CHAMPION_CHALLENGER 由真实运行填 PENDING→结论。

## 安全边界回执（未变动）

HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED；DeepSeek 启用
（授权 1000 次/$20 不变，月帽关闭）；AUTH-A 原限制不变（本轮仅核验绑定，未扩大）；
无真实券商订单；无伪造运营证据；调度全程 Disabled。
