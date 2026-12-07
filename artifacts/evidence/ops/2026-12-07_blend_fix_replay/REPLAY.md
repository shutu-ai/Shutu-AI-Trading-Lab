# learning_blend 修复沙箱重放证据 — 2026-12-07（工作单 §3）

- 被测代码：本仓库工作树 @ `cccc7ff`（含 Task 2 量化修复 + Task 3 challenger repo_root 修复）
- 输入（全部生产真实数据，只读）：merged 快照 `C:\shutu\data\merged\production_20261207_043002`
  （12-07 运行产物）；V75 学习注册表 `versions.json`（75 版本，最新 `496489236af3a3eb`）
- 沙箱隔离：`learning_blend` 账本、challenger/degradation/versions 状态全部复制到
  git-ignored 工作区沙箱后重定向（`--state-root/--challenger-state/--degradation-state/
  --versions-file`）；**生产 state 零写入**（重放后生产文件 mtime 未变）
- 命令：`run_learning_shadow.py --asof 2026-12-02T14:30:00+00:00` 与
  `--asof 2026-12-03T14:30:00+00:00`（即 12-07 运行中失败的同一有界 asof），`--today 2026-12-03`；
  实际执行（含重定向，复现时必须逐字带上，否则默认输出会写入 `C:\shutu\runs\shadow` 生产树）：
  `--versions-file <沙箱>/learning/versions.json --state-root <沙箱>/state/shadow
  --output-root <沙箱>/runs --challenger-state <沙箱>/learning/challenger.json
  --degradation-state <沙箱>/learning/degradation_daily.json`（本会话沙箱位于
  git-ignored 的 `.superpowers/sdd/2026-12-07-ops-defect-closure/sandbox/`）

## 结果（生产卡账 [12-01] → 重放后 [12-01,12-02,12-03]）

| 会话 | exit | status | wrote | ledger_ok | action | target 权重和 | challenger |
|---|---|---|---|---|---|---|---|
| 12-02 | 0 | APPLIED | true | true | **EXECUTED**（12-01 pending 在 12-02 开盘恰好执行一次，2 fills，现金 40000→11203.70） | **1.00000000 精确** | 无错误（真实评估：INCUMBENT_LEADING） |
| 12-03 | 0 | APPLIED | true | true | PENDING（次开执行，常规语义） | **1.00000000 精确** | 无错误 |

- 两会话 stderr 均为空（修复前：`challenger update FAILED … fspath(NoneType)` 每会话必现）。
- 无 HALT；账本守恒（ledger_ok=true）；12-03 留 1 条 pending（正常）。
- 对比 12-07 生产日志：同输入、同 asof 下两会话曾全部
  `INFRA_FAILURE (exit 5, wrote=false)`（`TargetPortfolio … got 1.000000004`）。

## 诚实边界

- 本重放证明**修复在真实生产输入上有效**；生产账本本身的补齐发生在下一次
  真实调度运行（PENDING_FORWARD）——按契约由 12-08 运行闭合，本会话未手工触发。
- 重放为 MOCK/FAKE_BROKER 口径（`MOCK_ONLY` 标签全程），不构成前向有效性证据。
