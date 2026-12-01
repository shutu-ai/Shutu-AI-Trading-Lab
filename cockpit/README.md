# Trading Cockpit — 只读运营控制台（R5–R7 D 线 · 阶段 3：心跳 / 退化 / Challenger / R7 研究 / 报告索引）

单文件 HTML 运营控制台，由 `cockpit/generate.py` 从本机**真实产物**一次性生成。
无外部 CDN、无打包器、无前端框架；页面仅依赖 Python 标准库生成（内联 CSS + 极少量内联 JS 主题切换）。

## 运行方法（本机打开）

```powershell
python cockpit\generate.py --out cockpit\index.html
Start-Process cockpit\index.html
```

## 每次运行后刷新（一条命令）

```powershell
pwsh -File cockpit\refresh.ps1            # 重新 generate + 打开 index.html
pwsh -File cockpit\refresh.ps1 -NoOpen    # 只重新生成（供流程接线使用）
```

`refresh.ps1` 自动选择解释器（优先仓库 `.venv\Scripts\python.exe`，否则 `python`），
生成失败时退出码 2 且不动旧报告。说明：把刷新接进 `daily_run.ps1` 的接线由主线（A 线）负责，
本目录只交付入口；接线方式即在其流程末尾调用 `refresh.ps1 -NoOpen`。
数据随产物更新，重新运行同一命令即刷新；生成器绝不缓存旧状态。

## 运行后自动刷新入口（阶段 3，供 A 线接线）

```powershell
pwsh -File cockpit\post_run_refresh.ps1        # 重新生成（默认不弹浏览器）
pwsh -File cockpit\post_run_refresh.ps1 -Open  # 重新生成并打开页面
```

`post_run_refresh.ps1` 是 `refresh.ps1` 的薄封装（复用同一生成入口，退出码 0/2 原样透传），
专为流程尾部接线交付：A 线 `daily_run.ps1` 的所有者在其主线末尾（全部产物落盘之后）加一行

```powershell
pwsh -File cockpit\post_run_refresh.ps1
```

即可让 Cockpit 每次日循环后自动刷新。本目录不改任何 A 线文件；建议 A 线以 fail-soft
方式调用（Cockpit 刷新失败不拖垮日循环主流程）。

## 阶段 3 新增区块（全部只读、全部可溯源）

