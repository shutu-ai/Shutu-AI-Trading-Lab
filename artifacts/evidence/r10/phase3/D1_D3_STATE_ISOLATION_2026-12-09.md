# D1_STATE_ISOLATION / D3_FUTURE_WATERMARK — 处置与结构性修复记录

- 日期：2026-12-09（UTC）
- 依据：OPEN_COVERAGE_VERIFICATION_2026-12-09.md 缺陷登记 #1/#3 + 本批次执行授权 §3

## D3 — 未来水位 fail-closed（代码修复）

- `StreamCollector.restore_checkpoint` 新增 **FUTURE_WATERMARK** 拒绝：
  任一水位超前 wall-clock 超过声明容差 `FUTURE_WATERMARK_TOLERANCE_S = 120s`
  即抛 `CheckpointError("FUTURE_WATERMARK", ...)`，拒绝整个 checkpoint
  （与既有 CHECKPOINT_CORRUPT 同等的 fail-closed 姿态——运行时拒绝启动，
  由操作者处置后重启）。容差内（≤120s）视为普通读写时钟偏差，接受。
- 声明依据：真实 vendor 水位 = 最后闭合分钟，到货必然滞后；水位超前
  wall-clock 两分钟以上只可能是模拟态污染或时钟损坏。
- 测试：tests/r10_stream/test_stream_collector.py::
  test_future_watermark_refused_fail_closed /
  test_future_watermark_within_skew_tolerance_accepted。

## 被污染状态文件的隔离处置（本会话执行，全部有据）

| 文件 | 原 mtime（本地 +0200 / UTC） | 判定 | 处置 |
|---|---|---|---|
| `stream/checkpoint.json` | 2026-12-08 14:40:51+0200 (=12:40:51Z) | 12-08 模拟走查写入；水位 SPY/QQQ=2026-12-09T14:36:00Z（写于该时刻之前 = 未来水位）；与 FAIL 记录 mtime 完全一致 | 移入 `stream/checkpoint_quarantined_2026-12-09/checkpoint.json`（字节保留） |
| `stream/coverage/2026-12-09.json` | （12-08 已隔离） | 伪造（声称未发生的会话全覆盖） | 已在 `stream/coverage_quarantined_2026-12-09/`（上一会话处置，本次核实在场） |
| `stream/coverage/2026-12-08.json` | （12-08 已隔离） | 同上 | 同上（本次核实在场，mtime 14:40:51Z 系原文件复制时刻） |
| `stream/coverage/2026-12-07.json` | 2026-12-08 12:55:53+0200 (=10:55:53Z) | **无效**：声称 12-07 会话 390/390 全覆盖、backfilled=380，但 `stream/bars/2026-12-07.jsonl` 不存在——底层是离线扫描的瞬时内存 store，"覆盖"未持久化在任何地方 | 移入 `stream/coverage_quarantined_2026-12-09/2026-12-07.json`（字节保留） |

- 处置后 `stream/coverage/` 为空 —— 诚实状态：**尚无任何已收盘会话
  拥有真实 coverage 汇总**；首个真实汇总将由重启后运行时的真实收盘
  扫描产生（其 still_missing 将如实区分 vendor 无成交分钟）。
- 已知残留污染（记录在案，不删除）：`stream/four29_ledger.json` 含
  `"2026-12-20": 3` 条目（模拟走查痕迹）。真实日门按当日 UTC 日期取数，
  该条目不影响任何真实判定；保留以维持账本连续性，待操作者裁决后清理。

## D1 — 验收/走查状态隔离（结构性修复）

**根因**：`DevStateRoot.bind()` 的缺省路径就是 dev-tree 默认
`<dev_tree>/artifacts/r10_state` —— 恰为常驻生产运行时的状态根。
12-08 验收走查以公开缺省绑定 + 注入时钟驱动 SessionRunner，把模拟会话
的 coverage/checkpoint 写进了真实状态根。既有防生产根门
（PRODUCTION_STATE_ROOTS）不覆盖"dev-tree 默认即生产"这一情形。

**修复**（一处根因，非逐点打补丁）：

1. `DevStateRoot` 增加 `isolation_fixture` 证明标记：仅
   `_bind_isolation_fixture` 置 True；公开 `bind()` 恒为 False。
2. 新 `require_sandbox_root(root, context)`：非 fixture 绑定 + 默认根 →
   `DevRootError("SANDBOX_REQUIRED", ...)`，拒绝发生在任何写入之前
   （duck-typed，非 DevStateRoot 根无法绕过）。
3. 接线点（全部离线模拟会话入口）：
   - `run_acceptance` 的 wiring/dry-run 走查分支 —— 拒绝时**不向被拒根写任何证据文件**；
   - `run_two_session_gate` / `run_adapter_gate`（两个注入时钟场景，正是
     save_checkpoint 的来源）—— 入口拒绝。
4. 范围诚实：生产运行时（run_r10_runtime.py）仍是默认根的合法所有者，
   绑定行为不变（test_production_runtime_keeps_the_default_root 钉住）。
5. 回归测试：tests/r10_runtime/test_state_isolation.py（6 项，含
   "默认根拒绝且零写入 / fixture 沙箱放行 / 两场景拒绝 / 生产绑定不受影响 /
   fixture 布局镜像仍需证明标记"）。

## 诚实边界

- 本机器状态根（worktree artifacts/r10_state）在 12-09 15:03Z 起由常驻
  运行时持有；隔离处置均针对其 stream/ 子树的伪造/无效文件，未触碰
  heartbeat、账本、事件库等活状态。
- 全量回归与 CI 状态见最终报告 REGRESSION_GATE / CI_GATE。
