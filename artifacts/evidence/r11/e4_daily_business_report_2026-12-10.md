# Shutu AI Trading Lab — 每日业务报告（E4）

- 报告日期：2026-12-10（报告日期按 UTC 日选取（r10 runtime 心跳/视图均为 UTC 记录）；生产链记录使用其内嵌的 ET 会话日（asof_date/session_date），按记录原样引用。）
- 生成时间（UTC）：2026-12-10T09:31:57+00:00
- 数据边界：{'AI_PROVIDER': 'REAL:DEEPSEEK:deepseek-chat (budget=$20.00, cap=1000 calls)', 'BROKER_BEHAVIOR': 'MOCK_ONLY', 'EXECUTION_BACKEND': 'FAKE_BROKER', 'data': 'OFFLINE_LOCAL_SNAPSHOT_ONLY', 'performance': 'MOCK_ACCOUNT_ONLY — never backtest equity, never strategy effectiveness'}
  - AI_PROVIDER = REAL:DEEPSEEK:deepseek-chat (budget=$20.00, cap=1000 calls)
  - BROKER_BEHAVIOR = MOCK_ONLY
  - EXECUTION_BACKEND = FAKE_BROKER
  - data = OFFLINE_LOCAL_SNAPSHOT_ONLY
  - performance = MOCK_ACCOUNT_ONLY — never backtest equity, never strategy effectiveness
- 溯源规则：每个数字括注来源文件；缺失一律 `MISSING（原因）`，不推断、不补齐。
- 推算声明：标注 **推算（重构）** 的数字是由记录字段直接相减/求均值得到的派生值；其余均为记录原文。

## 1. 市场发生了什么

- 融合视图状态：assessment_status=PRESENT；connection=STALE；生成于 2026-12-10 09:31:07.728243+00:00 （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\r10_state\runtime\view_latest.json）
- 市场读数（系统原文）：Synthesis over 3 licensed outcome(s) from fed_press, gdelt_doc: majority per-asset read SPY=UNCERTAIN, QQQ=UNCERTAIN, XLK=NEUTRAL, XLF=NEUTRAL, XLE=NEUTRAL, XLV=NEUTRAL, XLY=NEUTRAL, XLP=NEUTRAL, XLI=NEUTRAL, XLB=NEUTRAL, XLU=NEUTRAL, XLRE=NEUTRAL, GLD=NEUTRAL, TLT=NEUTRAL, HYG=NEUTRAL, DBC=NEUTRAL, UUP=NEUTRAL, IWM=NEUTRAL, EFA=NEUTRAL, EEM=NEUTRAL. （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\r10_state\runtime\view_latest.json）
- 授权事件：market_read 声明 3 条 licensed outcome；assessment 记录 outcomes=3 条，引用来源 fed_press, gdelt_doc（来源：assessment_latest.json）
- LLM 传输证据：{'fed_press': 'PROMPTED', 'gdelt_doc': 'PROMPTED'}（来源：assessment_latest.json）
- 报告日各源采集条数（sources/ledger.json）：{'bea_api': 0, 'bls_bd': 1, 'edgar': 0, 'fed_press': 36, 'gdelt_doc': 29} （来源：artifacts/r10_state/sources/ledger.json）
- 历史累计采集条数：{'bea_api': 1, 'bls_bd': 2, 'edgar': 200, 'fed_press': 732, 'gdelt_doc': 229} （来源：artifacts/r10_state/sources/ledger.json）
- 当日分钟线覆盖日：2026-12-10 （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\r10_state\runtime\view_latest.json）

## 2. 系统如何理解市场

- 评估元数据：assessment_id=8610e5f2d53228238fdbb0097cf6760c1ed296fbd43f626c1c989d17a0e642c4；locked_at=2026-12-10 00:39:24.715980+00:00；outcomes=3（来源：assessment_latest.json）
- 事实/推断/未知计数：facts=21，inferences=8，unknowns=12，contradictions=5，conflicts=0（来源：assessment_latest.json）
- 方向分布（对 asset_impacts 计数）：{"NEUTRAL": 18, "UNCERTAIN": 2}

