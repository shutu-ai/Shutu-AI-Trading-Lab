# R7 C线：AI 自主研究闭环 — 设计（Phase 1 骨架 + Phase 2 闭环）

> 唯一权威：本文档是 R7 C线（Phase 1：成熟开源评估 + 最小骨架；
> Phase 2：确定性假设枚举 + 等基独立验证 + 失败归档闭环）的设计记录；
> 全局盘点与验收矩阵仍以 `docs/plans/R5-R7_master_plan.md` 为准。
> 状态头（五分判定，禁止混类）：
> **DEV ✓（骨架+闭环+测试）｜HIST-EXP ✓（本轮产出，见 §6）｜FWD-RUN ✗｜EFF ✗ 未证｜AUTH n/a**
> **本文档中任何"研究结论"均为 UNVERIFIED：历史实验 ≠ 策略有效性；
> 因子值 ≠ 交易信号；登记簿 PASS ≠ 盈利证据。**

## 1. 目标与非目标

### 1.1 Phase 1 目标

1. 评估 Qlib 与 RD-Agent 是否引入（结论：**均不引入**，见 §2）；
2. 设计自主研究闭环（假设生成 → 因子候选 → 等基独立验证 → 失败归档 → 策略进化），每一环绑定复用/新增组件（§3）；
3. 落地最小骨架：3 个预注册确定性因子（纯函数）+ append-only 实验登记簿 + 真实测试。

### 1.2 非目标（Phase 1 明确不做）

- **不安装 Qlib / RD-Agent**（本轮只评估）；
- 不执行 LLM 生成的代码（S1 的 LLM 输出是文本假设，不是可执行代码；新增因子只能经人工评审的 PR 预注册）；
- 不跑真实历史实验（S3 驱动器接入是 Phase 2）；
- 不触碰安全门 / 授权链 / A线运行入口；
- 不修改 `business/` 等他人模块（只读复用）。

## 2. 成熟开源评估（检索日期 2026-11-30）

证据规则：供应商/官方仓库证据标注来源 URL 与检索日期；营销描述 ≠ 实测结论。
以下所有条目为 **DEV 文档结论（UNVERIFIED 运行证据）**——本项目未实际安装运行两者。

### 2.1 评估矩阵

