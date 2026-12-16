# 2026-12-15 运营事故恢复与核查记录（指令 2026-12-15）

执行时间：2026-12-15 08:12–10:45 UTC（本地 +02:00）。全部只读取证；
生产未做任何终止/重启/写操作；生产保持 336f761。

## 1. 事故复核：两起"卡死"判定均不成立（指令§1 门槛未触发）

| 项 | 12-14 记录的判断 | 12-15 复核证据 | 结论 |
|---|---|---|---|
| ShutuR10Runtime PID 20008 | 存活 33h+ = 卡死 | pwsh 20008（12-14 00:00:02 起）→ venv 启动器 29488 → 真实解释器 **36572**（runtime.pid 正确记录）；heartbeat `last_tick_utc=2026-12-15T08:13:45Z`、`tick_index=1863`、`poll_state/view_latest` 同分钟刷新 | **连续运行模式，活着，非卡死** |
| ShutuR10Runtime 12-15 00:00 触发被拒 | 故障 | LastTaskResult `2147946720 (0x800710E0)` = IgnoreNew 拒绝重复触发 | **合法行为**（指令明示） |
| ShutuDailyRun PID 34548 | 锁心跳冻结于 06:59:54Z | active_run.lock `heartbeat_utc=2026-12-15T07:59:54Z`（较昨日采样 +1h，900s 节律持续）；evidence `status=RUNNING`、freeze_check exit 0 | **处于 run_production.ps1:453 的 900s 收盘等待循环**（等待今日 21:15 UTC），按当前代码设计"正常等待"，非阻塞 |
| 今日 23:30 晚间触发预测 | 大概率被拒 | 晨间实例将持有任务 Running 至 ~23:29 本地 | 属实，但为**设计缺陷**（§2 修复项），非今日事故 |

**处置**：无"已确认卡死"进程 → 不终止、不重启、不删锁、不重置账本。
今日 12-15 D-0 决策将由晨间实例在 23:15 本地（21:15 UTC 收盘+发布）后按
既有流程完成，与 12-14 实测一致（23:21 写入序列）。杀掉晨间实例反而制造缺口。

## 2. R10 综合分析停滞根因（指令§4）——输入饿停，管线按设计运行

分层证据（全部只读）：

- **行情采集**：正常。stream bars 至 12-14（`bars/2026-12-14.jsonl` 1.67MB，
  4490 bars 入、5770 累计持久化）；`coverage/2026-12-14.json` 在位；
  stream `STOPPED:SESSION_CLOSE`（正常夜间收市），phase=PRE_OPEN，
  0 transport errors、0 reconnects。日志尾部有 `getaddrinfo failed`
  DNS 瞬断记录（websocket 重连器自恢复，心跳计数无残留错误）。
- **信息采集**：正常。sources ledger：fed_press 12-14=94、12-15=30；
  gdelt 12-14=70、12-15=23；bea/bls 按发布周期 CADENCE_WAIT；
  **edgar：`NO_FETCHER_WIRED`（fail-closed 如实拒绝，配置缺口非故障）**。
- **事件去重**：正常且激进——12-12~14 的 fed_press 拉取（84/40/94 条）
  全部为已存事件重复，**存储零新增**。
- **分析触发**：`fired_windows` 仅 `2026-12-09T13:35`；最后一次分析
  `last_analysis_at=2026-12-11T16:10:50Z`（provenance REAL）。自该时刻起
  事件存储（105 条）**只新增 1 条**：`gdelt_doc-eceb5b74d96b`
  （12-15 03:30Z，INTERNATIONAL/MACHINE_CODED，非显著）。
  `_maybe_analyze`（runtime.py:1007）两路触发均要求新鲜 licensed 事件：
  12-12/13/14 每天 5 个窗口全部因 `fresh=[]` 静默跳过；无 MONETARY+
  OFFICIAL_PRIMARY 显著事件故即时触发路亦静默。**12-15 13:35 UTC 窗口起
  将自动恢复分析（fresh=1 已在位）**。
- **LLM 调用**：12-11 21:30:11Z 后零调用（无分析 → 无调用），预算
  $0.161356 / 上限 $20，余量充足；无失败调用记录。
- **进程阻塞**：无（tick 1863 连续）。

结论：§4 四分类归 **"无新合规信息"（12-12~14）+ 配置性缺口（edgar 未接线）**。
按指令要求未通过重复分析旧信息制造新鲜度；恢复判据=下一窗口的真实分析
（OBSERVING 至 13:35 UTC 后验证）。

