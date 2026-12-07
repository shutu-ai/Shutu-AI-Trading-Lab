# AUTH-A-RT 申请包草稿 — R10 实时行情扩展(DRAFT — 未签批)

> Status: **DRAFT — 未签批**。本文档是申请包准备稿;任何真实连接在签批前禁止(任务书 §6/§7)。IEX 主机 API 层面 API_VERIFIED(401 预期响应,12-07);密钥现状:**不存在**。

## 1. 申请内容

对 Alpaca IEX 实时流(WS)与配套 REST 的只读行情访问授权,范围:

- 主机: `stream.data.alpaca.markets` (WS), `data.alpaca.markets` (REST)
- 订阅: IEX plan(每密钥单连接;30 subscriptions 上限)
- 观察池(18 只,只读行情): SPY/QQQ(交易池) + 观察池 16 只 —— 与既有生产 AUTH-A 交易池**分离声明**:R10 研究流不产生任何订单行为,不共用生产凭据。

## 2. Preregistration(离线验证完成后生效)

- 研究问题: 实时分钟级行情 + 多源事件对日线基准的增量(G1/G3/G4 vs G0,G4−G3=LLM 独立增量)。
- 数据窗口: 签批日起前向;holdout SEALED 不动。
- 用途: 只读研究;存储于 `state_r10_dev`(研发隔离根);无任何下单路径。

## 3. 密钥方案

- R10 专用 key pair(不与生产共享);IEX 每密钥单连接约束下,研究流与生产采集并发方案:独立密钥、独立连接、互不重连干扰。
- 密钥存放: 环境变量/密钥管理器,不入库不入 git。

## 4. 限额与合规

- REST ≤200/min(自限 120/min);WS 1 连接/密钥;405/406/407 处理与 ≥退避重连策略已在 A2 封装设计内(待实现)。
- 不申请 SIP($99/mo 明确不申请)。

## 5. 前置条件(未完成项,如实标注)

- [ ] A2 流收集器(重连/退避/心跳/gap)离线 fixture 全绿 — NOT_STARTED
- [ ] A3 聚合(已交付: `apps/market_gateway/aggregate.py`,20 tests green)
- [ ] A4 缺失检测与授权范围内补齐 — NOT_STARTED
- [ ] 本包用户签批

## 6. 当前状态

**PENDING_PRECONDITIONS** — A3 已离线交付;A2/A4 完成并本包签批前,不发起任何真实连接。
