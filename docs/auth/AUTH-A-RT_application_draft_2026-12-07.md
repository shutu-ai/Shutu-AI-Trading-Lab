# AUTH-A-RT 申请包草稿 — R10 实时行情扩展(READY_FOR_SUBMISSION — 未签批)

> Status: **READY_FOR_SUBMISSION — Batch 1(未签批)**。A1–A4 离线验收已全部通过(见 §5/§6),包内容就绪,等待用户签批;签批前任何真实连接禁止(任务书 §6/§7)。IEX 主机 API 层面 API_VERIFIED(401 预期响应,12-07);密钥现状:**不存在**(`NEEDS_ACCOUNT_OWNER`)。

## 1. 申请内容

对 Alpaca IEX 实时流(WS)与配套 REST 的只读行情访问授权,范围:

- 主机: `stream.data.alpaca.markets` (WS), `data.alpaca.markets` (REST)
- 订阅: IEX plan(每密钥单连接;30 subscriptions 上限)— `NEEDS_ACCOUNT_OWNER`:IEX plan 权益以账户控制台实际显示为准,申请人确认不重复开户、不与生产凭据共享
- 观察池(18 只,只读行情): SPY/QQQ(交易池) + 观察池 16 只 —— 与既有生产 AUTH-A 交易池**分离声明**:R10 研究流不产生任何订单行为,不共用生产凭据。**Batch 1 仅激活 SPY/QQQ 实时分钟行情**;观察池 16 只为 Batch 2,不阻塞 Batch 1。

## 2. Preregistration(离线验证已完成)

- 研究问题: 实时分钟级行情 + 多源事件对日线基准的增量(G1/G3/G4 vs G0,G4−G3=LLM 独立增量)。
- 数据窗口: 签批日起前向;holdout SEALED 不动。
- 用途: 只读研究;存储于 `state_r10_dev` 研发隔离根(**实际路径**:研发树内部 `artifacts/r10_state`,由 DevStateRoot 门强制,git 不入库);无任何下单路径。

### 状态根统一说明(2026-12-08 用户指令 §3)

