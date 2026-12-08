# R10 各线进度报告 — 2026-12-07(本轮收口)

> 全链 OFFLINE_SIMULATION;holdout SEALED;PAPER_WRITE=NOT_AUTHORIZED;LIVE_TRADING=PROHIBITED。本轮不含生产部署、合并、push。

## 契约门(任务书 §2/§8)

| 门 | 状态 | 证据 |
|---|---|---|
| MARKET_EVENT_CONTRACT_GATE | PASS_WITH_SCOPE(签批 USER_PENDING) | gates/MARKET_EVENT_CONTRACT_GATE_evidence_2026-12-07.md |
| PIT_CONTRACT_GATE | PASS_WITH_SCOPE | gates/PIT_CONTRACT_GATE_evidence_2026-12-07.md |
| DEV_PRODUCTION_ISOLATION_GATE | PASS_WITH_SCOPE | gates/DEV_PRODUCTION_ISOLATION_GATE_evidence_2026-12-07.md |
| OFFLINE_VERTICAL_SLICE_GATE | PASS_WITH_SCOPE(端到端真实贯通) | gates/OFFLINE_VERTICAL_SLICE_GATE_evidence_2026-12-07.md |

P0-A/P0-B/P0-C/P1-D 全部修复 + 反例测试(详见 gate 文档表格)。

## A线(实时行情)

- **已交付**: 1m→5/15/30/60m 聚合 + 完整性诚实报告(`apps/market_gateway/aggregate.py`;桶不完整不产出、缺口精确点名、来源键+digest 可追溯;20 tests green 含准入语义)。
- **推进中→未开始**: A2 流收集器(重连/退避/心跳/gap)、A4 缺失补齐 — AUTH-A-RT 前不连真实流。
- AUTH-A-RT 申请包草稿就绪(docs/auth/AUTH-A-RT_application_draft_2026-12-07.md)。

## B线(多源采集)

- **已交付**: Fed/GDELT/SEC 三个 PIT-正确薄适配器(`apps/info_gateway/adapters_r10.py`;83 tests green 含真实 EventStore 摄取、GDELT LLM 拒绝、EDGAR 修订链)+ schema 派生 fixtures;EventStore 逐类别授权(P0-B)。
- AUTH-INFO-SOURCES 批次1草稿就绪(fed 正式登记/gdelt PENDING/edgar PENDING_PRECONDITIONS)。

## C线(AI 市场认知)

- **已交付**: 六类分析 Schema(字段强制分离+标签校验)、隔离模拟预算账本、门在环分析流水线(verdict 在调用路径,拒绝不动钱)、行情交叉验证(逐资产)、后效跟踪(PENDING 诚实)、研究证据登记(digest 可复核)。
- 垂直切片端到端贯通(见 slice gate)。

## D线(Market Intelligence Dashboard)

- **已交付**: `cockpit/blocks_market_intel.py` 独立页面(复用 page.py 原语,遵循 cockpit 扁平导入纪律与只读独立保证测试);反伪造测试 6 项;真实运行 HTML + headless Edge 截图已交付。
- ECharts 图表: 有意推迟(表格/chips 已承载数据;避免基础设施细节迭代)。

## 研究线(G0–G4)

- **已交付**: 协议 v2 文档 + 冻结数据接口(`intel/protocol_r10.py`(R10 接口置于 intel 平面,M3 身份范围冻结),9... 8 tests green);五组共享日线基准、G4−G3=LLM 独立增量、NO_INCREMENT/INCONCLUSIVE 一等公民、holdout 不可表达。
- 后续: 实验注册时并入 YAML 协议注册表(协议哈希重算)。

## 生产轨

- 生产冻结 e3cb183 未触碰;12-08 06:30 计划运行未由本轮干预,验收以届时实际运行证据为准。

## 诚实声明(BLOCKED_ENV / 未完成)

- 全量回归: 见 regression_2026-12-07.md(含每项失败明细与处置)。
- Dashboard 截图: Playwright 未安装 → 用系统 Edge headless 完成(非阻塞)。
- A2/A4、真实连接、GDELT 真实摄取: 全部 NOT_STARTED / PENDING 签批,如实标注。
