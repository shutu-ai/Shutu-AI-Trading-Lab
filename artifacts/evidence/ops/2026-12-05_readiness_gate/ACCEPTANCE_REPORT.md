# R5–R7 Final Operational Readiness Gate — 验收报告（2026-12-05）

> **2026-12-05 放行检查轮更新见下文《最终发布冻结轮》；本节为 readiness-gate 轮原报告。**

## 最终发布冻结轮（2026-12-05，指令"R5–R7 Final Release & Operational Freeze"）

有限范围：§2 版本核验 + §3 最小化收尾（M6/M7/M9/D）+ §4 合并门。不启动 R8、不扩功能。

### §2 版本链核验（独立重验，2026-12-04 现场读取）

- 放行轮开工时：PR #8 head `88642952bb1efcf6e03610c0d2f302e8dd162155` == CI run 47393240331 headSha == 本地 HEAD；`8864295` 相对 `e7ff240` 仅触碰 `artifacts/evidence/ops/2026-12-05_readiness_gate/` 下 7 个文件（docs/evidence-only，复核属实）。
- 部署副本 `C:\shutu\runs\run_production.ps1` 现场哈希 `881AC921…` == @ e7ff240 正本（与 8864295 内部署证据一致）——本轮修复后**成为过期版本**（见 DEPLOYMENT_GATE）。
- 调度任务现场核验：**Disabled**、从未运行（LastTaskResult 267011）、动作仍指向退役路径。

### §3 最小化收尾（全部 RED→GREEN，另有 fresh-context 终审修复一轮）

