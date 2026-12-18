# Cash V2 回放产物固化（2026-12-13）

`scripts/replay_research_cash.py` 对 20 条原始 R7 假设的 `research-cash-v2`
全量回放输出。只读：不改登记簿、不触 HOLDOUT、不启动前向任务。

## 运行命令

```
.venv/Scripts/python.exe scripts/replay_research_cash.py \
  --evidence artifacts/evidence/r7/cycle_20261201/evidence \
  --evidence artifacts/evidence/r7/ai_cycle_20261202_round1/evidence \
  --evidence artifacts/evidence/r7/ai_cycle_20261202_round2/evidence \
  --evidence C:/shutu/runs/r7/ai_cycle_20261210_120408/evidence \
  --snapshot C:/shutu/data/merged/research_window_2020-07-27_2026-11-27 \
  --snapshot C:/shutu/data/merged/production_20261210_043002 \
  > replay_20rows_20261213.json
```

## 与 PR40 记录运行的关系

- 本产物 `source_sha256 = ab54453c23831cd7…`（完整值在 JSON 内）。
- `docs/research/strategy_cash_repair_v2.md` 记录的原始复核运行代码摘要为
  `ca599793527599ce…`。两次摘要不同：本运行包含 2026-12-13 正式链资金闸门
  提交（business/continuous.py、mockexec.py，见本分支 A2/A3），它们进入
  src 摘要但不进入回测引擎路径。
- 数值一致性核对（本产物 vs 上述文档）：20 行判定 18 PASS / 2 FAIL；
  `qqq_vol25_lowvol_gate_026` 109.74% / 最大回撤 15.64%；各半 50/50 基准
  +131.58%；QQQ 同标的买入持有 +142.94%——与文档第 29-39 行一致。

## 内容与边界

- `replay_20rows_20261213.json`：每行 = 一条假设（id/symbol/name/original
  判定）× 三档成本（`costs["1"|"2"|"3"]`：`full`/`execution`/`pooled` 指标
  + `same_symbol` 与 `B1` 公平基准）+ `paired_months` 探索性符号检验
  （Bonferroni ×20）+ `verdict`/`reasons`（Cash V2 判定）。
- 证据范围：`HIST-EXP-UNVERIFIED`（历史实验 ≠ 策略有效性；PASS 不构成盈利
  证据）。真实前向仍为 `PENDING_FORWARD_WINDOW`。
- 未读取封存留出集；未修改授权、上线或晋升；登记簿只追加（见
  supersession_cash_v2.jsonl，B2 任务产物）。
- 逐笔证据：原始 20 条假设的逐笔 JSON 在四个 `--evidence` 输入目录内
  （三个在本仓库 r7 证据目录、一个在 2026-12-10 离线运行目录），本文件是
  其 Cash V2 重放，不是替代。