## 3. 晨晚双触发（指令§2）——确认互斥阻塞，代码修复项

现状：同一任务两触发（06:30 / 23:30）+ IgnoreNew。06:30 实例在
`run_production.ps1:453` 等待至 21:15 UTC 后自跑晚间全流程（12-14 实测
23:21 完成日常链、23:30 晚间触发仅 NO_OP target=12-15）；23:30 触发
在晨间实例存活期间被 IgnoreNew 拒绝 → **晨间抢占晚间职责且互斥**。
修复（本分支 dev，冻结部署分离）：晨间同时段目标=当日且收盘未过 →
NO_OP 退出，等待循环删除；晚间 23:30 实例持有 D-0；错窗补跑（CATCHUP）、
交易日历、PIT 约束不动。

## 4. 运营数据复核（指令§6）

- **12-14 真实决策**：`daily_cycle_20261214_043002` = **NORMAL**，
  decision_asof `2026-12-14T21:21:11Z`（real_clock），13 stage 全 exit 0，
  status COMPLETED；`market_data_cutoff = 2026-12-11T21:00Z` 为
  **声明的 PIT 规则**（summary.timing.availability_rule："session close 于
  下一 session open 才 available——永不回填"），非缺陷；主账 target 全现金
  （ma_cross_trend，TREND_DOWN），12-11 PENDING 于 12-14 开盘执行 0 fills。
- **C 组首次两笔成交**：QQQ 5 @ 641.90 = 3,209.50 + SPY 15 @ 707.63 =
  10,614.45，费用 $2.00；cash 40,000−13,823.95−2.00 = **26,174.05 精确守恒**；
  按 12-14 收盘 mark（SPY 698.455 / QQQ 632.85，R10 bars 20:58Z）：
  持仓市值 13,641.08，**净值 39,815.13**（初始 40,000；波动 −184.88 +
  费用 −2.00 ≈ −0.47%）。**现金减少 13,825.95 = 建仓成本+费用，
  不是净值亏损** ✓（按指令更正口径）。
- **八账本完整性**：七影子 + 主账 conservation 复算 OK ×8、`cash ≥ 0` ×8、
  fill_log→positions 回放 OK ×8；processed_sessions 均含 12-14、
  均不含 12-12/13（周末纪律）✓。group_b 双簿未开账（各 40,000，0 fills）。
- **LLM 预算双口径精确配平**：
  - `llm_calls.jsonl`（**双消费者共享调用日志**，自 12-01 21:46Z）：
    169 行 = 159 行 R10（AUTH-B-R10）+ 10 行每日链（R4-AUTH-B）；
    billed 167 行、合计 **$0.144668**（≈"当前 169 次/$0.1447"）+ 2 cache-hit。
  - `budget.sqlite3`（**共享预算账本**，COMMITTED 180 行）actual 合计
    **$0.161356**（≈"历史 180 次/$0.161356"）。
  - 差额 = **11 行 / $0.016688**：预算账本独有的 14 行 dev 时代记录
    （11-29 ×1、12-02 ×13，$0.016905）− 1 条仅存在于 jsonl 的 12-01 21:46
    调用（$0.000217，ts±2s 内未找到 budget 双生行，如实记录）。
    两口径均为真实数据，统计对象与起始日期不同，**无账务差错证据**。

## 5. 自主恢复与验收状态（指令§7，如实口径）

