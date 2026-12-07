# Cockpit V2 验收后运营缺陷收口 实施计划 (2026-12-07)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 12-07 首次自动运行暴露的 `learning_blend_shadow` 缺陷(消除 PARTIAL 链),补齐 §5 授权缺口处理、§4 时序/行情核对、§6 Cockpit 数据一致性,并以真实证据收口。

**Architecture:** 生产运行于冻结工作树 `C:\shutu\ops_repo`(主仓库的 detached worktree @ `e7e8171`,WinPS 5.1 完整路径启动,`-ExpectedRepoSha` 冻结门)。所有代码修复在本开发 worktree(branch `repair/r4-research-integrity-learning` 基础上开新分支)完成 → PR → CI 绿 → **用户批准后**重冻结部署(禁用任务 → ops_repo 切换到新 main sha → 更新任务动作令牌 → VerifyOnly → 启用)。修复最小化:复用现有状态机,`TargetPortfolio` 精确等值校验**不放宽**。

**Tech Stack:** Python 3.13 (pydantic 2.14.4 严格契约), pytest, WinPS 5.1 (Task Scheduler), ECharts (本地 `echarts.min.js`)。

**Spec:** 用户工作单"Cockpit V2 验收及运营缺陷收口"(2026-12-07,8 节);现场证据见本计划"事实基线"。

## ⏰ 截止时间(硬约束)

- AUTH-C 停止条件 #5:连续 3 个交易日 PARTIAL 即停。**12-07 已是第 1 天(PARTIAL)**。
- **重冻结部署最迟 2026-12-09 06:30 (+02:00) 前;目标 2026-12-08 06:30 前**。
- 若用户审批晚于 12-08 06:30:当日触发仍跑旧代码(第 2 个 PARTIAL,不致命),部署获批后立即执行。

## 事实基线(现场侦查结论,计划以此为准)

| 项 | 实测(2026-12-07 查询) |
|---|---|
| 调度任务 | `\ShutuDailyRun` **State=Ready(未停用)**;运行宿主=**PS 7.7.0 绝对路径** `C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe`(12-06 rider 批准,WinPS 晨间修复同日被取代——重部署**不得**改回 WinPS);LastRunTime=2026-12-07 06:30:01;LastTaskResult=**7 (PARTIAL)**;NextRunTime=2026-12-08 06:30;MissedRuns=0 |
| 触发史 | 12-05:任务 10:26 才部署(Enablement 在 AUTH-C 签署后),06:30 触发时点已过 → 无运行(合规);12-06:真实触发,exit 0x80070002(pwsh 裸名解析失败)→ 当日两次批准修复:晨间 WinPS 5.1 完整路径,**同日被操作者裁决取代为 PS7 7.7.0 绝对路径**(AUTH-C rider 在案,现行有效);12-07:经 PS7 绝对路径真实触发成功,PARTIAL exit 7 |
| PARTIAL 根因 | blend 12-01 会话成功;12-02/12-03 会话 `TargetPortfolio` 校验拒绝:权重和 `1.000000004`(4e-9 残差);次因 challenger `repo_root=None` → `os.fspath(NoneType)`(fail-soft) |
| 残差来源 | `blend.py:build_blend_decision` 腿未按 `WEIGHT_QUANTUM`(1e-8)量化 → 冻结为 pending 后 `_pending_to_decision` 现金按 8 位量化,**向上舍入** +4e-9(rebalance.py 已声明"权重必须是 1e-8 倍数"契约,blend 违反之) |
| V75 参数 | `versions.json` 75 个版本,最新 `496489236af3a3eb`(12-01 blend 正常消费了它,证明参数消费路径本身健康) |
| LLM 全局账本 | `C:\shutu\state\llm\budget.sqlite3` **14 行,SUM(actual_cost_usd)=0.016905 精确吻合**:1 行 legacy(cline 11-28)+ 6 行 R7 round1(12-02 08:06)+ 6 行 R7 round2 + 1 行生产 12-01;`llm_calls.jsonl`(2 行)只是生产运行日志 |
| §5 授权缺口 | `provider_activation.yaml` 书面 scope **仅限 Fed 新闻稿文本**;R7 两轮 12 次真实调用(市场结构研究提示词)不在书面范围内 → 缺口证实;12-01 周期报告 `llm_participation=NONE`(纯模板);$20.00 是激活文件中"operator-corrected from $2.00"的修订值,**`auth_states.json` 的 $2.00 文本已过期** |
| §4 行情 | 12-03 已采集并入 merged `production_20261207_043002`(1598 行,missing=[]);**12-04 并非数据源缺失,而是 AUTH-C"逐日、每运行一采集"节奏下尚未到期**(12-08 运行采集);AUTH-A 计数器 `C:\shutu\state\market_data\daily_requests.sqlite3`(12-07 用 2/6) |
| T-1 节奏 | **在现行授权(每运行一采集、每日一触发)下,稳态为 D-2(永续 CATCHUP)**——回补队列 12-04+12-07 两天,每日清 1、日历进 1,永不收敛;严格 T-1 需要授权修订(单次运行多会话采集,日帽 6 GET 不变)→ 作为裁决项呈报,不擅自改 |
| worktree 依赖 | 生产**不**依赖临时 worktree:运行入口 `C:\shutu\ops_repo`(主仓库 gitdir 的 worktree);但 (a) 删除主仓库 `.git` 会毁冻结树,(b) `scripts/migrate_r7_budget.py:11` 硬编码临时 worktree 路径(一次性迁移工具,已用完) |
| 冻结门 | `-ExpectedRepoSha e7e8171`;漂移 → BLOCKED(5) = AUTH-C 停止条件 #4 → 重部署必须"先禁用→切换→验证→再启用"原子化 |