- T0 裁决曾将研发状态根记为 `C:\shutu\state_r10_dev\`;实际工程交付的 DevStateRoot 门(`src/trading_lab/data/dev_root.py`)以 **fail-closed** 方式强制研发状态必须位于研发树内部 —— `C:\shutu` 整树登记为生产根,`C:\shutu\state_r10_dev` 会被门以 `PRODUCTION_ROOT_FORBIDDEN` **拒绝**。
- 统一裁决:**正式研发状态根 = 研发树内部 `artifacts/r10_state`**(已被 .gitignore 排除);生产隔离门**未因路径配置不一致而放宽**。授权文档(本包与 AUTH-INFO-SOURCES)统一采用该实际路径;`state_r10_dev` 仅作为研发隔离域的名称保留。

## 3. 密钥方案

- R10 专用 key pair(不与生产共享;`NEEDS_ACCOUNT_OWNER`:由账户所有者在 Alpaca 控制台创建);IEX 每密钥单连接约束下,研究流与生产采集并发方案:独立密钥、独立连接、互不重连干扰。
- 密钥存放: 环境变量/密钥管理器,不入库不入 git。

## 4. 限额与合规

- REST ≤200/min(自限 120/min);**每日 REST 总额度自限 2000 次/UTC日**(`AUTH_A_RT_DAILY_REST_CAP`,代码强制、按 UTC 日持久化计数、含失败请求的 wire intent)。
- **1 个 WebSocket 连接**(每密钥单连接);405/406/407 处理与 ≥退避重连策略已在 A2 封装内**实现并测试**;连续 3 次 401/403/406/407 自动断开(AUTH-A-RT 停止条件 #1 的代码化);单日 ≥3 次 429 自动断开(停止条件 #1,适配器 429 日账本代码化)。
- 不申请 SIP($99/mo 明确不申请)。
- SDK 锁定: `alpaca-py==0.45.0`,运行时 `verify_sdk_lock()` fail-closed 校验(版本不符或缺失即拒绝连接)。

## 5. 前置条件(离线验收)

- [x] A1 实时事件契约与 fixture — DELIVERED(Phase 1,PR #12)
- [x] A2 流收集器(重连/退避/心跳/gap)离线全绿 — DELIVERED 2026-12-08:`tests/r10_stream/`(transport 10 + collector 11 tests)
- [x] A3 本地聚合 1m→5/15/30/60m — DELIVERED(Phase 1;2026-12-08 经两日集成验证)
- [x] A4 缺失检测与授权范围内补齐(REST 分页预算内)+ 日历自适应 — DELIVERED 2026-12-08:`tests/r10_stream/`(backfill 9 + runner 6 tests)
- [x] REALTIME_STREAM_OFFLINE_GATE 两交易日集成门 — **PASS**:`artifacts/evidence/r10/phase2/REALTIME_STREAM_OFFLINE_GATE_evidence_2026-12-08.md`(OFFLINE,脚本化传输,无网络)
- [ ] 本包用户签批

## 6. 当前状态

**READY_FOR_SUBMISSION** — A1–A4 离线验收全部通过,集成门 PASS(OFFLINE 标注);等待用户签批。签批前不发起任何真实连接(本机密钥不存在,`BLOCKED_ENV`)。

## 7. 十要素补全(裁决 2026-12-07 §6;签批时可修改)

| 要素 | 值 |
|---|---|
| 主机 | `stream.data.alpaca.markets` (WS) / `data.alpaca.markets` (REST) — §1 已载 |
| 接口 | Alpaca IEX 实时流(WS 订阅)+ 配套 REST 只读行情 — §1 已载 |
| 标的 | **Batch 1(优先)**: SPY/QQQ 实时分钟行情;**Batch 2**: 观察池 16 只 ETF。同包分批激活,**Batch 2 不阻塞 Batch 1** |
| 频率 | 实时流(WS 推送,分钟级消费);REST 自限 ≤120/min(上限 200/min);每日 REST 总额度自限 **2000 次/UTC日**(`AUTH_A_RT_DAILY_REST_CAP`)— §4 已载 |
| 预算 | IEX plan $0/月(`NEEDS_ACCOUNT_OWNER`:以控制台实际权益为准);明确不申请 SIP($99/月);无下单路径 → 零交易成本;研发运行成本仅本机资源 |
| 存储权限 | 仅研发隔离根 `state_r10_dev` = 研发树内部 **`artifacts/r10_state`**(DevStateRoot 门强制;生产 `C:\shutu` 零写入;`C:\shutu\state_r10_dev` 被门拒绝,见 §2 统一说明) |
| 保留周期 | 原始行情 3650 天(研发隔离根内,git 不入库) |
| 数据用途 | 只读研究(G0–G4 对照;增量 vs 日线基准);禁止任何交易/下单用途 — §2 已载 |
| 有效期限 | 自签批日起 **90 天**;到期未续签自动失效并停止连接(草案拟定值) |
| 停止条件 | (1) 连续 3 次 401/403/406/407 或单日 ≥3 次 429 → 自动断开暂停,人工复盘后重启;(2) 授权到期/撤销 → 立即停止;(3) 发现任何订单路径误用 → 立即永久停止并报告;(4) Holdout/生产隔离约束被破坏 → 立即停止 |
| 计划与用途 | **免费计划**;**仅个人只读研究** — §1 已载 |
| 保留周期(修订) | 原始行情保留 **90 天**(草案拟定值,且**不得超出实际许可**;超出许可的数据一律删除) |
| 连接额度说明 | **不同 API Key 不等于获得独立连接额度** — IEX 单连接约束按账户/计划维度计,不因新增密钥而放大 |

## 8. 签批后激活序列(供参考)

1. 账户所有者确认 IEX plan 权益并创建 R10 专用 key pair(`NEEDS_ACCOUNT_OWNER` 项闭环)。
2. 密钥入环境变量/密钥管理器(不入库不入 git);`AlpacaStreamTransport` 凭 AuthorizationRecord 解除 GUARD(当前为 guard-only,BLOCKED_ENV)。
3. **完整正式申请提交用户签署后,才可启动短窗口真实连接验收**:首次连接 = 单日短窗口验证(鉴权 10s 窗口、订阅回执与实际订阅范围核对、分钟 bar 到达、陈旧检测、429 单日停止条件),记录 API_VERIFIED 证据;再做连续交易日驱动。签署前不发生任何真实连接。