| 验收项 | 状态 | 依据 |
|---|---|---|
| R10_RUNNING | **PASS** | tick 1863 实时、heartbeat 08:13Z、单实例锁 pid 36572 活跃 |
| MARKET_COLLECTION_RECOVERED | **PASS** | 今日会话已重开：phase=IN_SESSION、stream SUBSCRIBED/HEALTHY、tick 2379；`stream/bars/2026-12-15.jsonl` 在位。**勘误（12-16 裁决 §6）**：本文初稿"13:30 UTC 开盘"为报告笔误——美股冬令时 9:30 ET = **14:30 UTC**；运行时日历与会话逻辑无误，日历文件本身不含该错误 |
| DAILY_RUN_RECOVERED | **PASS** | 12-15 证据：COMPLETED exit 0、NORMAL、target 2026-12-15、decision_asof 21:30:03Z real_clock、cutoff=12-14T21:00Z（声明 PIT 规则）、13 stage 全 0、PENDING pending_open=1 REAL:DEEPSEEK；八账本 processed 均含 12-15。23:30 晚间触发无 evidence 文件=再度被 IgnoreNew 拒（晨间实例 23:30:15 收尾）——部署前最后一次 |
| MORNING_EVENING_NO_CONFLICT | **PENDING_DEPLOY** | §2 修复完成合并部署后验证 |
| LEDGER_INTEGRITY | **PASS** | §4 八账本三重复核 |
| SINGLE_INSTANCE | **PASS** | runtime.pid=36572 活跃；IgnoreNew 拒绝重复触发（0x800710E0）；VerifyOnly 门待补跑记录 |
| AUTO_RECOVERY_VERIFIED | **PENDING_DEPLOY** | §3 验证器日间巡检+受控恢复实现并部署后验证 |
| OPS_VERIFIER_HEALTHY | **PASS_WITH_SCOPE** | 12-15 00:20 正常运行并 exit 1=如实上报 ANOMALY（新鲜度 78.2h，见 §2 根因）；验证器行为正确 |

**R10 分析自愈实测（13:35 UTC 窗口后复核）**：`fired_windows` 新增
`2026-12-15T13:35`；`last_analysis_at = 2026-12-15T13:35:06Z`（窗口分秒
命中根因预测）；`analyzed_events` 103→104（新 gdelt 事件被消费）；
`assessment_latest.json` 15:35:11 本地重写。**§4 根因结论（输入饿停、
管线按设计运行）被实测确认；进程零干预恢复。**

安全边界未变：`HOLDOUT=SEALED`、`PAPER_WRITE=NOT_AUTHORIZED`、
`LIVE_TRADING=PROHIBITED`。本轮零 LLM 调用、零生产写入。

## 6. 后续（本分支 PR #41 内交付，冻结部署分离）

1. ✅ §2 晨晚双触发修复（2c01fe9）：晨间收盘前 NO_OP、晚间持 D-0、
   等待循环删除；契约测试迁移（wrapper 永不 Start-Sleep、冻结门单调用点）。
2. ✅ §5 成交时缩量 + 订单终结（2c01fe9）：`apply_mock_fill` 按
   `floor((cash−fee)/成交价)` 缩量成交可负担部分；余量经
   `cancel_order`（fence monotonic epoch）终结为 CANCELLED，一笔都
   买不起时阻断+终结——不再产生 ACKED 僵尸单；A3 原阻断测试按指令
   迁移为缩量契约。
3. ✅ §5 研究证据有效视图（51f27ae，操作者指定口径）：`load_research_history`
   的条目按已验证替代登记带 `superseded` 标注（旧判定原样保留、只附
   替代事实），AI 提示与下游报告共用该有效视图；篡改整体拒绝不变。
4. ⏳ §3 验证器日间巡检 + 受控自动恢复：**下一会话交付**（操作者 12-15
   批准）。需先完整读 `C:\shutu\ops_local\verify_business_state.ps1`
   （38KB，v1.0.0，repo 外冻结部署）及其 30KB 测试，源码收编进 repo
   作真源，再加 `-QuickCheck` 日间模式 + 明确安全条件下的受控恢复
   （有限重试/退避/次数上限/单实例核查/事故证据；授权失败、风控违规、
   账本不一致、未知订单态、状态损坏一律 fail-closed；正常等待/无交易日/
   NO_OP 不触发误重启）。
5. 合并与部署顺序（阈值先声明后执行，12-16 裁决 §2/§3 确认）：head 双平台 CI 绿 →
   **本地全量回归**（今晚生产链完成、隔离锁变陈旧后）→ 自动合并 →
   main CI 通过后才部署 → 安全窗口内重冻结/任务版本同步/单实例验证/
   账本核查（不限具体分钟）→ 次晨核验验收项转 PASS。

## 7. 2026-12-16 运营部署补充裁决（落档与执行状态）

