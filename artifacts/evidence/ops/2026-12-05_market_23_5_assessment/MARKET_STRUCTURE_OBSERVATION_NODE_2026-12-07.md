# 市场结构变化观察节点登记 — 2026-12-07

- 登记日期：2026-12-05（23/5 生效日前一天；首个 Overnight Session 2026-12-06 21:00 ET，
  其成交归 trade date 2026-12-07）
- 依据：操作者裁决《US Equity Market 23/5 Compatibility Assessment》检查内容 §8；
  依最终验收裁决（2026-12-05）§2/§3 修正
- 性质：观察节点登记，供后续研究使用；**不构成任何代码变更、修复授权或开发启动**
- 口径：**DOCUMENT_COMPATIBILITY=PASS；POST_LAUNCH_EMPIRICAL_VALIDATION=PENDING**
  ——下列核对在 23/5 生效后的真实采集数据上逐项通过前，经验证保持 PENDING。

## 节点定义

自 trade date **2026-12-07** 起（首个含 overnight 段的交易日），运营管线在每个
23/5 生效后的采集会话上执行以下核对，并如实记录（PASS/FAIL/PENDING）：

1. 行数归属：每个 NYSE 核心交易日恰一行 SPY、一行 QQQ；**无周末日期行**
   （周日 21:00 ET 起的 overnight 成交归周一 trade date）。
2. 时间戳：`ts_event_utc` 仍为当日 `21:00:00Z`（16:00 ET 收盘）。
3. Feed 纯净度：`source=alpaca_iex`、`interval=1Day`、`adjustment=RAW` 不变；
   volume 连续性核对定位为**异常预警**：阶跃提示疑似 feed 混入或供应商语义变更，
   须与行数归属、时间戳、交易日归属核对**共同**评估——**不作为数据契约未变化的
   唯一证明**（最终验收裁决 §2）。
   官方语义备查（Alpaca FAQ）：1Day **OHLC=常规时段成交**（T 不更新）；
   1Day **Volume 含扩展时段成交**（T 更新）。
4. OHLCV 合理性：相对前窗范围连续，无异常缺口。
5. 交易日归属：与本仓 `configs/current_calendar.yaml`（NYSE 2026 集合）一致。
6. 可用性假设：`ts_available_utc` 仍为次日 09:30 ET（PIT_ASSUMED_NEXT_OPEN）。

## 既有观察项（保留，不阻塞运营；最终验收裁决 §2 明确保留）

- **IEX post 尾部 Volume 完整性（先存，非 23/5 引入）**：官方语义下 1Day Volume
  含 IEX 扩展时段成交，IEX post 至 17:00 ET 收市；同日采集（21:15 UTC ≈ 16:15 ET）
  的日线 **Volume 可能缺失 16:15–17:00 的成交量尾部**（OHLC 不受影响——常规口径
  16:00 已收）。23/5 前后无变化；历史基线为批量采集最终值，缺口仅存在于同日采集
  路径。当前管线无重采路径（update 拒绝已存在 events.jsonl）——仅在出现显式需要
  时另行申请。

## 分阶段观察（20/60/120 有效交易日）

利用**现有正常运营采集数据**分阶段汇总（不增加行情调用、不购买数据、不改变策略
及评价口径、不自动扩大授权）：

| 阶段 | 触发 | 产出 |
|---|---|---|
| S1 | 累计 **20** 个有效前向交易日（历史补算交易日不计入） | 上表 1–6 项逐项结论 + volume 连续性预警汇总 |
| S2 | 累计 **60** 个有效前向交易日 | S1 复核 + 与历史基线分布对照（OHLC/Volume 口径分别评估） |
| S3 | 累计 **120** 个有效前向交易日 | 结构性结论定稿；仅证据汇总，不触发开发 |

每阶段结果如实记录（PASS/FAIL/PENDING/INCONCLUSIVE 零分母如实标注）；与运营观察
模式（≥20 有效前向交易日）共用同一数据，不重复采集。

## 研究假设纪律（防虚构）

- overnight-fill vs core-open-fill 差额研究保留为**未来假设**：在取得真实夜盘价格
  （需另行授权的数据路径）之前，**不得虚构成交及收益**；模拟账本若涉足该假设，
  必须显式标注输入为假设而非市场证据。
- 本节点一切结论只引用 `source=alpaca_iex` 已采集数据与官方文档，不引入外部
  未授权数据。

## 供应商变更监视点（每月或事件触发时核对）

- Alpaca "combined historical bar data / 24/5 bar data" 上线公告（docs 已声明意向，
  无交付日期）→ 若改变 `feed=iex` 1Day 聚合语义须重新评估。
- IEX 是否宣布 overnight/时段变更（iextrading.com Trading Alerts Archive）。
- SIP overnight 数据（21:00–04:00）对付费层的呈现（本仓不使用 SIP，仅跟踪）。

## 触发升级的条件（对应裁决 §输出 IMMEDIATE_CHANGE_REQUIRED）

- 出现周末日期行 / ts_event 位移 / volume 阶跃 / 行数缺失或多余 →
  记录证据并提交最小化修复申请（走阶段门，不直接改冻结代码）。
- 其他一切情况：仅记录，不行动。