## Global Constraints(每个任务隐含遵守)

- HOLDOUT=SEALED;PAPER_WRITE=NOT_AUTHORIZED;LIVE_TRADING=PROHIBITED。
- `TargetPortfolio` 权重和精确等值校验**不得放宽**(钱安全边界,AGENTS.md 规则 6)。
- 不手工触发 `\ShutuDailyRun`;任务动作/状态变更仅在 Task 10 且获用户批准后。
- 冻结树 `C:\shutu\ops_repo` 内除 Task 10 批准的部署步骤外零写入;生产 state/runs/data 只读,重放验证一律在临时沙箱。
- 严禁补造历史决策/成交;未按时生成的决策不入前向有效性证据(生产证据树已带 `research_admitted=false` + admission_blockers,保持不拆)。
- PARTIAL 不得标成 COMPLETED;零分母报 INCONCLUSIVE;提交仓库的运营证据一律用 sanitized 副本(SID 等)。
- 完整 pytest 会重写 3 个已提交 M2 证据日志(已知问题):提交前 `git checkout -- <被重写文件>` 还原;Windows 下 pytest 重定向丢失"N passed"尾行,以退出码为准。
- 一个职责一个正式实现;清理被替代代码时保留历史证据。
- 测试勿在 06:30 前后运行(conftest 会在 `active_run.lock` 新鲜时拒绝 pytest 会话——这是生产保护,不是障碍)。

## Review Focus(规格隐含但无任务测试覆盖、最可能咬人的五类输入)

1. **量化不改变经济含义**:腿量化到 1e-8 后现金必须精确吸收残差且 ≥0(杠杆拒绝路径必须保留);测试:Task 2。
2. **重放不重复入账**:blend 12-01 已入账的 pending 在 12-02 重放中只执行一次(幂等);测试:Task 2 幂等用例 + Task 3 沙箱重放。
3. **冻结门原子性**:任务绝不能在 ops_repo 与任务令牌不一致时触发(BLOCKED=停止条件);由 Task 10 的"禁用优先"顺序保证,无自动化测试 → 列为本聚焦项,靠检查单。
4. **证据诚实性**:账本对账(14/$0.016905)必须三方一致(budget.sqlite3 / 运行日志 / Cockpit 显示);auth_states.json 的 $2.00 过期文本用"修正注记"而非改写历史;测试:Task 6 纯函数单测。
5. **时序分类不混淆**:CATCHUP 有界 asof、行情可用时间、真实墙钟必须分字段呈现,绝不互相冒充;测试:Task 6 纯函数单测(Task 5 文档核对)。

---