| # | 裁决 | 执行状态 |
|---|---|---|
| 1 | 不干扰 336f761 现行实例，保留 12-16 正常 D-0 | ✓ 今日实例未触碰，D-0 今晚按旧流程完成 |
| 2 | head 双平台 CI + 本地全量回归 → 自动合并；main CI 通过后才部署 | head CI 绿；本地回归今晚锁陈旧后执行 |
| 3 | 安全窗口内重冻结/任务版本同步/单实例验证/账本核查，不限分钟 | 按 §6 第 5 条 runbook 执行 |
| 4 | MORNING_EVENING_NO_CONFLICT：次日晨间 NO_OP 实测 + 晚间独立 D-0 后才 PASS | 维持 PENDING_DEPLOY，判据照此执行 |
| 5 | 成交金额 vs OMS/Broker/账本一致性，关注 CANCEL_PENDING 与余量终结 | 12-15 复核：conservation ×8 + 持仓回放 ×8；C 组 broker_event_seq=4/intent_seq=2 自洽；**全状态文件 0 个 CANCEL 状态**（新终结路径部署后才有；烟雾测试已验证 CANCELLED 终态）。不强制产生交易 ✓ |
| 6 | 冬令时开盘核查 | **报告笔误**（13:30→14:30 UTC 已勘误）；运行时日历/会话逻辑无错 |
| 7 | OpsVerifier 日间巡检+受控恢复：完成功能，未实际验证保持 PENDING | 已批准下一会话实施（方案存档）；AUTO_RECOVERY_VERIFIED 维持 PENDING |
| 8 | Cash V2 替代证据=有效研究依据；旧统计标注历史口径 | ✓ B2 有效视图带 `superseded` 标注 + SUPERSESSION_DISCLOSURE（HIST-EXP-UNVERIFIED 在位）；历史 20 条判定保留原值 |
| 9 | 2027 日历 + AUTH-A/C 续期纳入 12-20 前统一核查，未授权不自行展期 | **基线已核**：AUTH-A-CONTINUOUS-20261130 scope end **2026-12-31**（6/日）；日历 `nyse-2026-current-operator-v1` valid_until **2026-12-31**、无 2027 会话。2027-01 首个会话起链将 fail-closed BLOCKED——两项均须操作者签批（操作者专属），列为 12-20 前最高优先 |

## 8. 2026-12-16 最终运营裁决（落档）

1. runbook（回归→双 CI→自动合并→main CI→受控部署）**无需再请求合并批准**；
   部署后以实测晨间 NO_OP + 晚间独立 D-0 验证调度修复（MORNING_EVENING
   判据不变）。
2. §3 验证器日间巡检 + 受控自动恢复照授权完成；**严格区分**：正常运行 /
   数据源静默（合法 CADENCE_WAIT、无新信息）/ 可恢复异常（进程异常退出、
   可确认卡死、可恢复网络、无写入者残留锁）/ 必须人工的安全异常（授权、
   风控、账本、未知订单态、状态损坏）。
3. **授权有效期盘点（12-16 只读）**：
   - AUTH-A-CONTINUOUS-20261130：verifier 台账 expires **2027-12-31**
     （2026-12-12 已签 `AUTH-A_C_RENEWAL_SIGNED_2026-12-12.md`）；
   - AUTH-C-UNATTENDED-OPS-20261205：expires **2027-12-31**（同上）；
   - **差异待操作者确认**：机器可读 scope 记录
     `C:\shutu\secrets\continuous_data_authorization_record.json` 仍为
     end=2026-12-31——签署（2027-12-31）与落地（2026-12-31）不一致，
     2027-01-01 起链会 BLOCKED。若 12-12 签署即为有效授权，需把 scope
     记录同步至 2027-12-31（仅落地已签范围，**不自行扩大、不自行签署**，
     等待操作者确认后执行）；
   - AUTH-A-RT（stream iex，两批）：end **2027-03-08**，按 14 天提醒前置
     约需 2027-02 中旬续期材料；
   - 其余信息源授权（fed_press/gdelt/edgar/bea/bls，auth_states.json）：
     schema 无顶层 scope.end，下会话逐源盘点。
4. 2027 交易日历：待备（交易日/半日/节假日/夏冬令时），**不得凭记忆手写**，
   以 NYSE 官方日历为准（source_refs 已在 configs/current_calendar.yaml）；
   valid_until 同步延长需操作者确认。
5. 裁决完成后**结束集中软件开发，进入长期自主运营**：重点转自主策略研究
   与验证、自适应学习与策略竞争、真实前向模拟表现、AI 独立增量价值、
   运行稳定性与安全自动恢复；保留有效架构、清理无用代码、不钻牛角尖、
   不重复开发。
6. **常设授权变更**：正常运营与自主研究不再需要操作者逐轮批准；仅实际
   安全异常、授权变更、重大业务决策时请求人工介入。

