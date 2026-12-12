# RULING 2026-12-12 — 正式运营最终裁决（LONG_TERM_OBSERVATION）

> Status: **LONG_TERM_OBSERVATION**。操作者裁决收到 2026-12-12 ~10:1x local，
> 逐字记录如下；随后为每项的执行状态（AS OBSERVED）。

## 1. 操作者裁决 — VERBATIM

1. 批准PR36纯文档归档合并，不重新冻结或重启生产系统。
2. 四个后台任务已完成自动运营机制验收。正式进入LONG_TERM_OBSERVATION，不启动R12，不再开展集中研发收口。
3. 纠正前向会话计数。12月12日、13日为非交易日，不计入20个前向会话。周末日线调度应正常NO_OP。
4. 优先核实12月11日D-0实际使用的量化行情截止日期。解释market_data_cutoff=12-10及AUTH-A=0/6。区分真正的当日行情决策与仅决策时间为当日。
5. 核查共享预算累计金额及调用次数再次下降的原因。统一OpsVerifier、E4及各模块统计口径，不重置或修改历史账本。
6. 后续正常运营中完善AI实际消费证据、真实分析完成时间及多源分析覆盖。不得将仅Fed单源分析描述为已验证的完整多源认知。
7. 持续自主运行、研究、学习及影子策略竞争。仅针对实际缺陷进行最小修复。
8. AUTH-A/C续期依据操作者正式选择及签署执行，不自行展期。
9. HOLDOUT=SEALED、PAPER_WRITE=NOT_AUTHORIZED、LIVE_TRADING=PROHIBITED保持不变。

今后不再依赖Agent会话推动日常运行。操作者主要通过Cockpit查看实际业务成果。

## 2. 执行状态（逐项，AS OBSERVED）

### §1 PR36 — 已执行
Merged `c19abf3`（2026-12-12T07:30:51Z），纯文档，无重冻结/重启。

### §2 LONG_TERM_OBSERVATION — 已入档
四任务（ShutuDailyRun / ShutuR10Runtime / ShutuR7Research / ShutuOpsVerifier）
自动运营机制验收通过（00:20 首触发 13/13 PASS；12-12 晨跑 exit 0）。不启动
R12；后续仅按 §7 最小修复纪律。本文件即该模式的常设记录。

### §3 前向会话计数纠正 — 已更正
- 现行账本：**前向会话 = 1（2026-12-11，NORMAL COMPLETED，交易日）**。
- **12-12、12-13（周末）不计入**；其日线调度产出 `status=NO_OP`（target
  顺延 2026-12-14）exit 0——核验器 v1.0.2 起将 NO_OP 判为
  PASS_WITH_SCOPE（"合法空操作，非失败"），与裁决一致。
- 计数规则（常设）：仅**美国交易日**的按时 D-0 NORMAL COMPLETED 会话计入
  ≥20 初评阈值；CATCHUP 与 NO_OP 永不计入。

### §4 12-11 D-0 量化数据截止 — 已核实（优先项）
**结论：12-11 D-0 不是"当日行情数据决策"，而是"当日决策时点 + 次开盘前
可用数据"的决策。两者由设计的 PIT 纪律区分，非缺陷。**

实测证据链（全部只读取证）：
1. `acceptance_evidence_20261211_213001.json`：decision_asof
   21:30:10Z；market_data_cutoff = **2026-12-10T21:00Z**；
   availability_basis = **real_clock**；collect_window = 12-11。
2. 合并数据集（merge.log）：`merged → production_20261211_213001`，
   SPY/QQQ rows=1604，span 至 **2026-12-11**——12-11 的日线行**已在**
   数据集内（21:30:03Z 的 2 次 AUTH-A GET 拉取成功）。
3. 会话记录 timing 块：`availability_rule = ASSUMED next-open: a session
   close becomes information-available at the NEXT session open — never
   backfilled`；`data_available_through_utc = SPY/QQQ 2026-12-10T21:00Z`。
   即：12-11 收盘的**准入时点**是下一开盘（12-12 不交易 → 12-14），故
   21:30Z 决策瞬间量化面可用数据止于 12-10 收盘。
4. 因此当日"真实"成分：决策时间（21:30Z，当日）、执行目标（12-11 会话、
   次开盘执行）、**AI 情报面**（消费 16:10:50Z 对当日 16:00Z Fed 事件的
   真实分析）。量化面 = 12-10 收盘。
