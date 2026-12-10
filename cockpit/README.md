# Trading Cockpit — 只读运营控制台（产品化版）

专业金融科技 Dashboard 风格的运营控制台，由 `cockpit/generate.py` 从本机**真实产物**一次性生成。
本地文件夹形态：除随目录分发的 `echarts.min.js`（Apache-2.0，本地引用）外**无任何 CDN/外链**；
无打包器、无前端框架；生成器仅依赖 Python 标准库。

## 运行方法（本机打开）

```powershell
python cockpit\generate.py --out cockpit\index.html
Start-Process cockpit\index.html
```

## 每次运行后刷新（一条命令）

```powershell
pwsh -File cockpit\refresh.ps1            # 调度快照 + 重新生成 + 打开 index.html
pwsh -File cockpit\refresh.ps1 -NoOpen    # 调度快照 + 只重新生成（供流程接线使用）
```

`refresh.ps1` 先用 `Get-ScheduledTask` 查询本机 `ShutuDailyRun` 计划任务并把结果写入
`cockpit\schedule_snapshot.json`（fail-soft：查询失败保留旧快照，页面显示 UNKNOWN 而非虚构状态），
再自动选择解释器（优先仓库 `.venv\Scripts\python.exe`，否则 `python`）重新生成。
生成失败时退出码 2 且不动旧报告。`schedule_snapshot.json` 是本目录内的查询缓存，
不是交易状态——它只被读取，从不反写任务计划程序。

## 运行后自动刷新入口（供 A 线接线）

```powershell
pwsh -File cockpit\post_run_refresh.ps1        # 重新生成（默认不弹浏览器）
pwsh -File cockpit\post_run_refresh.ps1 -Open  # 重新生成并打开页面
```

`post_run_refresh.ps1` 是 `refresh.ps1` 的薄封装（复用同一生成入口，退出码 0/2 原样透传）。
A 线 `daily_run.ps1` 的所有者在其流程末尾（全部产物落盘之后）加一行
`pwsh -File cockpit\post_run_refresh.ps1` 即可让 Cockpit 每次日循环后自动刷新。
建议以 fail-soft 方式调用（Cockpit 刷新失败不拖垮日循环主流程）。

## 区块与数据源对照

| 区块 | 数据源与规则 |
|---|---|
| 关键运营指标（hero） | 最新运行 `record.equity`（主账户 MOCK-ACCT-001）、最新影子快照净值、`budget.sqlite3` 账本实况（行数/COMMITTED/费用合计）、`provider_activation.yaml` 授权总额、`versions.json` 最新版本、`schedule_snapshot.json` 下次运行 |
| 统一投资者总览（business-overview，R11 F2/F3） | 七问只读聚合（置于 hero/告警之后）：①系统在运行吗 = `artifacts/r10_state/runtime/heartbeat.json`（phase/最近 tick/通道/健康 + 声明式 48h 新鲜度规则）+ 最新 `acceptance_evidence.json`；②市场什么状态 = `runtime/view_latest.json` 的 market_read 原文 + assessment/connection/来源状态；③现在用哪些策略 = 日循环 `chosen_strategy` + 影子账户书名单 + `versions.json` last_version 权重原文；④今天交易了吗 = 运行 `action`/`reasons`/`pending_open` 原文（PENDING 是合法业务状态）；⑤赚钱了吗 = `state/shadow/<account>/daily_state.json` 每书最新净值/会话原文 + 累计收益/最大回撤（与账户区块同口径的声明式推导）；⑥AI 在学习吗 = `versions.json` updated_at/last_version/degradation_last + R10 `last_analysis_at`；⑦细节链接 = R10 详情页（相对链接）+ 本页各详情区块锚点。任一来源缺失 → 如实标注 数据缺失 + 原因，绝不使用占位指标。开发侧一次性预览：`python cockpit/generate.py --out artifacts/r10_state/runtime/cockpit_preview.html`（绝不写 `C:\shutu\state\cockpit\index.html`——那是运行链的产物） |
| 运行状态（run-status） | 最新 `daily_*` / `forward_run_*` 目录的 `summary.json`（**两种布局都解析**：`<run>/summary.json` 与 `<run>/daily_cycle/summary.json`——后者是前向包装布局，此前显示 NOT_STARTED 的缺陷已修复）。三态独立标注：EXISTS 数据存在 / LATEST 数据最新 / SUCCESS 业务成功；**PENDING 是合法业务状态**，既不标成功也不标失败。更新目录（无 summary）在告警区披露 |
| 调度（schedule） | `cockpit/schedule_snapshot.json`（`Get-ScheduledTask` 快照：INSTALLED + Next Run 原值 + ISO 复述）+ `state/AUTH-C_scheduling_package.md` 事实段原文（含 06:30 EET = 04:30 UTC 换算声明）。快照缺失 → UNKNOWN，绝不虚构安装状态 |
| 账户（accounts） | 最新 `forward_run_*/daily_cycle/shadow/shadow_accounts.json`（影子快照，新目录优先）∪ `state/shadow/<account>/daily_state.json`（持久状态，含未开始账户）。收益/最大回撤为**声明式推导**（由已完成周期真实净值序列计算；净值点 <2 显示 —，绝不外推）；无已完成周期的账户按 NOT_STARTED 如实显示。净值曲线图表只连接真实数据点 |
| 策略竞争（competition） | `runs/*_competition_*/competition_report.json`（研究窗口回放，页面标注非前向） |
| 持续学习（learning） | `state/learning/versions.json`：最新版本（version/train_end/source/data_cutoff 原文）、上一版本→最新版本的真实权重差值、触发证据（登记即时更新 = DUE→NEW_VERSIONS 落盘证据；以最新运行 asof 对最新 train_end 的规则复算标注**推演**，NOT_DUE 不落盘）、`degradation_last` / `degradation_daily.json` 原文。权重演进图只连接 versions.json 的真实版本点（样本窗口如实披露，无合成曲线） |
| AI 自主研究（ai-research） | 仓库检出内 `artifacts/evidence/r7/ai_cycle_*_round*/ai_research_report.json`（最新 2 轮，目录名时间戳排序）：LLM 参与、每轮费用/调用、判定分布、假设原文（详情区）；`registry/hypotheses.jsonl` + `experiments.jsonl` 生命周期 |
| DeepSeek（deepseek） | `secrets/provider_activation.yaml`（操作者批件原文：总额/调用上限/月帽 DISABLED）+ 统一账本 `state/llm/budget.sqlite3`（mode=ro 只读；行数/COMMITTED/费用合计/tokens 实况，分行明细在详情区）+ `state/llm/llm_calls.jsonl` 历史镜像（prompt_sha256/费用/时延只读展示）+ `auth_states.json` 五状态与 basis 原文（早期 $2.00 表述如实保留，以 yaml 操作者更正后的 $20.00 为准） |
| 行情与数据质量（data-quality） | 最新 `data/merged/*/collection_manifest.json` + `state/market_data/daily_requests.sqlite3` AUTH-A 每日 GET 计数（保守计数与账本 used() 一致） |
| 异常与告警（alerts） | 准入阻断原文（ADMISSION_NOT_RELEASED 等，**原样展示，绝不自行解除**）、更新目录披露、账本/额度摘要、诚实性标注原文 |
| 心跳（heartbeat） | `daily_state.json` 与最新 forward evidence 的文件系统 mtime（UTC，`discovery.mtime_iso` 统一渲染）+ 周期计数；规则（页面声明式标注）：最新更新距今 >48h 判 STALE；无数据 NOT_STARTED |
| 历史报告索引（report-index） | `runs/` 树下全部 report.html / research.html（stat-only），mtime 新者优先，相对链接本机可打开；超过 50 份只显示最新 50 并披露总数 |
| 项目进度（milestones） | 静态里程碑表（来自 docs/plans，不含任何硬编码汇报数值）+ 各 source slot 实时存在性探测 |