| 资产 | 方向 | 置信度 | 票数 | 来源 |
|---|---|---|---|---|
| SPY | UNCERTAIN | 0.2 | 2 | fed_press, gdelt_doc |
| QQQ | UNCERTAIN | 0.2 | 2 | fed_press, gdelt_doc |
| XLK | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLF | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLE | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLV | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLY | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLP | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLI | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLB | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLU | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| XLRE | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| GLD | NEUTRAL | 0.35 | 1 | fed_press, gdelt_doc |
| TLT | NEUTRAL | 0.275 | 2 | fed_press, gdelt_doc |
| HYG | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| DBC | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| UUP | NEUTRAL | 0.35 | 1 | fed_press, gdelt_doc |
| IWM | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| EFA | NEUTRAL | 0.0 | 0 | fed_press, gdelt_doc |
| EEM | NEUTRAL | 0.35 | 1 | fed_press, gdelt_doc |

- 零票 NEUTRAL（未形成评估，不计为信号）：XLK, XLF, XLE, XLV, XLY, XLP, XLI, XLB, XLU, XLRE, HYG, DBC, IWM, EFA
- 溯源：以上逐资产值均为 assessment_latest.json 原文（asset/direction/confidence/rationale 票数）。

## 3. 当前使用哪些策略与原因

- 生产链（R5 daily chain，最新完成 cycle）：
  - chosen_strategy：ma_cross_trend；regime_labels：TREND_DOWN （来源：C:\shutu\runs\production\daily_cycle_20261210_043002\sessions\2026-12-08\summary.json）
  - workflow_version：business-daily-v0.3；cycle_id：dcy-3d7475e31eb3f5a6；cycle_number：6
  - 数据准入：data_quality=HISTORICAL_EXPLORATORY；source_mode=historical；research_admitted=False
  - admission_blockers：ADMISSION_NOT_RELEASED, LICENSE_NOT_VERIFIED, PIT_ASSUMED_NOT_VERIFIED
  - dataset_hash：e48d74d6a1dc800b7b8310df44377ab9529becc63a6873fcdefe5c3b49b7a052
  - 记录内策略选择理由：仅 reasons 字段（PENDING_NEXT_SESSION_OPEN）；记录未包含更细的策略选择说明字段 → 其余理由 MISSING（记录无该字段，不代答）。

- 四本影子账簿当前策略（各书 daily_state.json 最新完成 cycle）：

| 影子账簿 | chosen_strategy（记录原文） | 目标配置 | 现金权重 | regime |
|---|---|---|---|---|
| B1_buy_hold_50_50 | B1_buy_hold_50_50 | {'QQQ': '0.5', 'SPY': '0.5'} | 0.0 | TREND_DOWN |
| core_satellite_70_30 | core_satellite_70_30 | {'QQQ': '0.35', 'SPY': '0.65'} | 0.00 | TREND_DOWN |
| learning_blend | learning_blend | {'QQQ': '0.16399382', 'SPY': '0.55076290'} | 0.28524328 | TREND_DOWN |
| vol_target_10 | vol_target_10 | {'SPY': '0.5994'} | 0.4006 | TREND_DOWN |