| 维度 | Qlib（microsoft/qlib） | RD-Agent（microsoft/RD-Agent） |
|---|---|---|
| 许可证 | MIT（GitHub LICENSE；实测核对于仓库主页） | MIT（同上） |
| 数据格式要求 | 自有二进制 `.bin` 格式：CSV/Parquet 须经 `dump_bin.py` 转换；快速上手默认下载 `cn_data`（中国市场）；官方数据集下载当前因"更严格的数据安全政策"被禁用、指向社区源；Alpha158/Alpha360 因子库标注 US Market √，但 SPY/QQQ 未见官方点时（PIT）数据支持 | 不强制自有数据源（本地文件夹/本地路径均可，如 `DS_LOCAL_PATH`、财报文件夹）；但其 quant 场景（RD-Agent(Q)）与 Qlib 集成，实际走 Qlib 的 `.bin` 数据格式 |
| 平台 | Linux/Windows/macOS 徽章；`run_all_model.py` 仅 Linux；源码安装需 numpy/Cython 编译 | **仅 Linux + 必须 Docker**（README 明示；Python 3.10/3.11）——本项目运行环境为 Windows 11 + PowerShell（daily_run.ps1），无 Docker 依赖 |
| 与本项目架构兼容性 | 冲突点 1：Qlib 自带完整回测/交易所/组合引擎 → 与本项目"一个职责只有一个正式实现"（AGENTS.md 规则 4）直接冲突，等于引入第二套 OMS/回测权威；冲突点 2：其评估默认产出 IC/年化收益等标签，而本项目因无公司行动数据禁止 total-return 标签（research.py 头注的诚实性纪律无法在 Qlib evaluator 内保持）；冲突点 3：等基契约（basis_contract.py 的 snapshot_sha256/sessions_sha256/code_sha 绑定）要求所有 arm 消费同一快照并披露同一基础——Qlib 的数据转换链在其体系内另行缓存/切片，等基审计需重建整条链 | 冲突点 1：**LLM 依赖方式不兼容**——RD-Agent 经 LiteLLM 自带 HTTP 栈直连模型（要求 ChatCompletion + json_mode + embedding；DeepSeek 为实验性支持且因缺 embedding 需另配 SiliconFlow 之类供应商），绕开本项目 DeepSeek 网关的既有防线（`business.providers.LLMClientFactory` 默认拒绝、`CostLedger` 预调用预算闸、`sanitize_prompt` DATA-FENCE 输入防线、analyzers 输出侧指令形态拒绝）→ 引入即产生一条未设防 LLM 路径；冲突点 2：其 D 组件自动生成并**执行**因子/模型代码（自治代码执行循环），与本项目安全姿态（LLM 只分类文本、永不触及交易/执行/风控/权限）相抵触；冲突点 3：Linux+Docker 平台不匹配 |
| 引入成本 | 重量级依赖树（numpy/pandas/LightGBM/Cython 构建）+ 数据转换工程 + 第二引擎的测试/审计面 | LiteLLM 供应链 + Docker/WSL2 环境搭建 + 未设防 LLM 路径的安全审计 + Qlib 数据格式间接耦合 |
| 维护风险 | 最新 tag v0.9.0（2022-12-09），main 分支活跃但含未发布 breaking 变更（版本漂移风险） | 活跃（2025 论文/集成），但迭代快、API 面大 |

来源（检索 2026-11-30）：
- https://github.com/microsoft/qlib （许可证、数据格式、平台、维护状态、US/China 数据集）
- https://qlib.readthedocs.io/en/latest/component/data.html （dump_bin/CSV→bin 转换）
- https://qlib.readthedocs.io/en/latest/advanced/PIT.html （PIT 数据库设计——思想参考）
- https://github.com/microsoft/RD-Agent （许可证、LiteLLM/DeepSeek 后端、Linux+Docker 要求、场景清单）
- https://arxiv.org/html/2505.14738v1 （R&D-Agent 学术描述——循环结构参考）

### 2.2 结论：复用什么 / 为什么不引入

**不引入 Qlib。** 复用的是思想而非代码：
1. **PIT 版本化思想**（`date/period/value/_next` 每行一个修订版本）——本项目快照层已按 PIT 可用时间戳（`ts_available_utc`）实现同等纪律，无需 Qlib 文件格式；
2. **Alpha158/Alpha360 作为候选因子目录**——Phase 2+ 逐条挑选、改写为纯函数、经 PR 预注册进 `factor_library.py`（公式目录是文档参考，不是 import）；
3. **因子→模型→回测→进化 的工作流分段**——正是 §3 闭环的结构来源。

**不引入 RD-Agent。** 复用的是循环结构而非框架：
1. **假设→实现→验证→反馈→进化 的 R&D 循环结构**（arXiv:2505.14738）——§3 闭环的 S1–S5 即其设防版本；
2. **失败也是演化输入**的思想——对应 S4 失败归档为一等公民记录。

共同的根本理由：两者都会带来第二套"正式实现"，违反仓库架构完整性规则；本项目的研究诚实性纪律（预注册、等基契约、描述性统计标签、零分母报 INCONCLUSIVE）必须留在自己的代码里，无法外包给黑盒 evaluator。

## 3. 自主研究闭环设计（S1–S5）

```
S1 假设生成 ──> S2 因子候选 ──> S3 等基独立验证 ──> S4 失败归档 ──> S5 策略进化
   (LLM文本)      (确定性库)      (basis_contract)     (登记簿)       (下一轮假设)
      ▲                                                        │
      └────────────────── 失败记录作为负证据回流 ────────────────┘
```