技术证据、原始字段与内部路径一律收进各区块的 `<details>` 可展开详情区，不占主视图。

## 三态展示纪律（P0）

每个头条区块独立标注三个状态，绝不合并成一个：

- **EXISTS 数据存在** — 底层产物文件存在且可读；
- **LATEST 数据最新** — 它是该类数据的最新发现（有更新目录未产出 summary 时如实降级并披露）；
- **SUCCESS 业务成功** — 业务结果成功。

PENDING 是合法业务状态（决策已记录、按规则等待下一开盘执行），显示为独立的 PENDING
芯片，既不标成功也不标失败。缺失数据一律 NOT_STARTED / UNKNOWN，绝不使用占位指标。

## 路径解析（P0）

- 运行产物/状态：`C:\shutu` 绝对根（`discovery.SHUTU_ROOT`），轮转目录按目录名时间戳自动发现；
- 仓库证据（R7 registry / AI 轮次报告）：**包含本 cockpit 模块的检出根**（`discovery.REPO_ROOT`
  由 `__file__` 推导），无任何 `.claude\worktrees` 硬编码路径（测试钉死）。

## 测试

```powershell
python -m pytest tests\realops\test_cockpit.py -q
```

核心用例以临时目录夹具离线运行（发现/轮转/三态/影子/DeepSeek/学习/AI 轮次/调度/无虚构数值）；
`C:\shutu` 真实产物存在时额外执行真实数据版校验，缺失时 `pytest.skip`。
「无虚构数值」校验：页面可见的每个数字必须出现在产物语料中，或属于计数，
或属于声明式推导（净值收益/回撤、权重差值、账本合计、触发规则复算、日期复述）——
测试从原始产物独立复算同一推导。图表 payload 只携带产物原文字符串（浏览器侧才转数值），
每个取值都在语料中核对。测试只读 `C:\shutu`（SQLite mode=ro / 文本读取），不写正式状态目录。

## 只读边界

`cockpit/*.py` 全部 stdlib-only，AST 审计钉死：唯一文件写入是 `generate.py` 生成的报告本体；
SQLite 一律 `mode=ro`；无 subprocess、无网络调用；不导入 oms/risk/broker/business 模块。
`refresh.ps1` 额外写入的只有本目录的 `schedule_snapshot.json`（任务计划程序的只读查询缓存）。
