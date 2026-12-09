# D2_ROOT_CAUSE — 静默断供（SUBSCRIBED + 零 bar）真实根因

- 日期：2026-12-09（UTC）
- 状态：**ROOT_CAUSE_CONFIRMED**（离线实证复现 + 实盘证据闭环）；修复已落盘，实盘持续验证待重启后进行（D2_REAL_MARKET_GATE 另行记录）
- 授权依据：本批次执行授权书 §2（"定位真实根因，不得仅依据当前关于 60 秒 tick 泵送的怀疑直接认定根因"）

## 结论（一句话）

**alpaca-py 0.45.0 的 msgpack 传输将 vendor `t` 解码为 `msgpack.Timestamp` 对象；
`RealSdkBridge._normalize` 未能把它转成带时区的 ISO 字符串（产出了
`"Timestamp(seconds=...)"`），下游 collector 的 fail-closed 朴素时间戳门
把每一根真实 bar 都静默拒绝为 malformed —— 于是进程永远停在
SUBSCRIBED、零 bar、零错误。**

60 秒 tick 泵送怀疑被证据排除：泵送节奏异常会延迟/积压数据，不会产生
"零帧 + 零错误 + 订阅回执成立"；且 tick 推进与会话状态机转换均被
12-09 14:31–14:35Z 的实测（tick 100 SESSION_START → tick 103 IN_SESSION）证实正常。

## 证据链（每步可复核）

1. **离线实证（决定性）**：在本仓库 `.venv`（alpaca-py 0.45.0）中
   `msgpack.unpackb` 将 vendor 时间戳 ext 解码为 `msgpack.Timestamp`
   对象（非 pandas Timestamp、非 RFC-3339 字符串）；其 `str()` 为
   `'Timestamp(seconds=..., nanoseconds=0)'`。复现命令见
   tests/r10_stream/test_alpaca_real_factory.py::test_bridge_normalizes_msgpack_timestamp_frames
   （修复前 RED：`bar["t"] == 'Timestamp(se...anoseconds=0)'`）。
2. **链路落点**：`StreamCollector.handle`
   （apps/market_gateway/stream_collector.py）对 `fromisoformat` 失败的
   帧仅 `malformed_refused += 1` 后丢弃 —— 不抛错、不重连、不改状态机
   状态。这正是"静默"的机制。
3. **实盘旁证（12-08 验收）**：
   `REALTIME_FIRST_CONNECTION_GATE_evidence_2026-12-08.md` 记录
   SPY 15 bars / QQQ 15 bars，**mean latency = -1.0s 对全部 30 个样本成立**
   —— 该 -1.0 正是验收 `_collect` 的 except 兜底值：`fromisoformat` 对
   同样的垃圾时间戳字符串抛 ValueError → latency 恒 -1.0。即 12-08
   验收时真实 bar 同样带着坏时间戳抵达，只是验收在传输层计数、未过
   collector，故未暴露。
4. **模式差异（验收 vs 常驻）**：两条路径共用
   adapter → guard → ReconnectingStream；差异仅在泵目标 —— 验收泵到
   `_collect`（传输层计数），常驻泵到 `StreamCollector.handle`（含
   朴素时间戳门）。短窗验收因此"绿"，常驻因此"静默断供"。
5. **观测吻合**：12-09 全天（盘前 2.5h + 开盘后）零 bar 落盘、
   heartbeat=SUBSCRIBED、无传输失败记录、订阅回执（SUBSCRIPTION_MISMATCH
   fail-closed 门）通过 —— 与"每根 bar 被 malformed 门拒绝"完全一致；
   盘前/盘中 IEX 对 SPY/QQQ 持续有成交，vendor 不可能整小时零帧。

## 修复（一处根因，无散弹）

- `apps/market_gateway/alpaca_real_factory.py::RealSdkBridge._normalize`：
  `msgpack.Timestamp`（经 `to_datetime()`，UTC 值）与朴素 `datetime` →
  附加 UTC 后输出 aware ISO 字符串；aware datetime/pandas Timestamp →
  `isoformat()` 保留偏移；字符串不动。docstring 原意即 "UTC ISO-8601"，
  修复使其成真。
- **collector 的朴素/未来时间戳 fail-closed 门保持不变**（安全边界不削弱；
  修复发生在拥有 SDK 解码知识的边界层）。

## 随附 D2 可观测性（缺陷登记 #2 的"进程内可见"）

- 新 `apps/market_gateway/stream_health.py`：会话感知数据健康分类
  （EXPECTED_QUIET / NOT_SUBSCRIBED / NO_BARS_SINCE_OPEN[NO_FRAMES |
  FRAMES_NO_BARS] / STALE_NO_FRAMES / HEALTHY；声明阈值：开盘宽限 300s、
  失帧窗口 90s）。
- 新 `apps/r10_runtime/stream_diagnostics.py` + heartbeat
  `modules.stream_diagnostics`：帧计数（market/control 分列）、解析
  成功/拒绝、bar 接收/落盘计数、最后帧/最后落盘时刻、队列深度
  （bridge/adapter）、重连数、新鲜度、健康判定。
- 边界深度暴露：`RealSdkBridge.pending_frames()`、
  `AlpacaDataStreamAdapter.diagnostics()`、guard 透传。

## 同批关联修复（D3）

- `StreamCollector.restore_checkpoint` 新增 **FUTURE_WATERMARK** 拒绝：
  水位超前 wall-clock 超过声明的 120s 容差即 fail-closed（12-08 模拟
  走查把 12-09T14:36:00Z 未来水位写进了真实状态根；被污染的
  checkpoint 在重启前隔离，见 D3 记录）。

## 诚实边界

- 本文件不声称实盘已恢复：代码修复 + 离线复现闭环已成立；SUBSCRIBED→
  真实 bar 落盘的实盘持续验证在授权重启后按 D2_REAL_MARKET_GATE 记录。
- IEX 盘前时段活跃度低属正常，不作为断供判据（会话感知分类已区分）。