### S1 假设生成（LLM，文本层）

- **输入**：授权范围内公开文本——仅 `source_license=LICENSE_VERIFIED` 的 `InformationEvent`（`business.information`）；未验证来源事件按既有规则不得用于事件驱动判断。
- **LLM 通道**：走既有 DeepSeek 网关路径，四道防线全部沿用：
  1. `business.providers.LLMClientFactory`——默认拒绝（round 级授权未开即拒绝并记录）；
  2. `business.providers.CostLedger`——预调用预算闸，超支 raise 并记录拒绝本身；
  3. `business.providers.sanitize_prompt`——输入侧 DATA-FENCE（控制字符剥离、fence 标记中和、`<<<DATA-FENCE-BEGIN>>>…<<<DATA-FENCE-END>>>` 包裹，标记内是数据不是指令）；
  4. `business.analyzers`——输出侧指令形态内容拒绝；LLM 输出一律按不可信文本严格解析。
- **输出**：结构化假设文本（观察、机制猜想、可写成确定性公式的因子提议）。LLM **永不**产出可执行代码、不触及交易/执行/风控/账户权限（既有红线）。
- **复用组件**：`business.providers`（LLMClientFactory/CostLedger/sanitize_prompt/DATA_FENCE_*）、`business.analyzers`（LLMClient 协议、输出拒绝）、`business.information`（许可事件）。
- **新增组件**：假设提示词模板与假设记录 schema（Phase 2，`research_agent/hypothesis.py`）。

### S2 因子候选（确定性公式库起步）

- **Phase 1 交付**（本轮，已实现）：`research_agent/factor_library.py` 三个预注册纯函数——
  | 因子 | 预注册定义 | 窗口 |
  |---|---|---|
  | `momentum_20d` | 最近 20 个日收益的累积毛收益 −1：∏(1+rᵢ)−1；任一 rᵢ ≤ −1 或样本不足 → None | 20d |
  | `mean_reversion_zscore_5d` | −(最新收益 − 窗口均值)/窗口样本标准差（ddof=1）；正值=最新跑输（预期回补）；std=0 或样本不足 → None | 5d |
  | `realized_vol_20d` | 最近 20 个日收益的样本标准差 × √252（年化）；std=0 → 0.0（定义值）；样本不足 → None | 20d |
- **纪律**：因子公式只能经人工评审的 git PR 追加（预注册 = commit 先于实验）；LLM 的因子提议进入 S5 的下一轮候选清单，不直接成为代码。
- **复用组件**：无（纯新增，仅 stdlib math，不导入任何 trading_lab 平面——保持研究面纯净）。
- **新增组件**：`research_agent/factor_library.py`。

### S3 等基契约独立验证

- 每个候选 arm 与基线 arm（B1 50/50 买入持有）必须在**同一**等基契约下运行：
  `business.basis_contract.build_basis_contract`（snapshot_sha256/dataset_hash/sessions_sha256/code_sha 等真实哈希绑定，占位串不过关）+ `assert_equal_basis`（任一字段不一致 → `BasisMismatch`，不出判定）。
- 驱动器复用 `business.research`：`CurveRecorder`（同步逐段记录曲线——先记录后归档，避免 retro-mark 失败闭合问题）、`curve_metrics`（描述性 Sharpe/DD/利用率）、`max_affordable_qty`/`SIZING_BUFFER`（统一成本与仓位基础）。
- **判定规则**（预注册，先声明后执行）：三值判定 PASS / FAIL / INCONCLUSIVE；
  零分母（样本不足、曲线空、无可用 stamps）→ **INCONCLUSIVE**，如实标注，绝不报 100%；
  判定阈值在每轮实验的预注册文件中先声明（Phase 2 落地 configs/r7_prereg.yaml）。
