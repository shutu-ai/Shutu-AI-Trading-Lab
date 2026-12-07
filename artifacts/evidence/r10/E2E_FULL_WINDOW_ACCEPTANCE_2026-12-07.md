# R10 §4 端到端业务样板验收 — 完整事件后效窗口 (2026-12-07)

## 交付物

- **HTML**: `e2e_full_window_dashboard_2026-12-07.html`（本目录；即入口实跑写出的 `dashboard/index.html` 副本，file:// 直开、零外部资源）
- **截图**: `e2e_full_window_screenshot_2026-12-07.png`（Edge headless 1280×3200 全页目检通过）
- **图表资源**: 价格路径为页面内联 SVG（基线虚线 + 价格折线），无外部本地图表文件——"所需本地图表资源"为零外部依赖
- **原始证据**: 同一 run 的 evidence.jsonl（DevStateRoot `artifacts/r10_state/evidence/evidence.jsonl`，13 条 EV 记录；运行日志见 PR 提交说明与 `regression_closeout_2026-12-07.md`）

## 运行方式（非新增独立演示）

`.venv/Scripts/python.exe scripts/run_r10_vertical_slice.py --scenario full-window`（既有入口脚本新增 scenario 参数；fixture 为 `ScriptedEventStream.full_aftermath_window()`，确定性合成数据）。exit 0。

## 裁决 §4 六项证明（逐条对应）

| §4 要求 | 证明 |
|---|---|
| 事件发生前基准价格计算正确 | fed-0001 事前基线 = 最后一根事前分钟收盘：SPY 600.25 / QQQ 520.10（14:31 bar，收盘 14:32 ≤ 可用 14:32:00；14:32 bar 收盘 14:33 > 可用被可用性门控排除）。交叉验证 AGREE/CONTRADICT 与工程设定数值完全吻合 |
| 逐资产行情交叉验证正确 | fed-0001（BEARISH 预测）：SPY 事下跌 → AGREE；QQQ 事上涨 → CONTRADICT——逐资产分离由构造证明，无跨资产混算 |
| 未完成窗口保持 PENDING | fed-0002（15:05:06 可用，30m 窗至 15:35:06 超出数据）：status=PENDING，final_move_bps=None，仅显示 move-so-far（-59.2/+38.5 bps，明确标注"非最终"） |
| 完整窗口产生最终结果 | fed-0001（14:32:00 可用，窗至 15:02:00）：status=COMPLETE，final −45.8 bps (SPY) / +30.8 bps (QQQ)（基线=首根事后 bar 开盘——aftermath 既定约定；事前收盘基线由交叉验证证明） |
| 研究证据登记使用正确的数据来源及运行模式 | 全部 SIM_ANALYSIS 证据 payload 携带 `dataset_class=SIM_SYNTHETIC`、`run_mode=OFFLINE_SIMULATION`、`evidence_grade=SIM_DOCUMENTED`（P0-2 三分离），页面分析卡 chip 同值 |
| Dashboard 与原始证据完全一致 | `test_dashboard_matches_raw_evidence`：页面逐条 aftermath bps 字符串 == SIM_AFTERMATH 证据 payload；KPI 准入分钟bar（80）== SIM_INGEST 证据 `bars_admitted`；传输拒绝块 == SIM_REFUSAL 完整理由 |

## 模拟声明

OFFLINE_SIMULATION 全链路：合成 SPY/QQQ 分钟行情、模拟事件、确定性 sim-LLM、隔离模拟预算（$0.0016）。非真实行情、非真实 LLM 调用、不构成任何前向有效性声明。

## 运行期说明（诚实记录）

首次实跑失败：入口复用持久化 dev 状态 `artifacts/r10_state/state/events.jsonl`，其中存在 Task 3 修复前的旧代际事件（LIVE_FORWARD 标签），分析验证器按 SIM_RECORD_DISCIPLINE **fail-closed 拒绝**——行为正确。处置：清空 gitignored 的 dev 状态目录后干净重跑（exit 0）。该现象即 P0-2 防线的实弹验证：混合代际状态无法静默混入分析。
