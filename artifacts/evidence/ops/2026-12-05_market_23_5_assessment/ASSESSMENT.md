# US Equity 23/5 兼容性评估（只读）

- 评估日期：2026-12-05（检索日期同日）；评估者：Claude Code 会话（worktree business-mvp-v01）
- 性质：只读兼容性检查。未修改冻结运营代码、未修改调度、未增加 API 额度、未调用任何 Alpaca API（仅用已采集本地数据 + 公开 web 文档）。
- 授权依据：操作者裁决《US Equity Market 23/5 Compatibility Assessment》（2026-12-05）。

## 1. 外部事实（官方来源，检索 2026-12-05）

| 事实 | 内容 | 来源 |
|---|---|---|
| 生效 | 23/5 于 **2026-12-06（周日）21:00 ET** 开始首个 Overnight Session（NMS 覆盖 21:00–04:00 ET） | NYSE Extended Hours Trading；Sidley 2026-12-04；Alpaca docs |
| 参与所 | **Nasdaq、Cboe EDGX、NYSE Arca、MEMX、24X** 五所（此前隔夜仅在 ATS：Blue Ocean 等） | Alpaca docs "NMS Exchanges 23/5 Overnight (Dec 6, 2026)"；Sidley（SEC 批准：Nasdaq 2026-04-10 加速批准 SR-NASDAQ-2025-109/34-105199；NYSE Arca 2026-05；SEC 34-106941/34-107049） |
| 时段 | Overnight 21:00–04:00（Nasdaq 至 03:55）；Pre 04:00–09:30；**Regular 09:30–16:00（不变）**；Post 16:00–20:00；维护暂停 20:00–21:00（周一至周四） | Sidley；Alpaca docs |
| 开收盘 | "The 9:30 a.m. ET open, the 4 p.m. ET close, and official opening and closing prices do not change." | Sidley（引交易所规则） |
| Trade date 归属 | **21:00–24:00 ET 成交归次日 trade date**；00:00–20:00 归当日；FINRA TRF 同规则；8pm–8pm 日界；结算仍 T+1 | Sidley；Alpaca docs（TRF/CAT 8pm–8pm） |
| SIP | NMS 上线后 **SIP 延伸至 overnight（21:00–04:00）**，含参考数据（LULD 静态带、停牌状态） | Alpaca docs |
| Alpaca 聚合行情 | NMS+ATS 聚合 feed **Dec 6 上线时不提供**；"combined historical bar data…24/5 bar data" 意向中、**无交付日期** | Alpaca docs |
| Alpaca API | 交易 API 无破坏性变更（overnight 仍限价单；routing 透明；未开通 partner 需 CSM onboarding） | Alpaca docs；forum 19616（staff Dan_Whitnable_Alpaca, 2026-08-31） |
| **IEX** | 时段 **Pre 8:00–9:30 / Regular 9:30–16:00 / Post 16:00–17:00**，**无 overnight**，页面无 2026-12-06 相关变更；2026 假日/早收（11-27、12-24 13:00）与本仓 current_calendar.yaml 逐条一致 | IEX 官网 Trading Hours and Holidays |
| 1Day bar 语义（**官方**，2026-12-05 最终验收修正） | 条件 **T**（Extended Hours Trade）对**日线 bar**：**不更新 OHLC**（开/收/高/低，红圈），**但更新 Volume**（绿圈）；对**分钟线**则 OHLC 与 Volume 均更新。日线时间戳按纽约日截断（bar 时间=区间左侧）。**不得把"日线 OHLC=常规时段口径"混同于"全部 OHLCV 排除扩展时段成交"——Volume 含扩展时段成交** | Alpaca Market Data FAQ `how-are-bars-aggregated`（官方；r/alpacamarkets 社区帖与官方一致，已降级为辅证） |

## 2. 本仓契约核对（代码 + 已采集数据，只读）

- 日历：`src/trading_lab/data/calendar.py` — `REGULAR_OPEN=09:30`、`REGULAR_CLOSE=16:00`、`HALF_DAY_CLOSE=13:00`；交易日 = 工作日 − 供给假日表（`configs/current_calendar.yaml`，NYSE 2026 集合，与 IEX 官方一致）。**日期键分类，overnight 不改变交易日归属**。
- PENDING 语义：`historical_calendar.py::session_open_after` — 严格返回下一交易日 **09:30 ET 核心开盘**；`run_production.ps1` 的 `pending_execution_session` = 目标后下一快照会话。**构造性指向核心时段**。
- 采集：`apps/market_gateway/historical_bars.py` — 常量 `feed=iex`、`timeframe=1Day`、`adjustment=raw`，SPY/QQQ 限授权、预算硬帽（30）、冻结许可窗口门。
- 已采集数据实测（`C:\shutu\data\merged\forward_20261201_run_20261202_213859`，SPY/QQQ 各 1597 行，最新行）：
  - `ts_event_utc=2026-12-02T21:00:00Z`（=16:00 ET 收盘，trade date 键控）；
  - `ts_available_utc=2026-12-03T14:30:00Z`（=次日 09:30 ET，`PIT_ASSUMED_NEXT_OPEN` 假设级证据）；
  - `source=alpaca_iex`、`interval=1Day`、`adjustment=RAW`；SPY 12-02 volume 883,412（IEX 量级，非 SIP 全市场量级）。
    口径（官方 FAQ）：OHLC=常规时段成交；**Volume 含 IEX 扩展时段（8:00–17:00）成交**。