| 区块 | 数据源与规则 |
|---|---|
| 心跳与最后更新（heartbeat） | `state\daily_r4\daily_state.json` 的文件系统 mtime + `cycle_counter`/`completed_cycles`/`blocked_cycles` 计数 + 最新 `forward_evidence_*.json` 的 mtime。规则（页面声明式标注）：最新更新距今 **>48h** 判 `STALE (last: <ts>)`（恰好 48h 不算）；无任何数据显示 `NOT_STARTED`。mtime 为文件系统元数据（UTC），由 `discovery.mtime_iso` 统一渲染，生成器与无虚构测试共用同一字符串 |
| 学习退化（degradation） | `state\learning\degradation_daily.json` **存在才显示**（任意生产者字段按 status 芯片 + 标量 kv + 列表原文渲染，不发明结构）；`versions.json` 的 `degradation_last` 与按版本附着的 `degradation` 字段 → `OK / DEGRADED / NOT_EVALUABLE` 芯片；登记存在但无退化字段 → `UNKNOWN`（不虚构状态）；登记缺失 → `NOT_STARTED` |
| Champion–Challenger（升级） | `state\learning\challenger.json`（`challenger_state_v1`）：`CHALLENGER_LEADING / INCUMBENT_LEADING / INSUFFICIENT_DATA` 状态芯片 + 双方 sharpe + 比较窗口 + 判定依据与「仅记录、禁止自动晋升」原文 + 判定历史（最新 10 条）；**文件缺失 = NOT_STARTED**。研究窗口历史排名保留为标注参考（非前向） |
| R7 研究闭环（r7-research） | 仓库内 `artifacts\evidence\r7\registry\hypotheses.jsonl` + `experiments.jsonl`（append-only，每假设取最新登记）：`HYPOTHESIZED / PASS / FAIL / INCONCLUSIVE` 计数芯片 + 假设生命周期表（含失败原因原文）；`artifacts\evidence\r7\cycle_*\research_report.json`（目录名时间戳最新）的 `next_research_inputs`：被证伪方向（原因原文）、未测组合数、晋升边界原文。登记与报告均缺失 = `NOT_STARTED` |
| 历史报告索引（report-index） | 枚举 `C:\shutu\runs\` 树下全部 `report.html` / `research.html`（stat-only，不读内容），按 mtime 新者优先列出（目录、文件名、mtime）；链接为**相对路径**（相对本 HTML 所在目录，本机可直接打开）；空 = `NOT_STARTED`；超过 50 份只显示最新 50 并如实披露总数 |

R7 证据路径解析：`artifacts/evidence/r7` 相对**包含本 cockpit 模块的检出根**（无硬编码绝对路径）。


## 最新运行发现机制（阶段 2 核心变化）

生成器**不再硬编码任何运行目录**。`cockpit/discovery.py` 扫描（只列目录、不读内容）：

- `C:\shutu\runs\daily_*` 与 `runs\forward_run_*\daily_cycle`（每日/包装器运行，`summary.json` 在才入选）；
- `C:\shutu\data\merged\*`（`collection_manifest.json` 在才入选，含 `forward_YYYYMMDD[_run]`、日期目录、研究窗口基线）；
- `C:\shutu\data\updates\*`（最新增量更新目录）；
- `state\daily_r4\forward_evidence_*.json`、`runs\*_competition_*`、`runs\*_learning_*`、
  `runs\first_forward_*`、`runs\cline-first-run-*`（各自取目录名时间戳最新）。

排序规则：解析目录名时间戳（`daily_YYYY-MM-DD_rN`、`forward_YYYYMMDD`、`YYYYMMDD_HHMMSS`、
`YYYYMMDD_backfill_rN`、`<前缀>_YYYYMMDD`、`research_window_<起>_<终>` 取终日），
新者优先、目录名为确定性并列裁决；`forward_run_*` 视为当日最后一环（包装器等待行情窗口后才跑）。
目录轮转后 Cockpit 永远跟随最新运行：页面逐区块标注所选目录名，绝不把旧运行显示为当前状态；
发现「更新但尚未产出 summary.json」的运行目录时在告警区如实披露（本页显示的是哪个目录）。

## 只读边界声明（硬约束）

- `generate.py` + `discovery.py` **只读**：JSON 走 `open(..., "r")`；SQLite 一律 `mode=ro` URI 连接
  （LLM 预算/调用账本 + AUTH-A 每日 GET 计数账本）；唯一的写操作是输出本 HTML 报告文件（`--out`）。
- 不包含、不调用、不复制任何写交易状态、账本、授权状态的接口；不导入
  `oms/risk/brokers/business/strategy_learning` 等生产模块（standalone，仅标准库）。
- 不发起任何网络请求；页面无外部资源引用。
- `tests/realops/test_cockpit.py` 以 AST/结构断言固化上述边界（跨两个模块合计仅一处写、
  SQLite 仅 `mode=ro`、仅标准库导入、无外部引用、无任何硬编码旧运行目录）。

## 数据源清单（全部为真实产物，区块底部同步标注证据路径）

| 区块 | 数据源（发现机制解析出的真实路径） |
|---|---|
| 1 运行状态 / 任务进度 | 最新 `runs\daily_*` / `runs\forward_run_*\daily_cycle` 的 `summary.json` + `state\daily_r4\daily_state.json` + 最新 `forward_evidence_*.json` + 最新 `first_forward_*` 的 `acceptance_evidence.json`（缺失子区如实 NOT_STARTED） |
| 2 行情与数据质量 | 最新 `data\merged\*` 的 `collection_manifest.json`（窗口/行数/哈希/许可/PIT/准入）+ 其 `merge-report.json`（合并输入与冲突披露）+ 最新 `data\updates\*` 增量目录 + `state\market_data\daily_requests.sqlite3`（AUTH-A 每日 GET 计数，`mode=ro`，RESERVED 按全额请求保守计入、COMPLETED 按实际花费计入——与账本 `used()` 同规则） |
| 3 策略与竞争 | 最新 `runs\*_competition_*` 的 `competition_report.json`（排名表、消融、walk-forward、局限性原文） |
| 4 账户与影子 | `runs\shadow\shadow_accounts.json`（存在则显示真实账户；缺失则整块 NOT_STARTED） |
| 5 DeepSeek 状态 | `state\llm\auth_states.json`（授权五状态）+ `state\llm\budget.sqlite3`、`state\llm\llm_calls.sqlite3`（`mode=ro` 统计）+ 最新 `cline-first-run-*` 历史调用。`state\llm\llm_calls.jsonl` 已迁移入 SQLite，缺失属预期并如实标注。时延/缓存命中账本无字段 → 显示 UNKNOWN，不虚构 |
| 6 持续学习 | `state\learning\versions.json`（日循环真实登记：版本数/最新 train_end；缺失 = NOT_STARTED，NOT_DUE 不写状态属如实缺失）+ 最新 `runs\*_learning_*` 的 `learning_replay.json`（历史回放）。触发器已挂载日循环（-Learning）；页面上的 DUE/NOT_DUE 为 preregistered 规则对真实 `train_end` 的**推演**，明确标注、不落任何状态 |
| 7 Champion–Challenger | 生命周期机制未实现（R6-B 缺口）→ 区块状态 NOT_STARTED；仅展示研究窗口历史排名与消融结论作参考（非前向、非正式选举） |
| 8 异常与告警 | 由全部数据源探测结果实时汇总（准入 blockers、前向 exit 记录、缺失文件、failures 计数、诚实性标注原文、更新但未完成的运行目录披露） |
| 9 里程碑与阻塞 | `docs/plans/R5-R7_master_plan.md` §1/§3 静态表 + 各产物存在性/真实状态实时映射；`acceptance_evidence.json` 缺失 → 调度审批如实显示「待批」 |

## 诚实性规则

- 数据 100% 来自真实文件；每个数字要么逐字来自产物，要么是对产物的计数，
  要么是明确标注的规则推演。测试 `test_no_fabricated_metric_values`（夹具版 + 真实数据版）
  会把渲染 HTML 中的全部数值与源文件内容逐一比对（生成时间戳除外，以 `data-exempt` 显式豁免）。
- 文件不存在 → 对应区块/子区显示 `NOT_STARTED` / `UNKNOWN` / 等待数据，绝不放占位指标。
- 单区块读取或渲染失败时整块降级为「UNKNOWN/渲染失败」并注明原因，不拖垮整页。

## 测试

```bash
python -m pytest tests/realops/test_cockpit.py -v
```

核心用例以临时目录夹具离线运行（发现/轮转/NOT_STARTED/AUTH-A 计数/无虚构数值）；
`C:\shutu` 真实产物存在时额外执行真实数据版「无虚构数值」校验，缺失时 `pytest.skip`。