- 溯源：C:/shutu/state/shadow/*/daily_state.json（completed_cycles 最新条目原文）。

## 4. 今日计划与实际交易（含未交易原因）

- 生产链当前决定：
  - action=PENDING；decision_status=PENDING；asof=2026-12-08 2026-12-08T14:30:00+00:00 （来源：C:\shutu\runs\production\daily_cycle_20261210_043002\sessions\2026-12-08\summary.json）
  - 计划（pending target）：allocation={}，cash_weight=1，decision_hash=93c65cd2295df91cc03f46787c473d828334c49cc21c42359630c5d85905ba24
  - 实际交易（execution 记录）：[{"decision_session": "2026-12-07", "fill_session": "2026-12-08", "fills": 0, "outcomes": [], "pending_cycle_id": "dcy-87480cba00b8d45e", "reasons": [], "refusals": 0, "skipped_legs": {}}]
  - 未交易原因（reasons 原文）：PENDING_NEXT_SESSION_OPEN
  - 信息状态：info_status=NO_USABLE_EVENTS_AT_ASOF；info_events=（空）
  - pending_open=1；幂等重放 idempotent_replay=True
  - 执行规则（timing 原文）：ASSUMED next-open: a session close becomes information-available at the NEXT session open — never backfilled；PENDING decisions execute only at a strictly later session's open via the persistent mock account; no same-stamp fill

- 影子账簿最新动作与原因：

| 影子账簿 | action | reasons | info_status |
|---|---|---|---|
| B1_buy_hold_50_50 | PENDING | PENDING_NEXT_SESSION_OPEN | NO_INFORMATION |
| core_satellite_70_30 | PENDING | PENDING_NEXT_SESSION_OPEN | NO_INFORMATION |
| learning_blend | PENDING | PENDING_NEXT_SESSION_OPEN | NO_INFORMATION |
| vol_target_10 | PENDING | PENDING_NEXT_SESSION_OPEN | NO_INFORMATION |

## 5. 各策略收益与风险

- 诚实边界：performance = MOCK_ACCOUNT_ONLY — never backtest equity, never strategy effectiveness；以下权益均为 MOCK 账户记录值，P&L 为 **推算（重构）**，不构成任何真实收益或策略有效性结论。

| 影子账簿 | 最新记录权益 | 现金 | 持仓 | P&L（推算） | P&L%（推算） | 记录点数 | ledger_ok |
|---|---|---|---|---|---|---|---|
| B1_buy_hold_50_50 | 38899.28 | 105.95 | {'QQQ': '30', 'SPY': '27'} | -1100.72 | -2.7518% | 6 | True |
| core_satellite_70_30 | 38957.45 | 192.57 | {'QQQ': '21', 'SPY': '35'} | -1042.55 | -2.6064% | 6 | True |
| learning_blend | 39277.70 | 11203.70 | {'QQQ': '10', 'SPY': '30'} | -722.30 | -1.8058% | 6 | MISSING（shadow_accounts.json 缺失） |
| vol_target_10 | 39459.48 | 16384.60 | {'SPY': '32'} | -540.52 | -1.3513% | 6 | True |

- 推算口径：P&L = 最新记录权益（2026-12-08） − 首笔完成记录初始资金 40000.00（2026-12-01）；全部取自 C:/shutu/state/shadow/*/daily_state.json 的 completed_cycles 原文，未做任何前复权或估值假设。
- 风险姿态（记录原文）：各账簿 cash_weight/持仓即当前暴露；权益序列重构点数 = completed_cycles 条数（逐日记录值，非插值曲线）。

## 6. AI 对决策的实际影响

- LLM 调用总账（llm_calls.jsonl）：总调用 159 次，估算成本合计 $0.128118；账本末笔累计 0.144806（授权引用 R10-directive-2026-12-08 §5 (AUTH-B-R10 真实AI分析)） （来源：C:\shutu\state\llm\llm_calls.jsonl）
- 报告日调用：6 次，估算 $0.008177；预算上限 20.00 / 1000（来源：honesty_labels.AI_PROVIDER）
- 实际计费（budget.sqlite3，只读）：{'committed_rows': 171, 'actual_cost_usd_sum': '0.144806', 'path': 'C:\\shutu\\state\\llm\\budget.sqlite3'}
- 逐日调用分布：{"2026-12-01": 1, "2026-12-02": 1, "2026-12-08": 113, "2026-12-09": 38, "2026-12-10": 6}
- 评估到 LLM 的传输证据：{'fed_press': 'PROMPTED', 'gdelt_doc': 'PROMPTED'}（来源：assessment_latest.json）
- 桥接模块（C3，gate-preserving）：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\src\trading_lab\business\r10_bridge.py
- 是否已影响生产决策：扫描生产 cycle record 全部键后匹配到 R10/assessment 字段 0 个 → 未到达：R10 评估目前未进入生产决策链（ops 激活未执行，桥接代码已存在但生产记录不含评估字段）

## 7. 新研究证据与学习调整

