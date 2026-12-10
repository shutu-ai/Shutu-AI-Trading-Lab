# D2_REAL_MARKET_GATE — 修复后真实常驻运行验证（进行中 → 今日收盘后收口）

- 日期：2026-12-09（UTC）
- 代码：r10/phase3-real-runtime @ 1dea7a8（重启 1，Batch-1 记录，SPY/QQQ）
- 重启方式：STOP 停止文件优雅退出（旧 pid 34980 于 ~16:07:2xZ 退出）→
  launch_r10.ps1 重启（新 pid 15300，16:07:29Z 启动）
- 状态前置：checkpoint 已隔离（冷启动，无污染水位）；D2 根因修复 +
  可观测性已上线（heartbeat.modules.stream_diagnostics 首次落盘即工作）

## 修复后首个真实时段观测（16:07:29Z 启动 → 16:17:41Z 快照，市场盘中）

| 指标 | 值 |
|---|---|
| transport_state | SUBSCRIBED |
| health | **HEALTHY**（detail 空） |
| 市场帧（market frames） | 20（8.5 分钟） |
| 已入账 bar（admitted） | 14 |
| 已落盘 bar（stream/bars/2026-12-09.jsonl） | 20 行 = SPY 10 + QQQ 10，**全部 source=alpaca_iex（实时通道）** |
| malformed_refused | **0**（修复前：每一根真实 bar 均在此静默拒绝） |
| premature_refused | 6（分钟内逐步报价，按设计审计不入账） |
| 重连 / 传输错误 | 0 / 0 |
| 新鲜度 | 24.1s（< 90s 阈值） |
| 最后分钟 close | SPY/QQQ = 16:17:00Z（与墙钟同步推进） |
| 首根实时 bar | 分钟 16:08:00Z，收到于 16:08:59.66Z，落盘于 16:09:24Z（启动后 ~2 分钟） |

样例行（逐字节来自磁盘）：
`{"asset_id": "QQQ", "close": "654.08", ..., "source": "alpaca_iex", "ts_available_utc": "2026-12-09T16:08:59.659501+00:00", "ts_event_utc": "2026-12-09T16:08:00+00:00", "volume": "571"}`

## 判定

- **D2_RUNTIME_FIX_GATE: PASS**（离线实证 + 实盘 8.5 分钟连续真实交付；
  修复前该项目历史实时交付为零 —— 12-08 验收短窗外全部为 REST 补齐）。
- **D2_REAL_MARKET_GATE: PASS_WITH_SCOPE（待收盘收口）** — 本文件快照
  截至启动后 8.5 分钟；全天覆盖统计（实时覆盖率 vs 补采覆盖率、断供
  时长、缺口清单）按授权 §9 在收盘（21:00Z）后基于真实运行记录另行
  出具（FULL_SESSION_COVERAGE_GATE）。D4 补采窗口 = [14:30（开盘）,
  16:08（恢复）]，与实时通道严格分离。

## 边界诚实

- 本轮重启仅 Batch-1（SPY/QQQ）；Batch-2（18-ETF）独立重启激活紧随
  其后（签批记录要求"落地并经独立重启后生效"）。
- 数据面此前从未被真实证明 —— 本文件不追溯声称任何修复前的实时能力。
