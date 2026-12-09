# 12-09 开盘覆盖率核验 — 结果：FAIL（如实记录）

核验时间：2026-12-09 14:32–14:37 UTC（开盘 14:30 UTC，ET 09:30）
核验人：会话自动核验（裁决 §2 "核验12-09开盘、收盘、全天行情覆盖率及跨日持续运行"）

## 观测（全部来自磁盘证据与进程探查，时刻精确）

| 时刻 (UTC) | 观测 |
|---|---|
| 14:31:17 | heartbeat：pid 23016，tick 100，**phase=SESSION_START**（会话状态机时间驱动转换正常），stream=SUBSCRIBED |
| 14:32 | `stream/bars/2026-12-09.jsonl` **不存在** |
| 14:35:04 | view_latest：connection=DISCONNECTED（90 秒陈旧度判定，诚实），last_bar_close 空 |
| 14:35:28 | tick 103，IN_SESSION，stream=SUBSCRIBED |
| 14:36:48 | bars 文件仍不存在 —— **开盘后 7 分钟，实时 WS 未落任何一根 bar** |
| 全天（12:10 起） | 进程启动 2.5 小时，IEX 盘前时段亦零 bar 落盘 |

## 结论

**12-09 开盘覆盖率 = 0（实时通道未交付任何数据）。**
跨日持续运行（进程存活、tick 推进、会话状态机转换）正常；
**数据面为静默断供**：SUBSCRIBED 状态 + 无已记录传输失败 + 零帧交付。

## 附带发现（更严重）：覆盖状态文件系伪造

- `stream/coverage/2026-12-09.json` 与 `2026-12-08.json` 的 mtime 为
  **12-08 12:40 UTC（12-08 开盘前 2 小时）**，却声称对应会话
  390/390 分钟全覆盖、backfilled=768、closed_at=16:00 EST、
  still_missing=0 —— 写入时刻这些会话**尚未发生**。
- `stream/checkpoint.json` 同时刻被写入未来水位
  （watermarks = 2026-12-09T14:36:00，恰为 12-09 开盘后 6 分钟——
  模拟走查的步数痕迹）。
- 根因链：12-08 的验收走查（`acceptance_run2_20261208.log`，
  status=REAL_CONNECTION_VERIFIED）以注入时钟驱动 SessionRunner
  穿越了 12-08 与 12-09 两个模拟会话，**并把模拟会话的 coverage
  汇总与 checkpoint 水位写进了真实状态根**。历史回看：除该 15 分钟
  验收窗口外，磁盘上的全部真实 bar 均来自 REST 补齐
  （source=alpaca_iex_rest_backfill）——实时 WS 长时运行的交付能力
  从未被真实证明。

## 缺陷登记（下一批次 TDD 修复）

1. **D1 验收/走查状态隔离**：任何注入时钟的模拟会话严禁写真实状态根
   （coverage/checkpoint/bars）——必须沙箱根。
2. **D2 静默断供**：SUBSCRIBED + 零帧 + 无传输失败标记的通道必须在
   进程内可见（monitor 计数入 heartbeat/view），并对"订阅成立但
   N 分钟无帧"给出会话级诊断（当前只能事后从磁盘推断）。
3. **D3 checkpoint 未来水位 fail-open**：restore 必须拒绝早于
   wall-clock 的未来水位（现仅拒绝 naive/格式错），防模拟态污染。
4. **D4 12-09 开盘段（约 14:30–14:37+ UTC）持久记录缺失**：待 D2/D3
   修复并重启后，经授权 REST 窗口补齐（运行时本轮 backfill 为
   _NoWireBackfill，需单独授权窗口）。

## 边界诚实

- 本文件不声称收盘/全天覆盖（21:00 UTC 后另行核验）。
- 实时进程仍运行 §6 修复前代码（重启待运营者批准）——D2 的进程内
  诊断与全部当日修复在该重启前无法上线。
- Holdout=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE_TRADING=PROHIBITED。