- 学习触发器（最新 cycle 日志末行）：[learning-daily] verdict=NOT_DUE wrote=False versions_recorded=75 （来源：C:\shutu\runs\production\daily_cycle_20261210_043002\logs\learning_trigger.log）
- 版本账本：last_version=496489236af3a3eb，共 75 个版本，updated_at=2026-12-01T21:46:11+00:00，method=inverse_vol_weights，last_train_end=2026-11-30 （来源：C:\shutu\state\learning\versions.json）
- 降级账本最新条目：as_of=2026-12-08，status=NOT_EVALUABLE，version=496489236af3a3eb；规则：NEGATIVE_SHARPE_STREAK:insufficient applied data (5d; needs window+streak-1 = 39d for a full judgement), DRAWDOWN_EXCEEDS_PREVIOUS:no previous version application-period stream recorded (first version — the comparison baseline does not exist yet)（来源：degradation_daily.json）
- 挑战者对比（engine 同规则流）：status=CHALLENGER_LEADING；challenger={'id': 'learning_blend', 'sharpe': -0.365216, 'version': '496489236af3a3eb'}；incumbent={'id': 'core_satellite_70_30', 'sharpe': -0.742842}；窗口=2026-11-10, 2026-12-08，20 天（来源：challenger.json）
- 结论（按记录）：今日无版本更新、无降级动作（trigger verdict 与账本 updated_at 为证）；学习调整是否改变策略配置以 versions.json/degradation_daily.json 的下一次变更为准，当前记录无变更。

## 8. 数据源与运行异常

| 数据源 | 状态（view_latest） | provenance |
|---|---|---|
| alpaca_news | SKIPPED | REAL |
| bea_api | CADENCE_WAIT | REAL |
| bls_bd | CADENCE_WAIT | REAL |
| edgar | CADENCE_WAIT | REAL |
| edgar_xbrl | CADENCE_WAIT | REAL |
| fed_press | CADENCE_WAIT | REAL |
| gdelt_doc | Too Many Requests | REAL |

- 运行时心跳：phase=PRE_OPEN，pid=28776，tick=20，last_tick_utc=2026-12-10T09:31:23.198065+00:00 （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\r10_state\runtime\heartbeat.json）
- 心跳 last_error（原文）：gdelt_doc: HTTP Error 429: Too Many Requests
- 实时流：state=DISCONNECTED；health=EXPECTED_QUIET/session_phase=PRE_OPEN；计数 reconnects/transport_errors/bars_ingested={"reconnects": 0, "transport_errors": 0, "bars_ingested": 0, "bars_persisted_cumulative": 0, "stop_reason": null}
- 覆盖会话 2026-12-09：expected_total=390，hydrated_from_disk=6393，recovered_after_restart=True （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\r10_state\stream\coverage\2026-12-09.json）
- 合并覆盖（推算汇总）：均值 0.8150；最差符号 ('DBC', '0.1179'), ('EEM', '0.9308'), ('EFA', '0.8462')（均值/最差为对 coverage_full_session_*.json 已记录值的推算汇总）
- 已归档 bars 会话：2026-12-08, 2026-12-09
- BLS：source_status=CADENCE_WAIT；探针判定=BLOCKED_EGRESS (vendor-side IP denial of this machine's egress exit) （来源：C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01\artifacts\evidence\r11\a3_bls_probe_2026-12-10.md）

## 9. 下一交易日计划

- 链内最后已处理会话：2026-12-08（来源：cycle record）
- 待执行决定：上一 cycle 的 PENDING 决定将严格在更晚会话的开盘执行（timing.execution_policy 原文，见第 4 节）
- 下一交易日（推算）：2026-12-09（周末规则推算（MarketCalendar，节假日表未供给 — 无授权供应商日历））
- 日历核对：链内尚无 2026-12-09 决策记录（MISSING：最新 cycle 仍重放 2026-12-08）；r10 覆盖已到 2026-12-09，覆盖晚于链内会话 → 链会话滞后 2026-12-09
- 计划任务：OK (Get-ScheduledTaskInfo via WinPS 5.1)；NextRun=12/11/2026 06:30:00；LastRun=12/10/2026 06:30:01；LastResult=0；State=Ready；missed=0
- 驾驶舱：index.html 新鲜度 2026-12-10T04:30:14.675636+00:00/209010 字节（仅 mtime，不解析内容）；schedule_snapshot（可能过期，query_utc=2026-12-07T10:16:15Z）记录 next_run=2026-12-08T06:30:00

---
*本报告由 scripts/run_daily_business_report.py 从上述只读记录生成（schema r11_daily_business_report_v1）；未做任何外部网络请求；缺失即 MISSING，无推断补齐。*
*报告日期 2026-12-10；生成 2026-12-10T09:31:57+00:00。*