| 项 | 修复 | 证据 |
|---|---|---|
| M6 凭据隔离 | wrapper 在**任何 secret dot-source 之前**拒绝 pytest 上下文 + 生产形根路径（`TEST_CONTEXT_WITH_PRODUCTION_PATHS`，exit 5）；harness 拒绝生产形参数并在子进程传播 PYTEST_CURRENT_TEST（此前 import 期快照丢失该标记）；两个原本依赖生产默认 secrets 的 harness 自测改用隔离目录 | `test_secret_isolation.py`（4，行为+文本位序）；`test_production_isolation.py` 16 绿 |
| M7 运营/测试互斥 | 运营运行创建 `runs/production/active_run.lock`（**不删除**，陈旧=空闲）：发布等待循环逐拍、**阶段开始与结束**、每次证据写均触锁；conftest 活跃检测加"新鲜锁"信号（<30 min） | `TestActiveRunLockDetection`（3）+ `test_run_lock_lifecycle_artifact` + 等待循环/阶段开始文本契约；VerifyOnly 不落锁（"检查非运行"，既有 sandbox 纯度契约保持） |
| M9 版本冻结 | `-RepoRoot` 改脚本相对（删除机器本地默认）；`-ExpectedRepoSha` 冻结门：HEAD==批准 SHA 且工作树干净，任何漂移 BLOCKED(5) `freeze_check` 入证；**发布等待后复核**（防 ~14.75h 无人值守窗口漂移）；Cockpit 产物改写 `<StateRoot>\cockpit\`（不弄脏冻结树）；启用包新增冻结部署章节（worktree 创建/哈希核验/任务动作/AUTH-C 表含完整哈希、代码版本、运行范围、时限、停止条件、回滚） | `test_freeze_gate.py`（4 行为）+ `test_scheduler_contract.py` 部署形态文本契约；冻结部署执行=合并后操作者步骤 |
| D 影子恢复 | 恢复候选=主账户 processed_sessions（其真实决策）∪ 本次 sessions_decided（∩ 合并会话表 ≤ 目标）——绝不回填快照全史；各账本独立补齐其缺失会话（固定账本按"任一账本缺失"交集语义，落后账本恢复、已及账本幂等重放）；恢复 asof 推导失败→该可选阶段 PARTIAL + `RECOVERY_ASOF_UNAVAILABLE(<session>)` 逐名披露，绝不 ABORT（防夜间 6 号退出死循环）；证据新增 `shadow_sessions`/`learning_blend_sessions` | `test_wrapper_recovery.py` 新增 5（D 场景×4 + PARTIAL 语义）；既有 within-run 跟随测试与六点中断矩阵全绿不改 |

**终审（fresh-context reviewer）**：3 Important + 2 Minor（第 4 项按效果升 Important）。1（恢复 asof 失败→夜间 ABORT 死循环）、2（等待期冻结门一次性）、3（批准记录路径诱导弄脏冻结树）、4（阶段开始无触锁）全部修复；第 5 项（WinPS utf8 BOM 影响 fallback 宿主的锁 JSON 解析）如实缓议——夜间路径用 pwsh，不受影响。另修单元素数组解包（`shadow_sessions` 标量化）。修复后 wrapper 全套件 76 绿。

### §9 最终交付矩阵

| 门 | 值 | 依据 |
|---|---|---|
| FINAL_CODE_SHA | `8455ea4`（本报告提交为其后的 docs-only 提交，不作代码验收对象） | 4 修复提交 + 终审修复提交均 RED→GREEN |
| CI_GATE | **PASS**（双平台绿，run 47410495222 @ head fb19e76，ubuntu + windows 均 success；本报告提交为其后的 docs-only 提交，代码同一棵树） | https://github.com/shutu-ai/Shutu-AI-Trading-Lab/actions/runs/47410495222 |
| TEST_SECRET_ISOLATION_GATE | **PASS** | M6 上表 |
| OPERATION_TEST_MUTEX_GATE | **PASS** | M7 上表 |
| RELEASE_FREEZE_GATE | **CODE_READY**（冻结部署=合并后操作者步骤，启用包已备） | M9 上表 |
| SHADOW_RECOVERY_GATE | **PASS** | D 上表 |
| HISTORICAL_FORWARD_SEPARATION_GATE | **PASS**（含一项披露） | 前向决策/成交仅在 `state/daily_r4` + `runs/production`（run_mode/target_session/decision_asof/production_git_sha 标注；测试写入被 interlock+hash 门阻断）；历史补采/模拟在 repo `artifacts/evidence/M3*`（PIT 标注）+ `research_window_*` 合并视图，wrapper 链不读取；学习版本带 `train_end`/`source`，前向应用在影子账本；退化看门狗 STREAM_SOURCE=`shadow_learning_blend_engine_flow`；challenger.json 不存在（如实 NOT_STARTED）。**披露**：wrapper 基准合并视图按 manifest window.end 全局最新选择——若研究合并视图的窗口终点晚于生产最新，会成为前向基准（内容同为 SPY/QQQ PIT 数据，决策仍是实时决策）；观察期内操作者纪律：研究补采不得把 `C:\shutu\data\merged` 推到生产之前 |
| CODE_MERGE_GATE | **USER_PENDING** | 不代签、不提前合并 |
| DEPLOYMENT_GATE | **STALE — 待合并后冻结部署** | 现存部署 `881AC921…`（@ e7ff240）已被本修复取代；启用包 §版本冻结部署 为唯一部署路径（worktree + ExpectedRepoSha + 哈希核验 + 退役旧副本） |
| AUTH_C_FORMAL_APPROVAL | **PENDING** | 无签批回执；包内模板已含 §5 全要素 |
| SCHEDULER_STATUS | **Disabled**（2026-12-04 现场核验） | State=Disabled；LastTaskResult=267011（从未运行） |
| AUTONOMOUS_OPERATION_VERIFIED | **NOT_STARTED** | 任务从未真实触发；不以模拟替代 |
| LEARNING_BLEND_FORWARD_STATUS | **NOT_STARTED** | 现场读 `state/shadow/learning_blend/daily_state.json` processed_sessions=[]；首次真实运行将按 D 语义以有界帧补齐主账户已决策会话（12-01、12-02 起），其补齐条目为影子账本模拟记录、按会话独立标注 asof |
| CHAMPION_CHALLENGER_FORWARD_STATUS | **NOT_STARTED** | `state/learning/challenger.json` 不存在 |
| OPERATION_OBSERVATION_MODE | **NOT_ENTERED** | 首次真实自动运行验收后进入 ≥20 有效前向交易日观察 |
| NEXT_ACTION | 合并授权 → 冻结部署（启用包 §版本冻结部署）→ 签署 AUTH-C → `Enable-ScheduledTask` → 首触发验收 → 20 交易日观察 | 各步均为操作者动作，不代签 |

### 安全边界回执（未变动）

HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE=PROHIBITED；DeepSeek 启用（1000 次/$20 不变，月帽关闭）；AUTH-A 原限制不变；无真实券商订单；无伪造运营证据；调度全程 Disabled；本修复轮未触碰 `C:\shutu`（会话 hash 门全绿）。

---

# 以下为 readiness-gate 轮（2026-12-04/05）原报告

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