- **结论标签**：历史窗口内的 PASS/FAIL 只是 **HIST-EXP**；EFF（策略有效性）只有前向窗口（PENDING_FORWARD_WINDOW）后才能标注。
- **复用组件**：`business/basis_contract.py`、`business/research.py`、`backtest/engine.py`（经 business 驱动器间接复用，research_agent 不直接导入 oms/risk/brokers/data）。
- **新增组件**：Phase 2 `research_agent/validate.py`（装配 arm、调驱动器、产出判定记录）。

### S4 失败归档（append-only 登记簿）

- **Phase 1 交付**（本轮，已实现）：`research_agent/experiment_registry.py`——JSONL append-only：
  - 记录字段：hypothesis_id、factor_name、verdict（PASS/FAIL/INCONCLUSIVE 三值强制）、evidence_path、note；
  - **只增不删**：API 只有 `append`/`read_all`——不存在 update/delete/覆盖方法；
  - **防篡改**：每行携带 seq（1..n 连续）、ts_utc、prev（前一行摘要，首行 GENESIS）、digest（`security.canonical.canonical_digest` 哈希链）；`read_all` 读取即全链验证——中间行篡改/删除/乱序 → `RegistryIntegrityError`，实验永远不在未验证历史上继续（对齐 `validation/ledger.py` 的 verify-before-replay 纪律）；
  - **诚实能力边界**（照抄 ledger.py 的披露口径）：哈希链只检测**保留头尾**的中间删除/篡改；整文件替换与尾部截断链内不可检测，需外部 anchor——Phase 1 未实现 anchor，明确列为 Phase 2 项，不伪称防篡改。
- 失败（FAIL/INCONCLUSIVE）是一等公民：删除/隐藏失败记录在 API 层不可能，进化环以失败为负证据。
- **复用组件**：`security/canonical.py`（canonical_digest）、`validation/ledger.py` 的设计纪律（append-only/verify-before-replay/能力边界披露——借鉴模式，不复用其重预算/锁机制）。
- **新增组件**：`research_agent/experiment_registry.py`。

### S5 策略进化

- 下一轮假设的输入 = 上一轮登记簿（含全部失败记录）+ 上一轮候选因子值 + 新到达的许可文本；
- 晋升路径：登记簿 PASS（HIST-EXP）→ 影子账户前向观察（R5 `business/shadow.py`，FWD-RUN）→ 前向窗口达标后才能进入策略比较（PENDING_FORWARD_WINDOW 解除）→ Champion–Challenger 生命周期（R6）。
- Phase 1 状态：S5 为**设计占位**——无任何策略由此闭环产生（EFF ✗ 未证）。
- **复用组件**：`business/shadow.py`（R5 影子账户）、`strategy_learning/`（R6 学习触发/权重学习）、`configs/r2_research_prereg.yaml` 的预注册模式。
- **新增组件**：Phase 2 `research_agent/loop.py`（把 S1–S5 串成一次可审计的闭环运行）。

### 3.6 模块所有权（对齐 master plan §4）

C线独占 `trading_lab/research_agent/`；只读复用 `business/`、`security/canonical`；
不改 A线（daily_run/run_*）、B线（strategy_learning/）、数据层；
架构检查器口径：`trading_lab.research_agent` 与 `trading_lab.research` 是不同包名
（checker 按 exact-root+subpath 匹配，前缀相似不算命中），研究面不导入 oms/risk/brokers/data 的纪律照守。

## 4. Phase 1 交付物清单

| 文件 | 内容 | 状态 |
|---|---|---|
| `docs/plans/R7_research_agent_design.md` | 本文档（OSS 评估 + 闭环设计） | DEV ✓ |
| `src/trading_lab/research_agent/__init__.py` | 包导出 | DEV ✓ |
| `src/trading_lab/research_agent/factor_library.py` | 3 个预注册确定性因子（纯函数） | DEV ✓ |
| `src/trading_lab/research_agent/experiment_registry.py` | append-only 实验登记簿（哈希链） | DEV ✓ |
| `tests/realops/test_research_agent.py` | 因子纯函数测试 + 登记簿 append-only/不可变测试 | DEV ✓ |