### Task 1: §2 调度实况核验 + 既有证据入库(docs-only)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_scheduling_reconciliation/RECONCILIATION.md`
- Create: `artifacts/evidence/ops/2026-12-07_scheduling_reconciliation/task_query_20261207.sanitized.json`(Get-ScheduledTask/Get-ScheduledTaskInfo 输出,免 SID)
- Commit(已存在未跟踪): `artifacts/evidence/ops/2026-12-05_readiness_gate/` 3 个未跟踪文件(AUTH-C 正式批准回执、deployment_executed_20261205.json、task_definition_before_freeze_deployment.xml)、`artifacts/evidence/ops/2026-12-06_first_trigger_failure/` 5 个未跟踪文件、`artifacts/evidence/ops/2026-12-07_first_autonomous_run_acceptance/ACCEPTANCE_20261207.md`
  - **提交前逐个检查敏感信息**(SID/密钥);已有 `.sanitized` 版本的目录优先提交 sanitized 副本,原始文件保持未跟踪(local-only 纪律,与 12-05/12-06 先例一致)

**Interfaces:** Produces: 调度叙事(12-05 部署未触发 / 12-06 触发失败已修复 / 12-07 真实触发 PARTIAL)供 Task 8 总报告与 Cockpit schedule 块引用。

- [ ] Step 1: 现场查询(本计划侦查已完成,落盘存档):`Get-ScheduledTask`/`Get-ScheduledTaskInfo` 输出写入 `task_query_20261207.sanitized.json`
- [ ] Step 2: 写 `RECONCILIATION.md`:12-05/12-06/12-07 三日触发来源与结果对照表;Operational 历史日志 IsEnabled=False 的披露(触发证据 = Task Info + 运行目录时间戳);结论"任务未被停用,无需恢复授权"
- [ ] Step 3: `git add` 上述文件并提交 `docs(evidence): scheduling reconciliation 12-05..07 + 12-06/12-07 evidence archival`

### Task 2: blend 权重残差修复(TDD,§3 主因)

**Files:**
- Modify: `src/trading_lab/strategy_learning/blend.py:139-151`(`build_blend_decision`)
- Modify: `src/trading_lab/business/daily.py:186-196`(`_pending_to_decision`)
- Test: `tests/realops/test_learning_blend.py`(追加)
- Test: `tests/business/test_daily.py`(追加)

**Interfaces:**
- Consumes: `rebalance.WEIGHT_QUANTUM = Decimal("0.00000001")`(已存在;rebalance.py docstring 已声明本契约:"weights must be multiples of it so allocation + cash sums to exactly 1 downstream")
- Produces: `build_blend_decision(...)` 返回的 `TargetPortfolio` 满足 `sum(a.weight) + cash_weight == Decimal(1)` **精确成立**(腿先量化,现金=精确残差);`_pending_to_decision` 同样保证。两者签名不变。

- [ ] Step 1: 写失败测试 `test_blend_target_sums_to_exactly_one`:`tests/realops/test_learning_blend.py` — 用 12-07 真实失败值复现:blend_weights `{"B1_buy_hold_50_50": 0.349225, "long_trend_200": 0.005605, "vol_target_10": 0.64517}`、构造 applied_weights 使 Σ 超出 8 位精度(如 `Decimal("0.7357358641")` 类输入),断言返回 target 的 `Σallocation + cash_weight == Decimal(1)` 且 `cash_weight >= 0`
- [ ] Step 2: 写失败测试 `test_pending_to_decision_quantizes_legs_exact_residual`:`tests/business/test_daily.py` — pending.allocation 携带 >8 位精度权重字符串(复现 1.000000004 场景),断言重建 target 权重和精确等于 1、腿值均为 1e-8 倍数
- [ ] Step 3: 运行两个测试,确认 FAIL(现代码产 1.000000004)
  Run: `python -m pytest tests/realops/test_learning_blend.py tests/business/test_daily.py -k "exactly_one or quantizes_legs" -x -q`
  Expected: FAIL(ValidationError: got 1.000000004)
