# R10 实时市场认知与智能分析升级 — T0 评估与总体方案

> 状态: **APPROVED · T0 已裁决并启动**（2026-12-07 用户裁决：D1–D5 原则批准、alpaca-py 0.45.0 锁定、研发分支 `r10/market-intelligence`、状态目录 `C:\shutu\state_r10_dev\`；增量研究改为 G0–G4 五组对照；SEC EDGAR 纳入正式交付；生产轨纠偏见 §1）。
> **T0-R1 最小修订（同日裁决）**：G0–G4 统一定义（共享日线基准，G4−G3=LLM 独立增量）；FRED 许可核查前不持久化真实数据；新增 **AUTH-INFO-SOURCES** 独立数据授权；**七类时间 PIT 契约**；SDK 锁定版验证矩阵；状态/预算/传输权限隔离强化——正文中以 **P0-A…P1-F** 标注。
> 日期: 2026-12-07 · 生产基线: e3cb183（冻结，不动）
> 依据: 用户 R10 任务书（2026-12-07 提供）+ 6 路外部尽职调查（`docs/plans/R10_t0_reports/`，全部 2026-12-07 检索，URL 与时间戳见各报告）
> 诚实性: 外部结论按 DOCUMENTED / API_VERIFIED（本机实测）/ UNVERIFIED / INFERRED / BLOCKED 标注；无实测支撑的推断一律标 [I]。

---

## 0. 本阶段硬边界（任务书 §2/§11 重申，全文有效）

- 生产冻结 e3cb183 不动；AUTH-C 自动运营照常，12-08 运行验收独立完成。
- Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE_TRADING=PROHIBITED。
- 本阶段**不含**新增真实网络访问授权、付费订阅授权、真实券商下单授权——真实数据源连接一律先过对应 AUTH 门。
- 研发在独立分支 + 隔离状态目录；不干扰生产调度、账户账本、预算账本、既有授权。
- 文档合并与生产部署分开管理（PR#10 模式）。

## 1. 生产线交叉状态（2026-12-07 核对纠正——原"待裁决"描述已过时）

- 12-07 PARTIAL(7) 缺陷**已修复、已合并、已部署**：PR #9 合并（main = e3cb183），重冻结部署 VerifyOnly 12/12 PASS，ShutuDailyRun Ready（12-08 06:30 触发）；修复 TDD 完成，沙箱重放 12-02/12-03 exit 0（`artifacts/evidence/ops/2026-12-07_defect_closure/CLOSURE_REPORT.md`）。
- Operational 调度器日志已由操作者启用——自 12-08 触发起验收可引用逐事件调度记录（此前各日以 Task Info + 运行目录为准，如实区分）。
- AUTH-B-R7 rider **选项 B** 已裁决：scope 维持 Fed-only，R7 真实 LLM 研究暂停维持，历史证据保留。
- **12-08 = §3 正式运行验收**：判据 = acceptance evidence `status=COMPLETED` + blend `wrote=true` + freeze_check exit 0 + cockpit 重生成。严格遵守 AUTH-C 停止条件，**不提前宣布验收成功**。
- R10 研发不得干扰 12-08 验收与任何生产状态（`C:\shutu\ops_repo`、生产状态目录均不触碰）。

## 2. T0 本地盘点 — 现有架构复用面

### 2.1 A线（实时行情）基线
- `apps/market_gateway/alpaca_feed.py` — `AlpacaIexDailyBarFeed`：preregistration 绑定、host/path allowlist 传输、交易日历 + poll window、receipt-chain（`s8-receipts-v2`）。日线采集原样保留；实时线为同应用新模块，沿用同一传输纪律。
- `apps/market_gateway/historical_bars.py` — 分页 ranged bars + 请求预算（发前计数）；`offline_fixtures.py` 的 `ScriptedBarsClient`/`GuardedGetClient` 是离线 Fixture 与模拟流验证的基础。
- `src/trading_lab/contracts/events.py` — `MarketBar`（`ts_event_utc`/`ts_available_utc`/`quality`/`adjustment`）可直接承载 1m/聚合 bar。
- **SDK/自有封装责任划分（裁决 §2）**：alpaca-py 负责 transport 级自动重连、指数退避+抖动、websocket keepalive、重连后重订阅；自有流封装负责应用级心跳/陈旧检测（407 慢客户端断连可能不可达）、gap 检测与授权范围内补齐、订阅状态核验、405/406/407 处理与审计——职责不重复实现。
- **版本与验证（T0-R1 P1-E）**：锁定 alpaca-py 0.45.0；对**实际锁定版本**测试重连/退避/心跳/订阅恢复/迟到修订；核查传递依赖与现有运行环境兼容性；禁止重复实现 SDK 已有能力。凭据：**区分既有生产 AUTH-A 凭据与 R10 专用凭据需求，不重复开户**；注意 IEX 每密钥单连接限制（研究流与生产采集并发需独立凭据，AUTH-A-RT 审批时定）。

### 2.2 B线（多源事件）基线 — PIT 机制已存在
- `src/trading_lab/data/historical.py` — `HistoricalBarRecord` 三时间戳 + `pit_evidence_level`（VERIFIED/ASSUMED/UNKNOWN，fail-closed，假设永不冒充供应商事实）。
- `src/trading_lab/data/snapshot.py` — `SnapshotManifest`（内容哈希 + provenance + knowledge_cutoff）+ `research_admissible`（available_at ≤ cutoff）。
- `src/trading_lab/data/acceptance.py` — 冻结序 `evaluate_purpose`（license→未知事实→零分母→PIT→覆盖→质量）；事件级规则 `announced_or_published_before_use` 已在词表 → 统一事件模型的 available_at 语义有现成落点。
- **缺口**：尚无统一事件契约（news/macro/filing 类）、无多源适配器、无事件存储。→ 本阶段新建。

### 2.3 C线（LLM）基线 — 网关/预算/门全在位
- `apps/llm_gateway/deepseek_client.py` — `CostedDeepSeekClient` fail-closed 激活链：attested `provider_activation` 文档 → 环境密钥（值盲）→ 每次调用前 `CostLedger` 硬预算 + 硬调用数 → 按 `usage` 实际记账 + append-only 调用日志。scope 字段记录允许送入的内容范围；`monthly_cap_usd` 已有（任务书：月帽关闭）。
- `src/trading_lab/validation/ledger.py` — `ExperimentLedger`（链式防篡改、单写者、`max_llm_usd`）。
- **缺口**：六类事件分析模板与结构化输出 schema、事件驱动触发器、后效跟踪。→ 本阶段新建，网关与预算机制不动。

### 2.4 R6/R7 基线
- `src/trading_lab/validation/protocol.py` — 冻结 `EvaluationProtocol`（arms、等基契约、`budget_limits`、gates、`NO_INCREMENT`/`INCONCLUSIVE` 词汇）。
- holdout sealed（`validation/holdout.py`，M9 一次性解锁）；`EvidenceState`/`DeploymentState`/`StrategyRole` 枚举齐备。
- → **G0–G4 五组对照**（统一定义见 §6 R1：共享日线基准；G4−G3=LLM 独立增量）= 新 protocol 版本下的 arm 设计，不自动晋升。

### 2.5 D线基线
- `cockpit/` — stdlib-only 只读生成器（SQLite `mode=ro`、仅写一个 HTML、不 import oms/risk/broker、本地 echarts.min.js）；三态纪律（EXISTS/LATEST/SUCCESS）+ 诚实契约（无虚构、无占位、反伪造测试）。
- → 市场认知页照此契约新增独立 block 模块 + 页面；空数据如实渲染。

## 3. T0 外部评估汇总（6 路，全文见 `docs/plans/R10_t0_reports/`）

| 源 | 集成结论 | 许可证/权益 | LLM 传输 | PIT 机制 | 工作量 |
|---|---|---|---|---|---|
| Alpaca (行情/News) | **REUSE_AS_SDK**（alpaca-py）+ 自有流封装 | 个人非商业；News 无 AI 条款 | 行情元数据可；**News 正文不进 LLM（裁决 D3）** | 无 available_at 字段 → 入库时派生 | S–M |
| GDELT | **THIN_ADAPTER** | 无限使用+再分发，**强制署名** | 元数据**进入 LLM 前需许可核查+实际授权**（裁决 §5）；出版方正文**不可** | `DATEADDED`（15min）+ 快照 lineage | S |
| Fed RSS/新闻稿 | THIN_ADAPTER | Public domain，署名即可 | **可**（现有 Fed-only 授权内） | RSS pubDate 精确 GMT | S |
| FRED/ALFRED | THIN_ADAPTER | **2024-06 ToU 存储/第三方传输限制**（见 D2） | **不进 LLM（D2 已裁决）**；**许可核查前不持久化真实数据** | ALFRED vintage（**日粒度**——不得冒充盘中精确 PIT，修订历史一等公民） | S |
| BLS | THIN_ADAPTER | 公共数据，署名+免责声明 | 可 [I] | 无 vintage API → 自建快照 + ALFRED 补历史 | S |
| BEA | THIN_ADAPTER | 公共数据，固定声明文案 | 可 [I] | current-vintage-only → 自建快照 | S |
| SEC EDGAR | THIN_ADAPTER | **SEC 创作内容 public domain（17 USC §105）；企业申报内容由申报人提交、本质公开但含第三方版权内容（图片/转载需剥离）；EDGAR 系统条款约束访问方式**（T0-R1 P1-E 修正） | 可 | `acceptanceDateTime`（强证据，**非无条件=公开可用时间**）+ append-only 快照（accession 粒度双时态） | S/M |
| FinBERT | **默认不集成**（deferred） | ProsusAI CC BY-NC-SA 4.0（RESTRICTED）；finbert-tone **BLOCKED**（无证） | — | — | R6/R7 实证后再议 |

**依赖决策（新增运行时依赖申请，按仓库纪律记录用途/许可证/替代方案）：**

| 依赖 | 用途 | 许可证 | 替代方案 | 决策 |
|---|---|---|---|---|
| `alpaca-py` | Alpaca REST 类型化客户端 + WS 流基础 | Apache-2.0 | 全自建 HTTP/WS 客户端（高成本易错） | **申请采用**（D1） |
| `gdeltPyR` | — | GPL-3.0，2023 停更 Alpha | 自写薄适配 | **拒绝** |
| `bls` (PyPI) | — | GPL-2.0 | 自写薄适配 | **拒绝** |
| `fredapi` | — | Apache-2.0 但 stale Beta | 自写薄适配 | **拒绝** |
| `edgartools` | — | MIT，活跃 | 仅作代码参考，不进运行时 | **拒绝（运行时）** |
| `beaapi` | — | CC0 但不成熟 | 自写薄适配 | **拒绝** |
| `transformers`/`torch` | FinBERT 本地推理 | — | LLM-judge | **deferred**（FinBERT 不默认集成） |

## 4. 统一架构与依赖图

```
                     ┌────────────────────────────────────────────┐
                     │  D线 cockpit/ (只读)                        │
                     │  market_intel blocks + 独立页面 (ECharts)   │
                     └──────────────▲─────────────────────────────┘
                                    │ 只读 JSON/SQLite(ro)
  A线 apps/market_gateway/realtime/ │
  alpaca-py WS → 自有流封装         │        B线 apps/info_gateway/ (新)
  (重连/退避/心跳/gap检测)           │        fed_rss | gdelt | fred | bls
   → 1m bar → 本地聚合 5/15/30/60m  │        | bea | edgar | alpaca_news
   → MarketBar 契约 (隔离状态目录)   │        各 THIN_ADAPTER (guarded-GET)
                                    │             │ 统一 MarketEvent 契约
                                    │             ▼ (available_at/ingested_at/
                                    │              指纹/修订/许可/LLM标志)
                                    │        事件存储 (append-only + 快照
                                    │        manifest, Snapshot 复用)
                                    └──────────────┬───────────────┘
                                                   │ 事件流
                                    C线 apps/llm_gateway/ 扩展
                                    触发筛选 → 六类分析模板 → 结构化输出
                                    (CostLedger 预算门不变, scope=授权范围)
                                                   │
                                    研究线: EvaluationProtocol 新版本
                                    G0-G4 五组对照 (共享日线基准)
                                    (G4-G3 = LLM 独立增量; holdout SEALED)