## 5. Phase 2 交付（本轮，2026-12-01）

S1–S4 闭环最小可运行版（确定性起步，无 LLM）：

| 文件 | 内容 | 状态 |
|---|---|---|
| `configs/r7_prereg.yaml` | 预注册：窗口/折/判据/成本压力/试验上限（commit 先于运行） | DEV ✓ |
| `src/trading_lab/research_agent/hypothesis.py` | 预注册假设模板库（3 因子）+ 确定性枚举（factor × symbol − 已登记组合）+ hypothesis_id 内容哈希 + HYPOTHESIZED 登记 | DEV ✓ |
| `src/trading_lab/research_agent/experiment_registry.py`（扩展） | `HypothesisLedger`：假设生命周期账本（HYPOTHESIZED → VALIDATED/ARCHIVED + reasons），同款 append-only + 哈希链；`ExperimentRegistry` 判定簿原样保留 | DEV ✓ |
| `src/trading_lab/research_agent/validate.py` | 等基契约强制（dataset_hash 逐 arm 核对，不匹配 BasisMismatch 拒绝出结论）+ 因子规则 arm（B2 状态机模式、SIZING_BUFFER 同一口径）+ R3 分段独立 WF + 成本压力 x1/x2/x3 + 三值判定（零分母 INCONCLUSIVE）+ 全窗口 FULL_WINDOW_DEVELOPMENT 结构性隔离 | DEV ✓ |
| `scripts/run_r7_research_cycle.py` | 一条命令闭环：枚举 → 逐个实验 → 双账本登记 → next_research_inputs → 报告 JSON+HTML（R3/R2 风格） | DEV ✓ |
| `tests/realops/test_r7_research_cycle.py` | 52 测试：模板/ID/枚举/上限、三值判定手工推导、arm 合成 bars 行为、等基强制、端到端迷你快照、账本防篡改、闭环运行器 | DEV ✓ |

Phase 2 纪律（先声明后执行）：

- **LLM 参与：NONE**——假设全部来自预注册模板；S1 的 DeepSeek 网关通道是 Phase 3，另行审批；
- **试验上限**：每轮 ≤ 12 个假设（`MAX_TRIALS_PER_ROUND`），超出如实披露 deferred；
- **判定输入结构性隔离**：`evaluate_verdict` 只接收 WF/OOS 分段数据——全窗口数字在类型上就无法进入判定；
- **等基强制**：所有 arm（候选 × 成本档、B1 基线）以同一 contract 的 dataset_hash/code_sha 构造引擎，判定前逐 arm 核对；
- **append-only 全程**：假设登记、判定归档、生命周期终态都只增不删；ARCHIVED 必附 reasons（负证据回流 S5）。

## 6. 下一步（Phase 3 建议）

1. S1 LLM 通道：假设提示词模板经 DeepSeek 网关四道防线（LLMClientFactory 默认拒绝 / CostLedger / sanitize_prompt / analyzers 输出拒绝），LLM 输出仍是文本假设、永不成为可执行代码——**Phase 3 已交付，见 §7**；
2. 登记簿外部 anchor 导出（堵住整文件替换/尾部截断的诚实边界缺口）；
3. 前向接入：PASS（HIST-EXP）因子挂影子账户观察（R5 影子线；AUTH 需另行审批）；
4. S5 进化环：把 next_research_inputs 与 LLM 提议合并为下一轮候选清单（仍是 PR 预注册才成为代码）；
5. **命名统一（跟踪项）**：两个运行器（`run_r7_research_cycle.py` 与 `run_r7_ai_cycle.py`）的 `next_research_inputs.falsified` 桶与 HTML "被证伪方向" 标题目前把 FAIL 与 INCONCLUSIVE 合并归档——INCONCLUSIVE（零分母/实验错误）不是证伪，三值语义被标签弱化（数据本身诚实：每条携带真实 verdict + reasons）。统一改为 archived/negative_evidence 或拆分 FAIL/INCONCLUSIVE 两列，需同时改 `hypothesis_gen.load_research_history.falsified_directions`（喂给 AI prompt 的负证据标签）——属 Phase 2+3 全线改名，不在单轮内局部改以免两报告形态分叉。