- [ ] Step 4: 实现——`blend.py build_blend_decision`:腿(`applied_weights` 或 exposures)逐个 `.quantize(WEIGHT_QUANTUM)`(borrow `rebalance.WEIGHT_QUANTUM`;同包导入,无架构违规),`invested = Σ量化腿`,`cash = Decimal(1) - invested`(Decimal 减法天然精确,不再二次 quantize);负现金拒绝路径保留。`daily.py _pending_to_decision`:`kept` 值逐个 quantize(1e-8)后,`cash = (Decimal(1) - Σkept)` 去掉 `.quantize(...)` 包裹(已精确)。不动 `TargetPortfolio` 契约。
- [ ] Step 5: 重跑 Step 3 命令,Expected: PASS;再跑全量相关套件 `python -m pytest tests/realops/test_learning_blend.py tests/business/test_daily.py -q`,Expected: 全绿(退出码 0)
- [ ] Step 6: Commit `fix(learning-blend): quantize legs at 1e-8 so allocation+cash sums to exactly 1 (12-07 PARTIAL root cause)`

### Task 3: challenger `repo_root=None` 修复(TDD,§3 次因)

**Files:**
- Modify: `scripts/run_learning_shadow.py:173-179`(调用 `run_challenger_evaluation` 处)
- Test: `tests/realops/test_learning_blend.py`(追加)

**Interfaces:**
- Consumes: 模块级常量 `REPO_ROOT`(`run_learning_shadow.py:38`,生产=ops_repo 根)
- Produces: 无 `--repo-root` 时 challenger 收到 `repo_root=REPO_ROOT`(Path),不再传 `None`

- [ ] Step 1: 写失败测试 `test_challenger_receives_repo_root_by_default`:monkeypatch `run_challenger_evaluation` 捕获 kwargs,调 `main(["--snapshot-dir", tmp, "--asof", "<aware-iso>", "--skip-degradation", ...])`(versions 指向含一条版本的临时 register),断言捕获的 `repo_root == REPO_ROOT`
- [ ] Step 2: 运行确认 FAIL(现值为 None)
  Run: `python -m pytest tests/realops/test_learning_blend.py -k "receives_repo_root" -x -q`
- [ ] Step 3: 实现:`repo_root=Path(args.repo_root) if args.repo_root else REPO_ROOT`(一行;`challenger.py` 签名与语义不动)
- [ ] Step 4: 重跑 PASS;提交 `fix(learning-shadow): default challenger repo_root to the script's repo (no more fspath(None) fail-soft)`
- [ ] Step 5(§3 沙箱重放验证,零生产写入):把 `C:\shutu\state\shadow\learning_blend` 复制到临时目录,以生产 merged `production_20261207_043002`(只读)+ 沙箱 state-root 依次重放 `--asof 2026-12-02T14:30:00+00:00`、`2026-12-03T14:30:00+00:00`(均 `--today 2026-12-03`),断言:两会话 exit 0、`wrote=true`、`ledger_ok=true`、challenger 无 error、12-01 pending 在 12-02 重放中恰好执行一次(fills/refusals 与沙箱账本一致)。命令与输出存入 `artifacts/evidence/ops/2026-12-07_blend_fix_replay/`
- [ ] Step 6: Commit 重放证据 `docs(evidence): blend fix sandbox replay 12-02/12-03 — exits 0, ledger_ok`

### Task 4: §5 DeepSeek 研究授权审计 + 暂停执行 + 最小补充方案(docs-only)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/AUTH_B_R7_scope_audit.md`
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/AUTH_B_R7_scope_rider_DRAFT.md`(待账户所有者签署的草案,**不代签**)

**Interfaces:** Produces: 审计结论(供 Cockpit provider_activation 块注记,Task 6f)与 14 次调用对账表(供 Task 8)。

- [ ] Step 1: 写审计:scope 书面文本(仅 Fed 新闻稿)vs R7 round1/round2 12 次真实调用(市场结构研究,budget.sqlite3 note 字段溯源)→ 缺口成立;12-01 周期 `llm_participation=NONE`;现有调用 $0.016471 + legacy/生产 $0.000434 = $0.016905 精确;**本会话起暂停一切新增 R7 真实 LLM 调用**(运营纪律记录;调度链本就不跑 R7,无需代码闸门——如需硬闸门另提申请)
- [ ] Step 2: 起草最小授权补充(AUTH-B-R7 rider 草案):追溯承认 12-02 两轮 12 次调用的研究范围,或宣布其仅作历史证据不再延续——**两个选项并列,由用户裁决**;DeepSeek 保持启用、月帽关闭、$20/1000 不变;正常 Fed 信息分析不受影响
- [ ] Step 3: 修正注记:在 `C:\shutu\state\llm\auth_states.json` 的 basis 追加 `correction_note`(不删除/不改写原 $2.00 文本):$20.00 为 operator-corrected 值,依据 = provider_activation.yaml 修订 + AUTH-C 记录;该文件是生产 state(不在冻结树),写入属合法运营记录维护
- [ ] Step 4: Commit(sanitized)`docs(ops): R7 research authorization audit — scope gap confirmed, pause ordered, rider drafted`

### Task 5: §4 时序与行情完整性核对(docs + 只读验证)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/TIMING_AND_DATA_RECONCILIATION.md`

