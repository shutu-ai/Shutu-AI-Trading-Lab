# R5–R7 + Cockpit 总指令：全局盘点 · 依赖图 · 验收矩阵

基线：main@cf8a6f4 + repair/r4 分支（T0–T1.5、A1、A4、B1–B6、C2–C3、CI 全绿 head 42e8785）。
本文件是 R5–R7 的唯一权威盘点与验收矩阵；随工作线推进更新状态列。
状态五分：DEV(功能开发) / HIST-EXP(历史实验验证) / FWD-RUN(真实运行验证) /
EFF(策略有效性验证) / AUTH(运行授权)。Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；
LIVE=PROHIBITED 贯穿全部行。

## 1. 功能盘点（§三.1）

| 能力 | 现状 | 分类 | 证据 |
|---|---|---|---|
| 行情采集（H1 全量+当日增量，AUTH-A 门+每日累计） | 已实现+真实运行（H1 1595×2 行；R5 起每晚增量） | DEV✓ FWD-RUN 部分 | manifests + day-counter sqlite |
| 验证合并（去重/冲突拒/缺口披露/等基契约） | 已实现 | DEV✓ | merge_report ×N |
| 交易日历（含 DST/半日/假日） | 已实现+真实使用 | DEV✓ | current_calendar + 修复记录 |
| DeepSeek 信息抓取/分析 | 已实现+1 次真实调用 | DEV✓ FWD-RUN 1 例 | fetch_report + llm_calls.jsonl |
| 预算事务（SQLite/月帽可配/并发/崩溃） | 已实现+真实多进程测试 | DEV✓ | test_budget_transaction |
| 量化决策/风控/模拟执行（单连续账户） | 已实现+1595 真实 session 回放 | DEV✓ | R1/R4 replay |
| **多策略影子账户** | **未实现** | **R5-A 缺口** | — |
| **跨日账户连续性** | 部分（同快照连续；换快照未验证） | **R5-A 缺口** | — |
| **统一业务日报（HTML 聚合）** | 部分（单日 cycle report；无跨能力聚合） | **R5-A 缺口** | — |
| 持续学习机制（反vol 权重，因果月度） | 历史回放验证（74 版本） | DEV✓ HIST-EXP✓ FWD-RUN✗ | learning_replay.json |
| **学习触发器接入每日流程** | **未实现**（触发器=月度批次评估未挂到日循环） | **R6-B 缺口** | — |
| **策略退化检测 / 受控版本管理** | **未实现** | **R6-B 缺口** | — |
| **C线 AI 自主研究（假设/因子/候选生成）** | **未实现**；先评 Qlib/RD-Agent 复用性 | **R7-C 缺口** | — |
| **D线 Cockpit 只读 UI** | **未实现** | **R5–R7-D 缺口** | — |
| 调度安装 | 命令+停用方法备妥；等首跑验收 | AUTH 待批 | daily_run.ps1 头注 |

## 2. 依赖图（关键路径）

```
首跑(A: update→merge→cycle→idempotency) ─┬─> 跨日连续性 ─> 5 日稳定窗
                                        └─> 影子账户 ─> 统一日报 ─> 调度审批包
学习触发器挂载(B) ─> 12月首个触发 ─> FWD 学习版本 ─> 影子/Challenger 竞争
C线盘点 ─> OSS 评估 ─> 假设/因子机制 ─> 候选生成 ─> 独立验证(等基契约) ─> 归档
D线 UI ── 全部数据源为上述真实产物（只读）
```

## 3. 验收矩阵（§五：每格独立判定，禁止混类）

| 验收项 | DEV | HIST-EXP | FWD-RUN | EFF | AUTH |
|---|---|---|---|---|---|
| R5 行情采集/合并 | ✓ | — | 首跑起逐日 | — | AUTH-A ✓ |
| R5 DeepSeek 分析 | ✓ | — | 1 例 | ✗未证 | ✓(1000/$20) |
 | R5 影子账户 | ✓（shadow.py+run_shadow_accounts+-Shadow） | — | 待今晚首跑（12-01 包装器已启动） | — | n/a |
 | R5 跨日连续性 | ✓ 机制（持久 state dir+幂等） | — | 待跨日运行证实 | — | n/a |
 | R5 统一日报 | 部分（单日 report.html ✓；跨能力聚合待做） | — | — | — | n/a |
| R5 调度 | 命令备妥 | — | — | — | 待批(首跑后) |
 | R6 学习触发器接入 | ✓（trigger.py+run_learning_daily.py+-Learning） | ✗（NOT_DUE 属实；12月首批触发后转✓） | ✗ | — | n/a |
 | R6 退化检测/版本管理 | ✓（degradation.py+lifecycle.py 五状态机） | ✗ | ✗ | — | n/a |
 | R7 自主研究 | 部分（factor_library+experiment_registry+OSS评估✓；假设生成/自动实验闭环进行中） | ✗ | ✗ | ✗（UNVERIFIED） | n/a |
 | D Cockpit | ✓ 阶段1（九区块+最新运行发现+NOT_STARTED 降级） | — | — | — | n/a（只读无权） |

## 4. 执行模型（R5–R7 纠偏修订：四线并行，非阻塞切换）

首跑包装器等待市场数据 = WAITING_MARKET_DATA（仅限运行验证项）；其余全部任务不等待、并行推进：

- **A线（R5 运行）**：包装器运行中 | 并行做：统一日报聚合、跨日连续性测试、异常处理、调度审批包
- **B线（R6 学习）**：学习触发器挂载日循环 → 真实收益流接入 → 滚动训练/自动版本 → 退化检测 → 影子集成 + Champion–Challenger 生命周期；历史数据完成因果回放与集成测试（真实数据到达即直接验证）
- **C线（R7 自主研究）**：Qlib/RD-Agent 复用评估 → 假设生成/因子发现/候选机制设计 → 最小自主研究闭环 → 历史数据独立实验
- **D线（Cockpit）**：只读 UI 立即开工，数据源=真实产物；无前向数据的区域如实显示 NOT_STARTED/UNKNOWN

模块所有权：A=daily_run/run_*入口；B=strategy_learning/；C=新 research_agent/（先评估复用）；D=独立 UI 目录（只读消费）。共享接口=快照命名空间/等基契约/账本 JSONL——禁止两线同时改同一核心模块。

## 5. 汇报模板（每轮）
总体目标 % · 各线真实进度 · 阻塞 · 下一步 · 最新证据路径
