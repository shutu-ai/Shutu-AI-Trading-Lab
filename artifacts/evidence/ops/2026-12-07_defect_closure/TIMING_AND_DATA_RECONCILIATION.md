# 时序与行情完整性对账 — 2026-12-07(工作单 §4)

## 1. 行情完整性

| 项 | 实测 | 证据 |
|---|---|---|
| 12-03 已采集数据 | **正确进入最新合并视图**:merged `production_20261207_043002` SPY/QQQ 各 1598 行,span 2020-07-27..2026-12-03,missing=[] | `merge.log`、`C:\shutu\data\merged\production_20261207_043002\` |
| 12-04"缺失行情" | **并非数据源缺失,而是授权节奏下未到期**:AUTH-C 已知边界"补采自快照窗口次一交易起**逐日、每运行一采集**";截至 12-07 已处理会话 [12-01,12-02,12-03],12-04 为下一采集目标(预计 12-08 运行,届时以真实可用时间入账) | `daily_state.json processed_sessions`、AUTH-C 回执"已知边界"、`update.log`(12-07 窗口=12-03,1 会话,missing=0) |
| 数据源对账 | updates 目录链(20261128→20261207_043002)与 merged 清单逐会话对齐,无跳会话、无补造 | `C:\shutu\data\updates\`、merge-report |
| AUTH-A 计数 | `daily_requests.sqlite3`:12-07 运行按 target 会话 12-03 记账,reserved 6 / **actual_spent 2**(SPY+QQQ 各一采),cap=6 未破;12-01/12-02 各 spent 2 | mode=ro 实测(2026-12-07) |

## 2. 五类时间分类(以 12-07 运行为例,全部来自运行证据,非推断)

| 时间类 | 值 | 说明 |
|---|---|---|
| 实际运行时间 | 2026-12-07 06:30:01 +02:00(Task Scheduler 真实触发);update 04:30:07Z | `LastRunTime`、`update.log` 时间戳 |
| 行情可用时间 | 决策可用数据截至 **2026-12-02T21:00Z** 收盘(`data_cut_utc`);basis=`prev_bar_available_at` | `summary.json timing/data_admission` |
| 历史研究 asof | **2026-12-03T14:30Z**(有界:`max(prev-bar 可用性, ET 午夜)`,CATCHUP 语义) | wrapper §4 语义,`next_trading_day.py --session` |
| 决策真实生成时间 | 生成于 12-07 04:30Z 前后(墙钟),但**信息框架有界于 12-03 asof**——迟到抓取的信息事件被 PIT 门排除(`info_status=NO_USABLE_EVENTS_AT_ASOF`,诚实标签) | `summary.json record`、`fetch_info.log` |
| 模拟执行时间 | pending 决策仅在**严格更晚会话的开盘**执行(`execution_policy="PENDING decisions execute only at a strictly later session's open …; no same-stamp fill"`);12-02 决策→12-03 开盘执行(fills=0 refusals=0,如实记录) | `summary.json timing.execution_policy`、`record.execution` |

**严禁补造的边界确认**:无任何历史决策/成交补造行为;所有补齐会话使用该会话
自身的有界信息框架(§4 时序语义,wrapper 2026-12-05 版);未按时生成的决策
(如 12-03 决策的 12-04 开盘执行)不进入前向有效性证据——生产证据树全程携带
`research_admitted=false` + `ADMISSION_NOT_RELEASED / LICENSE_NOT_VERIFIED /
PIT_ASSUMED_NOT_VERIFIED` + `MOCK_ONLY/FAKE_BROKER` 标签。

## 3. 12-03 决策的 pending 12-04 开盘执行——如实披露

12-03 决策(dcy-685ffa1bb60c527a,PENDING,pending_open=1)的执行窗口
(12-04 开盘)在墙钟上已成过去。按既有语义,它将在 **12-08 运行**处理 12-04
会话时按 12-04 历史开盘价执行(与 12-02→12-03 先例同语义),全程 MOCK 口径、
admission 阻断标签不变——**这是模拟补齐,不是前向成交,永不计入策略有效性证据**。
不删除、不重写该 pending(账本连续性优先,§3"禁止清空正式账户状态")。

## 4. T-1 节奏——诚实结论与裁决项

> **裁决结果(2026-12-07,操作者会话内裁决)**:**维持 D-2 + 如实披露**——
> 不修订"每运行一采集"授权,不改 wrapper 采集循环;本文件与 Cockpit ops-quality
> 块按 D-2 现状呈现,后续如需 T-1 再行专项签批。

**现行授权(每运行一采集 × 每日 06:30 一触发)下,T-1 不可达**:回补队列
{12-04, 12-07} 每日清 1、日历每日进 1,稳态恒为 **D-2 永续 CATCHUP**(运行 D
处理会话 D-2;所有执行都落在历史开盘,模拟口径)。

严格 T-1(运行 D 采集/决策 D-1、开盘实时执行)需要**授权修订**:允许单次运行
采集多个缺失会话(仍受 AUTH-A 日帽 ≤6 GET 约束——一个运行采 3 会话=6 GET 即
可一夜清空当前队列,次日运行起进入 NORMAL T-1)。这是授权语义变更
(AUTH-C"每运行一采集"字样)+ wrapper 采集循环小改,已作为**裁决项**呈报
Task 10 部署门,与缺陷修复解耦;未获批准前维持现状并如实披露。

## 5. 结论

- 12-03 数据 ✓ 入合并视图;12-04 按授权节奏**未到期**(非缺失)。
- 五类时间在运行证据中分字段呈现,无混淆、无冒充。
- T-1 恢复需授权修订——已呈报,不擅自变更;PAPER/LIVE/HOLDOUT 边界不变。