```

### 4.1 统一事件模型 `MarketEvent`（草案，映射任务书 §5 全部要求）
新契约模块（建议 `src/trading_lab/contracts/events_r10.py`，沿用 `_Contract` 基类：frozen、closed-world、strict）：

**七类时间（T0-R1 裁决 P0-D，逐项带精度与证据等级）**：

| 字段 | 语义 | 所在记录 |
|---|---|---|
| `occurred_at` | 事件实际发生时间 | 事件 |
| `published_at` | 来源发布时间（vendor fact 时） | 事件 |
| `first_observed_at` | 我们首次观测到（抓取/流式） | 事件 |
| `ingested_at` | 入库时间 | 事件 |
| `actual_available_at` | 实际可用于分析的时间（PIT 硬约束：分析时刻 ≥ 此值） | 事件 |
| `analysis_generated_at` | AI/分析结果生成时间 | 分析记录 |
| `decision_time` | 研究/决策引用时间 | 决策·研究记录 |

配套语义：`time_precision`（秒/分/日/未知——**ALFRED 日粒度不得冒充盘中精确 PIT**；**分钟 Bar 仅在实际可用后进入分析**）；`time_evidence_level`（vendor_fact / derived / assumed——复用现有 VERIFIED/ASSUMED/UNKNOWN 纪律，假设永不冒充事实；**SEC `acceptanceDateTime` 是强证据但不得无条件等同于公开可用时间**）；`revision_of` + 快照语义（修订=新事件指向被修订版本）；`dataset_class`（**HISTORICAL_REPLAY / LIVE_FORWARD 显式区分**）。

其余字段：`event_id`/`source_id`、`source_url` + `credibility`、`category`（macro/monetary/international/corporate/earnings/market）、`entities`（countries[FIPS/ISO 映射]/industries/companies/assets）、`content_fingerprint`（sha256）、`license_scope` + `llm_transmission_allowed`（**来源层声明、仅为必要条件——实际传输许可由 attested 授权 + LLM 网关运行时校验共同决定**，见 §4.3）、`dedup_group_id`/`conflict_state`。

**映射纪律（T0-R1 P0-D）**：GDELT DOC API 与 Event/GKG 原始字段**分别映射**（两套映射表，不混用）；事件级 PIT 复用 `announced_or_published_before_use` 规则 + `SnapshotManifest` lineage（快照日期入哈希）。

### 4.2 各源 PIT 策略
- **GDELT**：`DATEADDED` 做 PIT 连接（EventDate 是发生时间，禁用）；数据集快照日期入 lineage（GlobalEventID 跨重算不稳定）。
- **FRED/ALFRED**：`realtime_start` 强制必填（缺省=最新值，静默 PIT 陷阱）；日粒度，盘中 available_at 用 Fed RSS/发布日历补时刻。
- **BLS/BEA**：无 vintage API → 按发布时点自建 append-only 快照；BLS 季调序列有 5 年回改窗口，**先快照后分析**。
- **SEC**：`acceptanceDateTime`（非 filingDate）为 available_at；amendments = 新 accession = 修订事件；`frames` 端点禁用（非 PIT 安全）。
- **Alpaca 实时**：bar 入库时派生 `ts_available_utc`；WS 有 corrections 通道，迟到修订按事件处理。

### 4.3 状态、预算与传输权限隔离（T0-R1 裁决 P1-F）
- 研发**状态、数据、运行输出、缓存、测试及临时目录**全部与生产隔离：根 `C:\shutu\state_r10_dev\`（生产 `C:\shutu\state\`、`C:\shutu\ops_repo`、生产账本不碰）；测试/临时目录用 pytest tmp 与研发树内路径，永不指向生产路径。
- **禁止创建第二套可绕过全局 DeepSeek 授权上限的真实调用账本**：离线测试一律用独立**模拟账本**（fixture 驱动）；未来获准真实调用时，研发代码接入统一有效授权与全局计数（复用现有 `CostLedger`/`ExperimentLedger` 全局账本），研发不另立真实账本。
- **内容传输权限 = 实际授权 + 运行时校验共同决定**：`llm_transmission_allowed` 只是来源层声明（必要条件）；LLM 网关每次调用前按当前 attested scope 校验内容类别——事件布尔标志永不单独放行。
- 生产集成是最后一个门（PRODUCTION_INTEGRATION_GATE）之后的事。

## 5. 决策点（已全部裁决 · 2026-12-07 用户指令）

D1–D5 **全部原则批准，按推荐执行**：

- **D1** REUSE alpaca-py（锁定 0.45.0）+ 自有流封装；SDK/封装责任划分见 §2.1。
- **D2** FRED 仅用于合规量化研究，**不进入 LLM**；**未完成相应许可核查前，不进行真实数据持久化、归档及学习训练**（离线适配器开发允许）（T0-R1 P0-B）；优先使用原始发布机构（BLS/BEA 等）允许使用的数据，不因 FRED 许可问题阻塞项目。
- **D3** 默认拒绝未验证内容：Alpaca News 正文不进 LLM；**GDELT 元数据进入 LLM 前仍需完成来源许可核查及实际授权**；禁止未经许可抓取出版方正文。
- **D4** FinBERT 暂缓集成。
- **D5** 研发分支 `r10/market-intelligence`；状态目录 `C:\shutu\state_r10_dev\`；T0 文档随文档 PR 合并。
- alpaca-py 0.45.0 作为本阶段唯一新增运行时依赖（已批准）；不再重复开展大型开源方案评估。
- 所有新增真实数据访问及数据向 LLM 传输均须提交相应审批；本次**不授权**新增真实网络访问、付费订阅、扩大 LLM 传输范围或生产部署。
- 统一契约冻结后按 §6 并行开工，常规离线研发任务不再逐项请求批准。

**裁决补充的业务目标（用户指令 §3）**：SEC EDGAR 与企业基本面分析纳入 R10 **正式交付范围**；支持盘前/盘中/盘后/周末重大事件感知；信息采集周期与股票交易时段解耦；建立**统一综合市场分析能力**（多源/多资产/多周期合成研判），而非多个独立分析报告的简单汇总。

## 6. 各线任务分解

**A线（实时行情）** — 先离线后真实，AUTH-A 前不连真实流：
- A1 实时事件契约与 fixture：`MarketBar` 扩展 + 模拟流 fixture（复用 ScriptedBarsClient 模式），重复/乱序/迟到修订处理语义
- A2 流收集器：alpaca-py 封装（auth 消息 10s 窗口、1 conn/endpoint、405/406/407 处理、≥重连退避、心跳/陈旧监测）
- A3 本地聚合：1m → 5/15/30/60m，原始↔聚合可追溯（来源 bar 集哈希）
- A4 缺失检测与授权范围内补齐（REST 分页预算内）、日历/DST 自适应（复用 MarketCalendar）
- A5 AUTH-A-RT 申请包：preregistration + 密钥开通步骤 + IEX 范围 + 18 只观察池（<30 订阅上限）与 SPY/QQQ 交易池分离声明

**B线（多源采集）** — 按鉴权门槛排序实施：
- B1 `MarketEvent` 契约 + 事件存储（append-only + 快照 manifest + 去重/关联/冲突字段）；**HTTP 错误响应一律标记为 OBSERVATION_ERROR/FAILED，永不计入成功摄取**（T0-R1 P1-E）
- B2 无鉴权适配器先行：Fed RSS（API_VERIFIED）→ GDELT（≥5s 节流；元数据入库，送 LLM 待授权）
- B3 需 key/申报适配器：**EDGAR（正式交付范围，裁决 §3——企业基本面分析不无限期推迟）** → BLS（202 轮询/429/大写 ID）→ BEA（100/min 自限速）→ FRED（realtime_start 必填；不进 LLM；**许可核查完成前不持久化真实数据**——先适配器/fixture，后归档）
- B4 Alpaca News 入库（不含 LLM 传输；content 常空的处理）
- B5 各源 PIT 快照归档 + lineage（BLS/BEA 自建，历史 vintage 走 ALFRED——注意其日粒度精度标注）
- B6 **AUTH-INFO-SOURCES 分批审批包**（T0-R1 P0-C）：逐源（访问方式/数据类别/频率/存储/研究使用/保留周期/禁止事项），按业务切片分批，不捆绑无关数据源
- B4 Alpaca News 入库（不含 LLM 传输；content 常空的处理）
- B5 各源 PIT 快照归档 + lineage（BLS/BEA 自建，历史 vintage 走 ALFRED）

**C线（AI 市场认知）**：
- C1 六类分析输出 schema（pydantic，事实现/推断/依据/影响对象/方向/周期/置信度/矛盾证据/未知项/后效字段强制分离）
- C2 事件驱动流水线：采集→去重相关性筛选→本地初筛→LLM 深析→结构化→行情交叉验证→后效跟踪→研究证据登记（预算门全程在环）；采集周期与股票交易时段解耦（盘前/盘中/盘后/周末重大事件感知）
- C3 prompt 模板 + 离线 fixture 端到端（范围=**Fed-only 现状**；GDELT 元数据待许可核查+授权后经 AUTH-B 扩展放行）；**统一综合市场研判**——多源/多资产/多周期合成一个综合分析，不是多份独立报告的汇总（裁决 §3）
- C4 AUTH-B 最小扩展方案起草（分级：GDELT 元数据+Fed 文本先行）

**研究线（R6/R7 联合进化）**：
- R1 新 protocol 版本：**G0–G4 五组公平对照**（T0-R1 P0-A 统一定义）——**所有组共享同一日线基准**：G0 日线 / G1 日线+实时行情 / G2 日线+多源结构化信息 / G3 日线+实时行情+多源信息（无新增 LLM 分析）/ G4 = G3+LLM 综合研判；**G4−G3 = LLM 独立增量评估**；现有 Fed-only LLM 信号统一作为控制变量或排除；明确各组数据可用时间、成本、研究窗口、基准与样本外验证要求；等基契约 + 成本压力 + 消融设计
- R2 多时间尺度特征接入接口设计（离线用日线代理验证管道）
- R3 增量验证框架：比较市场状态识别、风险识别、事件影响评估及策略增量价值；允许 NO_INCREMENT / INCONCLUSIVE；**禁止因功能数量增加而宣称策略有效性提升**；holdout 不动；不自动晋升

**D线（Market Intelligence Dashboard）**：
- D1' `market_intel_blocks.py`（实时状态/热力图/多尺度趋势/宏观日历/事件流/AI 分析+证据引用/事件前后反应/情绪与跨资产/数据质量与延迟/AI 准确性与研究增量）
- D2' 独立页面生成（复用 page.py 骨架与三态纪律）
- D3' 反伪造测试扩展（无真实数据如实标注 UNVERIFIED/NOT_STARTED）

## 7. 数据源清单（状态词汇: DOCUMENTED / API_VERIFIED / UNVERIFIED / BLOCKED_ACCESS / INFERRED）

| 源 | 鉴权 | 密钥现状 | 限额 | LLM 传输 | 状态 |
|---|---|---|---|---|---|
| Alpaca IEX WS/REST | API key+secret | **不存在**（AUTH-A 含开通） | 30 subs；200 REST/min；1 conn | 行情可；News UNVERIFIED | DOCUMENTED；主机 API_VERIFIED(401 预期响应) |
| Alpaca News | 同上 | 同上 | 50/页 分页 | UNVERIFIED（D3） | DOCUMENTED |
| Fed RSS/新闻稿 | 无 | — | 未见明文限额 | **可**（Fed-only 授权内） | API_VERIFIED（RSS 200, 12-07） |
| GDELT | 无 | — | ≥5s 间隔 | 元数据可；正文不可 | DOCUMENTED；API_VERIFIED 但 429 节流（共享出口） |
| FRED/ALFRED | 免费 key（需注册） | 未注册 | 120/min | **待 D2 裁决** | DOCUMENTED；主机 API_VERIFIED（400 错误契约） |
| BLS v2 | 免费 key（**年续**） | 未注册 | 500/day；50 序列/次 | 可 [I] | API_VERIFIED（200, 12-07；403 为间歇抖动） |
| BEA | 免费 key | 未注册 | 100/min（违者锁 1h） | 可 [I] | API_VERIFIED（200, 12-07） |
| SEC EDGAR | 无（申报 UA） | — | ≤10 req/s | 可（申报内第三方版权内容剥离） | API_VERIFIED（data/efts 200；www 文档页 403 限流页） |
| FinBERT (HF) | 无 | — | CPU 可行 (~418MiB) | — | DOCUMENTED；NC 定性待 D4；**默认不集成** |

## 8. 授权清单（本阶段全部 AUTH 需求）

1. **AUTH-A-RT（实时行情扩展）**：A1–A4 离线验证完成后提交申请包 → 签批 → 才连接真实 IEX 流。内容：preregistration、允许主机/路径、18 只观察池、交易池分离声明、密钥方案——**区分既有生产 AUTH-A 凭据与 R10 专用凭据需求，不重复开户**；IEX 每密钥单连接限制下研究流与生产采集并发的凭据方案在包中明示。
2. **AUTH-INFO-SOURCES（独立数据源授权，T0-R1 P0-C 新增）**：**逐源**管理访问方式、数据类别、频率、存储、研究使用、保留周期及禁止事项；与 AUTH-A-RT、AUTH-B-SCOPE 严格区分、分开审批（按业务切片分批，不捆绑无关数据源）。**无鉴权接口 ≠ 已获访问授权**；所有新增真实访问先取得批准。B 线分批准备。
3. **AUTH-B-SCOPE（LLM 内容范围扩展）**：现状 Fed-only（rider 选项 B：暂停维持、历史证据保留）。扩展路线：GDELT 元数据须先完成来源许可核查 + 实际授权，再以新 attested `provider_activation` 文档提交签批；Alpaca News 正文、FRED 数据**不在扩展路线内**。C 线准备最小扩展方案。
4. **运营裁决项**：D4（FinBERT NC，可推迟；D2 已裁决）。
5. **无新付费订阅、无真实下单授权**（SIP $99/mo 明确不申请）。

## 9. 验收矩阵（九门）

| 门 | 判据要点 | 初始状态 |
|---|---|---|
| REALTIME_DATA_GATE | fixture+模拟流全绿（重连/退避/gap/聚合/乱序/修订）；真实 IEX 连接在 AUTH-A 后另计 | NOT_STARTED（源契约 DOCUMENTED） |
| MULTISOURCE_INGESTION_GATE | 每适配器离线 fixture 全绿 + schema 校验；真实摄取按源逐一标注 API_VERIFIED/UNVERIFIED/BLOCKED | NOT_STARTED（Fed/GDELT/EDGAR/BLS/BEA 主机 API_VERIFIED 12-07） |
| PIT_INTEGRITY_GATE | 事件存储 no_lookahead 测试扩展；available_at 语义强制；新数据集全部入 SnapshotManifest；零前视违规 | NOT_STARTED（机制复用现有，测试未写） |
| EVENT_ANALYSIS_GATE | 六类分析 schema 全 fixture 端到端；事实现/推断分离强制；预算门在环 | NOT_STARTED |
| LLM_AUTH_SCOPE_GATE | 新 attested activation 文档 + 用户签批；scope 逐源固化；GDELT 元数据先过许可核查 | PENDING（Fed-only 维持；GDELT 元数据扩展需先完成许可核查+授权申请） |
| MULTISCALE_RESEARCH_GATE | 多尺度管道离线验证（日线代理）；真实 intraday 研究待 AUTH-A 前向窗口 | NOT_STARTED / PENDING_FORWARD_WINDOW |
| INCREMENTAL_VALUE_GATE | G0–G4 五组预注册 protocol（共享日线基准；G4−G3=LLM 独立增量；Fed-only LLM 信号为控制变量或统一排除）；允许 NO_INCREMENT/INCONCLUSIVE；holdout 不动 | NOT_STARTED |
| MARKET_INTELLIGENCE_UI_GATE | 市场认知页生成 + 反伪造测试扩展；空数据如实标注 | NOT_STARTED |
| PRODUCTION_INTEGRATION_GATE | 以上全过 + 用户明示批准；生产冻结不提前触碰 | NOT_STARTED（明确不在本阶段自动触发） |

**R1–R2 里程碑汇报门（T0-R1 裁决 §8）**：

| 门 | 判据 | 初始状态 |
|---|---|---|
| T0_R1_DOC_GATE | 本修订提交 + PR #11 docs-only 合并（CI 对应最新 SHA 绿） | IN_PROGRESS |
| MARKET_EVENT_CONTRACT_GATE | MarketEvent/MarketBar 契约 + 事件存储骨架 + 模拟流 Fixture 冻结；去重/乱序/修订/时间边界/冲突证据/来源许可/**授权拒绝**/状态隔离测试全绿 | NOT_STARTED |
| PIT_CONTRACT_GATE | 七类时间 + 精度 + 证据等级 + 修订/快照 + 重放/前向区分的契约与 no_lookahead 测试全绿 | NOT_STARTED |
| DEV_PRODUCTION_ISOLATION_GATE | 状态/数据/输出/缓存/测试/临时目录隔离实测；无第二真实账本；传输权限运行时校验在环 | NOT_STARTED |
| OFFLINE_VERTICAL_SLICE_GATE | SPY/QQQ 分钟（合成 Fixture）→ Fed 事件 → AI 结构化分析 → 行情交叉验证 → 后效跟踪 → 研究登记 → Dashboard 端到端；全链显式标注"离线模拟"，不冒充实时 | NOT_STARTED |

## 10. 工程纪律附注（本仓库已知坑，研发时适用）
- 重定向 pytest 日志会丢 "N passed" 尾行——以退出码为准。
- 全量 pytest 会重写 3 个已提交 M2 证据日志（pid 抖动）——提交前恢复。
- pwsh 是 Store 别名，harness PowerShell 工具可能中途失效——回退 WinPS 5.1 stdin。
- WinPS 5.1 `Set-Content -Encoding UTF8` 写 BOM——cockpit 读取用 utf-8-sig，refresh.ps1 已 BOM-less。
- A6 claim-race 在 Ubuntu CI 有 readiness flake——验证重叠、`--failed` 重跑、如实记录。

## 11. 明确不做（non-goals / anti-goals）
高频交易；任何真实券商下单；付费订阅（含 SIP）；触碰 holdout；改生产调度/冻结代码；新闻正文抓取进 LLM；相关性表述为因果关系；新闻情绪等同于市场走势；FinBERT 默认集成；无意义依赖扩张。

---

*审批记录：2026-12-07 用户裁决指令——D1–D5 全部原则批准，按 T0 计划并行开工；允许独立分支开发、提交、推送、创建 PR 及离线测试；不含自动合并研发代码或生产部署授权。*