**Interfaces:** Produces: 五类时间字段分类表(供 Task 6 Cockpit taxonomy 显示)与 T-1 节奏裁决项(供 Task 10 一并呈报)。

- [ ] Step 1: 逐项核对并记录:12-03 bars ∈ merged `production_20261207_043002`(merge.log 已证 1598 行 missing=[]);12-04 状态 = **按授权节奏未到期**(非源缺失),预计 12-08 运行采集;12-03 决策(dcy-685ffa1bb60c527a)pending 12-04 开盘执行——12-04 开盘已过,执行将发生在 12-08 运行、按 12-04 历史开盘价模拟成交,MOCK/admission-blocked 标签全程,**不入前向证据**(与 12-02→12-03 先例同语义,如实披露)
- [ ] Step 2: 五类时间对照表(以 12-07 运行为例):实际运行 06:30:01+02:00 / 行情可用(basis=prev_bar_available_at, 12-02T21:00Z cut)/ 研究历史 asof(12-03T14:30Z 有界)/ 决策生成时刻(同 asof,决策瞬时有界披露)/ 模拟执行时刻(pending@next-open 语义)
- [ ] Step 3: 只读验证 AUTH-A 计数器(`daily_requests.sqlite3` mode=ro:12-07 used=2/6)与 updates/merged 目录链完整性(20261207_043002 清单)
- [ ] Step 4: T-1 节奏结论(写入报告):现行授权下稳态 D-2 永续 CATCHUP;严格 T-1 需授权修订(单运行多会话采集 ≤6 GET/日)——裁决项转 Task 10;**不擅自改采集节奏,不补造任何会话**
- [ ] Step 5: Commit `docs(ops): timing taxonomy + data reconciliation — 12-04 not-yet-due (by authorized pacing), T-1 requires pacing amendment`

### Task 6: §6 Cockpit 数据一致性(P1)

**Files:**
- Modify: `cockpit/blocks_data.py`(`build_hero:47` `build_run_status:136` `build_schedule:265` `_account_metrics:364` `build_accounts:382`)
- Modify: `cockpit/blocks_ops.py`(`build_deepseek:30` `build_data_quality:136` `build_alerts:321`,新增 `build_ops_quality`)
- Modify: `cockpit/discovery.py`(新增 production 证据树聚合的 discover 函数)、`cockpit/metrics.py`(新纯函数)、`cockpit/page.py`(告警置顶、details 默认折叠核查)
- Modify: `cockpit/generate.py`(sources 装配新块)
- Regenerate + Commit: `cockpit/index.html`、`cockpit/schedule_snapshot.json`(`refresh.ps1 -RepoCopy` 产出)

**Interfaces:**
- Consumes: Task 1 调度叙事、Task 4 审计注记、Task 5 时间分类;`budget.sqlite3`(mode=ro,`discovery.py` 已有 SQLite mode=ro 先例);`runs/production/evidence/acceptance_evidence_*.json` 逐日证据
- Produces: 页面满足 §6 八项(见下);纯函数(权重汇总、准时率计算)可单测

