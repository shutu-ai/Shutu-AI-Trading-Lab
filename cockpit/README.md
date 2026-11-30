# Trading Cockpit — 只读运营控制台（R5–R7 D 线 · 阶段 1）

单文件 HTML 运营控制台，由 `cockpit/generate.py` 从本机**真实产物**一次性生成。
无外部 CDN、无打包器、无前端框架；页面仅依赖 Python 标准库生成（内联 CSS + 极少量内联 JS 主题切换）。

## 运行方法

```bash
python cockpit/generate.py --out cockpit/index.html
```

然后用浏览器打开 `cockpit/index.html` 即可。数据随产物更新，重新运行同一命令刷新。
明暗两套配色：跟随系统 `prefers-color-scheme`，亦可用右上角「明/暗」按钮切换（记忆在浏览器本地）。
手机宽度可读（响应式网格 + 表格横向滚动）。

## 只读边界声明（硬约束）

- `generate.py` **只读**：JSON 走 `open(..., "r")`；SQLite 一律 `mode=ro` URI 连接；
  唯一的写操作是输出本 HTML 报告文件（`--out`）。
- 不包含、不调用、不复制任何写交易状态、账本、授权状态的接口；不导入
  `oms/risk/brokers/business/strategy_learning` 等生产模块（standalone，仅标准库）。
- 不发起任何网络请求；页面无外部资源引用。
- `tests/realops/test_cockpit.py` 以 AST/结构断言固化上述边界（写模式仅输出报告、
  SQLite 仅 `mode=ro`、仅标准库导入、无外部引用）。

## 数据源清单（全部为真实产物，区块底部同步标注证据路径）

| 区块 | 数据源（真实路径） |
|---|---|
| 1 运行状态 / 任务进度 | `C:\shutu\runs\daily_2026-11-30_r1\summary.json`、`C:\shutu\state\daily_r4\daily_state.json`、`C:\shutu\state\daily_r4\forward_evidence_20261130.json`、`C:\shutu\runs\first_forward_20261130\acceptance_evidence.json`（今晚首跑生成；此前该子区如实显示 NOT_STARTED） |
| 2 行情与数据质量 | `C:\shutu\data\merged\research_window_2020-07-27_2026-11-27\collection_manifest.json`（窗口/行数/哈希/许可/PIT/准入） |
| 3 策略与竞争 | `C:\shutu\runs\r4_competition_20261129\competition_report.json`（排名表、消融、walk-forward、局限性原文） |
| 4 账户与影子 | `C:\shutu\runs\shadow\shadow_accounts.json`（存在则显示真实账户；缺失则整块 NOT_STARTED） |
| 5 DeepSeek 状态 | `C:\shutu\state\llm\auth_states.json`（授权五状态）+ `C:\shutu\state\llm\budget.sqlite3`、`C:\shutu\state\llm\llm_calls.sqlite3`（`mode=ro` 只读统计）+ `C:\shutu\runs\cline-first-run-20261128\llm_calls.jsonl`（历史调用）。`state\llm\llm_calls.jsonl` 已迁移入 SQLite，缺失属预期并如实标注。时延/缓存命中账本无字段 → 显示 UNKNOWN，不虚构 |
| 6 持续学习 | `C:\shutu\runs\r4_learning_20261129\learning_replay.json`（版本数/判定/状态机当前态 `LEARNING_REPLAY_VERIFIED`）。触发器未接入日循环 → 如实标注；页面上的 DUE/NOT_DUE 为 preregistered 规则（`src/trading_lab/strategy_learning/trigger.py`）对真实 `train_end` 的**推演**，明确标注、不落任何状态 |
| 7 Champion–Challenger | 生命周期机制未实现（R6-B 缺口）→ 区块状态 NOT_STARTED；仅展示研究窗口历史排名与消融结论作参考（非前向、非正式选举） |
| 8 异常与告警 | 由全部数据源探测结果实时汇总（准入 blockers、首跑 exit=1 记录、缺失文件、failures 计数、诚实性标注原文） |
| 9 里程碑与阻塞 | `docs/plans/R5-R7_master_plan.md` §1/§3 静态表 + 各产物存在性/真实状态实时映射；`acceptance_evidence.json` 缺失 → 调度审批如实显示「待批」 |

## 诚实性规则

- 数据 100% 来自上表真实文件；每个数字要么逐字来自产物，要么是对产物的计数，
  要么是明确标注的规则推演。测试 `test_no_fabricated_metric_values` 会把渲染 HTML 中
  的全部数值与源文件内容逐一比对（生成时间戳除外，以 `data-exempt` 显式豁免）。
- 文件不存在 → 对应区块/子区显示 `NOT_STARTED` / `UNKNOWN` / 等待数据，绝不放占位指标。
- 单区块读取或渲染失败时整块降级为「UNKNOWN/渲染失败」并注明原因，不拖垮整页。

## 测试

```bash
python -m pytest tests/realops/test_cockpit.py -v
```

真实路径存在时额外执行「无虚构数值」校验；路径不存在时相关用例 `pytest.skip`，
缺失文件用例（tmp 目录注入）始终执行。