## 3. 影响判定

1. **日线语义**（依官方 FAQ 修正口径）：1Day OHLC=常规时段成交（T 不更新）；1Day **Volume 含扩展时段成交**（T 更新）；feed=iex 仅 IEX 成交。23/5 的 overnight 成交对 `feed=iex`：**IEX 无 overnight 时段 → feed 中不存在 overnight 成交 → OHLC 与 Volume 均无 overnight 成分**，结构不变。历史基线（研究窗批量采集）与前向采集口径一致（同 feed、同 timeframe、同 adjustment）。对照备注：SIP feed 下 overnight（T）成交将进入日线 **Volume**（OHLC 仍常规口径）——本仓不使用 SIP，仅作监视项。
2. **调度/发布等待**：06:30 EET 触发不变；21:15 UTC（16:15 ET）等待点对 **OHLC 仍充分**（常规时段 16:00 收盘 + 按纽约日截断）。对 **Volume 存在先存的尾部完整性缺口**：官方语义下 1Day Volume 含 IEX 扩展时段成交，而 IEX post 至 17:00 ET 结束——同日 16:15 ET 采集的日线 Volume 可能缺失 16:15–17:00 的 IEX post 成交量（**~45 分钟尾部；23/5 之前即存在，非本次变更引入**；历史基线为批量采集最终值，同缺口仅存在于同日采集路径）。**保留登记为既有观察项**（观察节点文件），不构成当下阻断。
3. **PENDING 执行**：仍指向下一核心开盘（09:30 ET）。overnight 时段存在于决策与下一开盘之间，真实世界价格路径改变，但执行口径是建模选择，历史/前向可比性不破坏。
4. **潜在未来变更（非当下）**：Alpaca "combined 24/5 historical bars" 上线（无日期）或 IEX 未来开办 overnight 时，需重新核对 1Day 聚合语义。已列入观察节点。

## 4. 2026-12-07 观察节点

见 `MARKET_STRUCTURE_OBSERVATION_NODE_2026-12-07.md`。核对计划（对 23/5 生效后采集的每个交易日）：
(a) 每交易日恰一行、无周末日期行（周日晚间成交须归周一 bar）；
(b) `ts_event_utc` 仍为 21:00Z；
(c) volume 连续性（无阶跃→无 feed 混入）；
(d) OHLC 相对前窗合理性；
(e) 交易日归属与 NYSE/IEX 日历一致。

## 5. 引用清单（均检索于 2026-12-05）

- NYSE: https://www.nyse.com/extended-hours-trading ；FAQ PDF: https://www.nyse.com/publicdocs/nyse/NYSE_Extended_Hours_Trading_FAQ.pdf
- SEC: https://www.sec.gov/files/rules/sro/nysearca/2026/34-106941.pdf ；https://www.sec.gov/files/rules/sro/nasdaq/2026/34-107049.pdf ；https://www.sec.gov/files/rules/sro/nasdaq/2026/34-105199.pdf
- Nasdaq 23/5 Hub: https://www.nasdaq.com/23-5-trading
- Sidley（2026-12-04）: https://www.sidley.com/en/insights/newsupdates/2026/12/235-trading-begins-december-6-a-reminder-for-nasdaq-and-new-york-stock-exchangelisted-companies
- Alpaca docs 23/5: https://docs.alpaca.markets/us/docs/nms-exchanges-235-overnight-dec-6-2026
- Alpaca forum（staff, 2026-08-31）: https://forum.alpaca.markets/t/alpacas-integration-with-nasdaq-23-5-in-december-2026/19616
- Alpaca blog（24/5 execution）: https://alpaca.markets/blog/introducing-stocks-24_5-overnight-with-alpaca-trading-api
- IEX: https://www.iex.io/resources/trading/trading-hours-holidays
- **Alpaca Market Data FAQ（官方聚合规则，权威来源）**: https://docs.alpaca.markets/us/docs/market-data-faq#how-are-bars-aggregated
- 社区（1Day bar 语义；与官方 FAQ 一致，已由官方取代为权威）: https://www.reddit.com/r/alpacamarkets/comments/1jf2qvd/1day_bars
- 辅助: https://corpgov.law.harvard.edu/2026/10/21/nyse-arca-and-nasdaq-to-launch-extended-trading-what-companies-should-consider ；https://mlq.ai/news/what-to-know-about-23-hour-us-stock-trading-before-it-starts-dec-6

## 6. 结论口径（2026-12-05 最终验收裁决 §2 分离要求）

- **DOCUMENT_COMPATIBILITY = PASS**（上线前文档级兼容性结论）
- **POST_LAUNCH_EMPIRICAL_VALIDATION = PENDING**（上线后真实数据验证：以观察节点
  2026-12-07 起的实际采集核对为准，分阶段 20/60/120 有效交易日）
- 成交量阶跃检测定位为**异常预警信号**：阶跃提示疑似 feed 混入或供应商语义变更，
  须与行数归属、时间戳、交易日归属核对**共同**构成证据，**不得**作为数据契约
  未变化的唯一证明。
- overnight-fill vs core-open-fill 研究保留为**未来假设**：在取得真实夜盘价格
  （需另行授权的数据路径）之前，不得虚构成交及收益（与 AUTH-C"禁止伪造运营
  证据"一致）。