§6 八项 → 落点:
- [ ] Step 1(统一时间截面):`_account_metrics`/`build_accounts` 所有净值、收益率、持仓、现金**钉在最新 cycle summary 的同一 asof/cut**,页面角落显示该截面时间戳;不再混用文件 mtime
- [ ] Step 2(行情快照对账):`build_data_quality` 增加一行:merged manifest 末会话 vs updates 账本 vs AUTH-A 计数器(day_requests.sqlite3 mode=ro)三方一致;不一致→告警
- [ ] Step 3(调度实时+查询时间):`build_schedule` 显示 `query_utc`(snapshot 已带,确认渲染)+ "快照生成于"标签;说明生产 Cockpit 每日 06:30 随运行重生成
- [ ] Step 4(PARTIAL 顶部告警):`build_alerts` 从最新 `acceptance_evidence_*.json` 读 `status/failed_optional_stages`,PARTIAL/子任务失败→页面顶部横幅(page.py 块顺序:alerts 提到 hero 之下)
- [ ] Step 5(真实运行质量):新 `build_ops_quality`(数据来自 production evidence 树):按时运行率(NORMAL/NO_OP 占比)、延迟补跑次数(CATCHUP 计数)、异常次数(ABORTED/BLOCKED/失败可选阶段),全部带分母,零样本报 INCONCLUSIVE
- [ ] Step 6(worktree 依赖披露):ops 块一行:生产=冻结 worktree `C:\shutu\ops_repo`(主仓库 gitdir 链接),不依赖临时 Claude worktree;主仓库 `.git` 为冻结树依赖
- [ ] Step 7(DeepSeek 对账):`build_deepseek` 改为直读 `budget.sqlite3` SUM(mode=ro),显示 14/$0.016905 + authorization_ref + scope 摘要 + R7 缺口注记(Task 4)+ $2→$20 修正注记
- [ ] Step 8(技术详情默认折叠):审计 page.py/blocks 的 `<details>`:技术性详情(命令行、哈希、日志路径)一律默认折叠,结论性内容保持展开
- [ ] Step 9: 新纯函数单测(准时率/对账聚合,零样本→INCONCLUSIVE 分支),RED→GREEN
- [ ] Step 10: `pwsh -File cockpit/refresh.ps1 -NoOpen -RepoCopy`(开发 worktree 流程);离线验证:`grep -E "https?://" cockpit/index.html` 仅允许锚点/注释,`echarts.min.js` 本地存在;人工打开 file:// 目验(截图可选)
- [ ] Step 11: 全绿后 Commit `feat(cockpit): §6 consistency — unified time cross-section, ledger reconciliation, PARTIAL top alert, ops quality, collapsed tech details`

### Task 7: §7 R6–R7 七个 PASS 候选独立准入评估(P1,离线、零 LLM)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/R6_R7_PASS_admission_assessment.md`
- Append: `artifacts/evidence/r7/registry/experiments.jsonl`(append-only,记录评估行)

**Interfaces:**
- Consumes: `artifacts/evidence/r7/registry/hypotheses.jsonl`(哈希链注册表,只读;round1 3 PASS + round2 4 PASS = **7 个 PASS 候选**)
- Produces: 每候选独立准入结论(ADMISSION_NOT_RELEASED / PIT_ASSUMED_NOT_VERIFIED 等既有阻断因子逐个核对);无晋升

- [ ] Step 1: 从 registry 提取 7 个 PASS 候选(hypothesis_id、因子、OOS 证据路径)
- [ ] Step 2: 按现有准入阻断清单逐候选评估(全部为确定性核对:许可、PIT、admission 发布状态——不新增 LLM 调用),如实记录每个候选的阻断因子与解除前置条件
- [ ] Step 3: 结论:全部维持 NOT ADMITTED(现行授权下无解除路径);前向竞争待 blend 修复经真实运行验证后按 Champion–Challenger 既有机制开展(PENDING_FORWARD,诚实标注)
- [ ] Step 4: Commit `docs(research): R6-R7 7 PASS candidates admission assessment — none admitted, promotion prohibited`

### Task 8: §8 总收口报告(docs-only)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/CLOSURE_REPORT.md`

