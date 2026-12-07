# 首次真实自动运行验收 — 2026-12-07（§3 十三项核验）

- 触发：2026-12-07 06:30:01 +02:00，Windows Task Scheduler 真实自动触发（未手动触发）
- 运行目录：`C:\shutu\runs\production\daily_cycle_20261207_043002\`
- 总结果：**PARTIAL（exit 7）**——主决策链全部成功；可选阶段 `learning_blend_shadow` 失败
  （exit 5，INFRA_FAILURE），按契约如实降级，不冒充完成。

## 十三项核验

| # | 项 | 结果 | 证据 |
|---|---|---|---|
| 1 | 调度触发证据 | PASS | LastRunTime 06:30:01；运行目录 04:30:02Z 时间戳吻合；Operational 日志仍禁用（既往已披露），以 Task Info + 运行证据为准 |
| 2 | 冻结版本检查 | PASS | `freeze_check` exit 0；evidence `production_git_sha=e7e8171`（批准门令牌）；worktree clean |
| 3 | CATCHUP 模式 | PASS | `run_mode=CATCHUP`；有界 asof `2026-12-03T14:30Z`（basis=`prev_bar_available_at`）——回补决策使用目标会话信息框架 |
| 4 | 2026-12-03 补采及完整性 | PASS | update exit 0（真实网络，窗口 12-03，日历覆盖 2026 供给内）；merged `production_20261207_043002`：SPY/QQQ 各 1598 行（+1），末行 `ts_event=2026-12-03T21:00Z`，IEX 量级连续（829,163 / 403,105） |
| 5 | AUTH-A 实际消耗 | PASS | manifest `authorization.record_ref=AUTH-A-CONTINUOUS-20261130`、`env_signature_present=True`、budget spent=2/6 remaining=4（SPY+QQQ 各一采） |
| 6 | 主账户决策 | PASS(合法 PENDING) | 会话 2026-12-03 决策 `dcy-685ffa1bb60c527a`：action=PENDING，reasons=`PENDING_NEXT_SESSION_OPEN`，pending_open=1（待 12-04 开盘执行）；选策略 `ma_cross_trend`；record.info_events=[]（有界 asof 下无可用事件，诚实标签 `NO_USABLE_EVENTS_AT_ASOF`） |
| 7 | 固定策略影子账户 | PASS | 3 本全部推进至 12-03：B1_buy_hold_50_50 / core_satellite_70_30 / vol_target_10 processed=[12-01,12-02,12-03]；本 run shadow_sessions=[12-03] exit 0 |
| 8 | learning_blend 独立补齐 | **FAIL（PARTIAL 根因）** | blend 需补 [12-01,12-02,12-03] **三会话全部 INFRA_FAILURE (exit 5, wrote=false)**：`TargetPortfolio` 校验 `weights+cash_weight=1.000000004 ≠ 1`（pydantic 严格等值）→ blend 账本卡在 [12-01] |
| 9 | Champion–Challenger | DEGRADED（诚实披露） | blend 路径 challenger 更新失败（`fspath NoneType`，fail-soft 已披露）；主链 learning_trigger verdict=NOT_DUE（合法无操作），竞争权重无变化 |
| 10 | 账户/现金/持仓/账本守恒 | PASS（MOCK 口径） | MOCK-ACCT-001 equity=cash=40000.00；账本链完整无 HALT；`MOCK_ONLY`/`FAKE_BROKER` 诚实标签全程；12-02 pending 在 12-03 执行记录 fills=0 refusals=0（如实记录，未虚报成交） |
| 11 | 历史补算与前向隔离 | PASS | 生产证据独立树 `C:\shutu\runs\production\`；merged `production_*` 与 `research_window_*` 分离；`research_admitted=false` + 准入阻断列表（ADMISSION_NOT_RELEASED / LICENSE_NOT_VERIFIED / PIT_ASSUMED_NOT_VERIFIED）如实携带 |
| 12 | DeepSeek 实际调用与费用 | PASS（零新增，如实） | `llm_calls.jsonl` 总数仍 2（12-01/12-02），本运行 **0 新调用 / $0 新支出**；`ai_provider=REAL:DEEPSEEK` 仅为激活附签（wrapper 契约），实际推理未发生（有界 asof 下无可事件可评估）；缓存 1 条未变 |
| 13 | Cockpit | PASS | `C:\shutu\state\cockpit\index.html` 06:30 本日生成（131,920 B），cockpit_refresh exit 0 |

## PARTIAL 根因（冻结代码内缺陷，首触发暴露）

- `learning_blend_shadow`（`run_learning_shadow.py` 路径）：目标组合权重和
  `1.000000004`（4e-9 超 1）被 `TargetPortfolio` 精确等值校验拒绝——浮点/十进制
  舍入产生，三会话同因复现（12-01 重放亦写失败）。
- 次因：challenger 更新路径 `os.fspath(NoneType)`——某路径参数为 None（fail-soft）。
- **前瞻影响**：blend 账本停在 [12-01]，后续每晚会重复补齐尝试并复现失败 →
  若不修复，PARTIAL 将连晚出现，**12-09 触发 AUTH-C 停止条件（连续 3 个交易日
  PARTIAL）**。主链不受影响（决策/补采照常，但总状态恒为 PARTIAL）。

## 修复申请（按 §4 纪律提交，待操作者批准，本会话未改任何代码）

针对 `learning_blend` 路径的最小化修复（改冻结代码 → 属新运营版本 → 需重新走
冻结部署/验收门）：
1. 权重和的十进制余数归一（权重构造处以现金权重吸收舍入残差，保证 sum==1 精确）；
2. challenger 更新的 None 路径参数补省缺（或显式拒绝并披露）。
两者均可由单元级证据先行验证（重放 12-02/12-03 的 blend 会话）。

## 边界

HOLDOUT=SEALED / PAPER_WRITE=NOT_AUTHORIZED / LIVE=PROHIBITED 不变；DeepSeek 0 新调用；
冻结树干净；未手动触发任何任务；本报告为本地证据（未提交/未推送，待授权）。

---

> **更正注记（2026-12-07 收口轮，最终评审 M-6 发现）**：上文第 8 项"三会话全部
> INFRA_FAILURE (exit 5, wrote=false)：…（12-01 重放亦写失败）"与生产日志不符——
> `learning_blend_shadow.log` 显示 12-01 会话 APPLIED、wrote=true（现金权重精确等值
> 恰好成立），实际写失败的是 12-02/12-03 **两个**会话；blend 账本停在 [12-01] 的
> 结论不变。原文保留不改写，以此注记为准。更正依据：
> `C:\shutu\runs\production\daily_cycle_20261207_043002\logs\learning_blend_shadow.log`。