5. **AUTH-A=0/6 解释**：0/6 是 15:41Z（午间冒烟）的测量值——当日
   trading_day=12-11 的拉取行 21:30:03Z 才创建（D-0 决策时点花了
   **2/6**，拉取 12-11 日线供下一次决策数据集）。两个读数都诚实，时点
   不同。12-12 晨跑为 NO_OP，无 AUTH-A 消耗。
6. 后续决策（12-14 D-0）将首次在量化面用到 12-11 收盘数据（其开盘后
   准入）——下 forward ladder 正常形态。

核验器 v1.0.3 起在 data_quality_pit 检查明文披露该规则（"same-day
decision time does not mean same-day quant data"）。

### §5 共享预算"下降" — 已查清：跨账本口径假象，账本零改动
系统内存在**三本账**（均为只读取证）：
| 账本 | 内容 | 当前值 |
|---|---|---|
| `llm_calls.jsonl` | 调用级审计账（12-01 起） | 168 行 / est $0.144668 |
| `budget.sqlite3` | 预算引擎账（11-29 起，全 COMMITTED） | 180 行 / est $0.220134 / actual $0.161356 |
| `llm_calls.sqlite3` | 遗留单行账（12-01 后停用） | 1 行（legacy $0.000217） |

对账恒等式：**engine 180 = jsonl 168 − 1（12-01 行仅 jsonl）+ 13（12-02
行仅 engine，仪器接线年代差）** —— 无丢失、无重置、无篡改。
"下降"的来源：12-10 续期材料引用 engine 口径（当时 177 次 / $0.159
actual），而 E4/核验器报告 jsonl 口径（168 次 / $0.1447 est）——跨口径
对比即同时"减少"。**口径统一（不改任何账本）**：
- **额度合规的权威口径 = budget.sqlite3（引擎账）**——核验器 v1.0.3 起
  双账本并报且明示 AUTHORITATIVE，超限判定以引擎账为准；
- jsonl = 调用级审计口径（E4 现行口径，冻结树内不动）；
- 所有对外数字自本记录起注明口径来源。

### §6 AI 消费证据与多源覆盖 — 已落实
- 核验器 v1.0.3：ai_analysis_freshness 明文标注
  `sources_cited=1 [fed_press] — single-source: NOT a verified
  multi-source understanding`（当前分析确为单源，如实呈现）。
- 真实分析完成时间：`locked_at`/`last_analysis_at` 已在核验与 E4 中
  呈现（12-11: 16:10:50Z 锁定，16:11:01Z 账本行闭环）。
- 语言纪律：此后一切记录不得将单源分析表述为"已验证的完整多源认知"；
  多源覆盖按源记数如实报告（12-11: 1/7 源贡献，其余 CADENCE_WAIT）。

### §7 持续自主运行 — 常设
运行/研究/学习/影子竞争照常；仅实际缺陷最小修复（12-12 已两例：核验器
NO_OP 误报修复、口径统一——均在冻结树外的 ops_local，TDD 全程）。

### §8 AUTH 续期 — 已按签署执行
`AUTH-A_C_RENEWAL_SIGNED_2026-12-12.md`（12 个月，至 2027-12-31，refs
不变），state 副本就位，核验器 385d PASS。无自行展期；下次到期 2027-12-31
需再次签批（核验器 ≤14 天 WARN）。

### §9 安全边界 — 不变
HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE_TRADING=PROHIBITED。
全程未触碰。

## 3. 机器状态快照（2026-12-12 ~10:0x local）

- ShutuDailyRun Ready（12-12 06:30 exit 0 = NO_OP；下次 12-12 23:30 —
  周六无会话，预期 NO_OP；首个可计数前向会话 = 12-14 周一 D-0 → #2）。
- ShutuR10Runtime Running（pid 13724，自 12-11 23:48 切换起连续运行，
  周末 phase NO_SESSION 正常；分析 12-11 16:10Z REAL 完好）。
- ShutuR7Research Ready（12-12 07:30 exit 0；下次 12-19）。
- ShutuOpsVerifier v1.0.3 Ready（下次 12-13 00:20）。
- ops_repo @ 93e889b clean；冻结树零改动。
- LLM 预算：引擎账 180 行 est $0.220134 / actual $0.161356（额度的
  11% / 0.8%）；AUTH-A 12-11: 2/6。

## 4. 运营模式声明

自本记录起：**不再依赖 Agent 会话推动日常运行**。四任务 + 核验器自主
闭环；核验器异常才升级操作者；操作者经 Cockpit（`C:\shutu\state\cockpit\index.html`）
与每日 E4 报告查看业务成果。Agent 仅在实际缺陷修复或操作者召集时参与。