- [ ] Step 1: 汇总 Task 1-7 证据:§2 调度叙事(含 Operational 日志禁用披露)、§3 根因+修复+沙箱重放证据(生产效果标注 PENDING_FORWARD,由 12-08 真实运行闭环)、§4 时间分类+T-1 裁决项、§5 授权缺口+暂停+rider 待签、§6 八项核对表、§7 评估结论
- [ ] Step 2: 明确"下一次验收"判据:**真实自动运行证据**(12-08/12-09 触发的 acceptance_evidence_*.json 显示 COMPLETED + blend 会话 wrote=true),而非截图/单测
- [ ] Step 3: Commit `docs(ops): 2026-12-07 defect closure report`

### Task 9: PR + CI

- [ ] Step 1: 新分支 `repair/ops-defect-closure-20261207`(自当前 HEAD;现有未合并 docs 提交随之携带),推送
- [ ] Step 2: PR → CI 绿(双平台);若红,修复后重推;**不合并**(合并属 Task 10 部署门的一部分,需用户批准)
- [ ] Step 3: 提交前检查:被 pytest 重写的 3 个 M2 证据日志已还原(git status 确认无其改动)

### Task 10: ⛔ 重冻结部署门(仅获用户明确批准后执行)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-07_defect_closure/redeployment_20261207.sanitized.json`(部署回执)

**Interfaces:**
- Consumes: 已合并的 main 新 sha(`git rev-parse --short`);`AUTH_C_ENABLEMENT_PACKAGE.md` 操作者步骤
- Produces: 任务动作令牌更新为新 short sha;冻结门在新代码上 PASS

原子顺序(违反任一步可能触发 AUTH-C 停止条件 #4/#5):
- [ ] Step 1: 呈请用户批准(附:merge 方式、新 sha、部署步骤清单、T-1 节奏裁决项、AUTH-B-R7 rider、Operational 日志是否启用)
- [ ] Step 2: 批准后:merge PR(true merge)→ main CI 确认绿
- [ ] Step 3: **先禁用任务**(`Disable-ScheduledTask`)并记录
- [ ] Step 4: `git -C C:\shutu\ops_repo` 切换 detached 到新 main sha(从主仓库对象库;操作前后 `git status --porcelain` 必须为空);冻结 venv 复用(依赖未变,VerifyOnly 会验证 python 存在)
- [ ] Step 5: `Set-ScheduledTask -TaskName ShutuDailyRun -Action (New-ScheduledTaskAction -Execute "C:\Users\jabin\AppData\Local\Microsoft\WindowsApps\Microsoft.PowerShell_8wekyb3d8bbwe\pwsh.exe" -Argument "-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha <新short sha>")`(宿主保持 12-06 rider 批准的 PS7 绝对路径,仅换 `-ExpectedRepoSha` 令牌——改回 WinPS 属未授权的宿主变更)
- [ ] Step 6: `VerifyOnly -ExpectedRepoSha <新short sha>` 必须 exit 0、12 项预检全 True、零写入;记录派生目标会话(应为 2026-12-04)
- [ ] Step 7: 重新启用任务(`Enable-ScheduledTask`);确认 State=Ready、NextRunTime 不变
- [ ] Step 8: 写部署回执(sanitized)+ AUTH-C rider 记录(新 sha 绑定);Commit `docs(ops): redeployment gate executed per operator approval`

## Self-Review 结论

- **覆盖**:工作单 §1(无需动作:现有 UI 保留)/§2(Task 1)/§3(Task 2+3)/§4(Task 5)/§5(Task 4)/§6(Task 6 八项逐一)/§7(Task 7)/§8(Task 8+清理)全部有任务;清理 = migrate_r7_budget.py / migrate_legacy_llm_budget.py 移入 `scripts/maintenance/` 并加"一次性已完成,路径硬编码属历史"头注(并入 Task 8 提交,不删文件以保迁移溯源)。
- **步骤可执行性**:所有修复点均有精确文件:行号与签名;算法仅量化规则一处,已写明。
- **类型一致**:`WEIGHT_QUANTUM`、`REPO_ROOT`、`build_ops_quality`、`discover_*` 命名前后一致。
- **比例**:计划 ≈ 规格的 1.5 倍,无代码转写。
- **已知取舍**:§3 的"生产链路验证"只能由 12-08 真实运行闭环(诚实标注 PENDING_FORWARD);§6 截面/对账的具体呈现细节留给实现者在模块内选择,验收以八项核对表为准。