## 7. Phase 3 交付（本轮，2026-12-01）— LLM 结构化参与（受控研究 DSL）

S1 LLM 通道落地：LLM_PARTICIPATION 从 NONE 升级为 STRUCTURED_DSL。
预注册：``configs/r7_ai_prereg.yaml``（``r7-c-line-ai-prereg-v1``，
commit 先于任何运行）。

| 文件 | 内容 | 状态 |
|---|---|---|
| `configs/r7_ai_prereg.yaml` | AI 轮预注册：每轮 ≤6 个 AI 假设、DSL 词表/边界、防线清单、继承 Phase 2 判据 | DEV ✓ |
| `src/trading_lab/research_agent/dsl.py` | 受控研究 DSL：pydantic 闭集 schema（`DslHypothesis`，extra=forbid）+ 参数化因子纯函数族 + 编译器（规则闭包，无 eval/exec）+ 驱动器（B2 状态机同形）+ 等基独立实验（验证层只读复用） | DEV ✓ |
| `src/trading_lab/research_agent/hypothesis_gen.py` | AI 假设生成：研究历史读取（verify-before-read，负证据一等公民）+ DATA-FENCE prompt + 输出侧严格解析（fail-closed，逐条拒绝并披露）+ 每名额独立调用（≤6）+ HYPOTHESIFIED 登记 | DEV ✓ |
| `scripts/run_r7_ai_cycle.py` | 一条命令 AI 闭环：历史 → AI 假设（≤6）→ 独立等基 WF 实验 → 双账本登记 → JSON+HTML 报告（LLM 次数/费用经网关账本、授权核对清单、拒绝原因全披露）；`--dry-run` 产出 prompt 预览不花预算 | DEV ✓ |
| `tests/realops/test_ai_cycle.py` | 66 离线测试 + 1 可选真实冒烟（默认 skip）：DSL schema/编译手工推导、无 eval/exec AST 扫描、恶意越界回复 fail-closed、预算门（SQLite 账本跨进程/预调用超支拒/调用上限）、端到端闭环 | DEV ✓ |

Phase 3 纪律（先声明后执行）：

- **硬边界**：AI 只经既有 DeepSeek 网关（CostedDeepSeekClient + SQLite
  预算事务 + sanitize_prompt DATA-FENCE + 输出侧严格解析）——未新增
  任何 LLM 通道；假设必须落在受控研究 DSL 内，DSL 外输出 fail-closed
  为 UNKNOWN，绝不解释执行；独立验证层（validate.py/basis_contract）
  本轮零修改（git diff 可证）；研究失败（CLIENT_ERROR/全拒/
  INCONCLUSIVE）是合法结果，如实进报告。
- **登记预算**：每轮 ≤ 6 个 AI 假设（``AI_HYPOTHESIS_CAP_PER_ROUND``）；
  同规则重提 = 同 hypothesis_id = 拒绝重复；调用费用/次数以网关
  SQLite 账本为准逐轮披露。真实 LLM 调用不在本轮执行——首次
  ai_cycle 真实运行属既有授权范围（1000 次/$20，经网关计费），运行
  前核对 ``configs/r7_ai_prereg.yaml`` 与 attested activation 文档。
- **AI 假设 ≠ 人工预注册假设的结论等级**：同一判据、同一等基契约、
  同一 HIST-EXP-UNVERIFIED 标签；PASS ≠ 盈利证据。
