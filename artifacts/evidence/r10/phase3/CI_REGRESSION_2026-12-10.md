# REGRESSION_GATE / CI_GATE / PRODUCTION_STATE_INTEGRITY — 批次收口记录

- 日期：2026-12-10
- 代码：r10/phase3-real-runtime @ 3361360（PR #24）

## REGRESSION_GATE: PASS

- 全量套件（本地，最终行为树 7cc602f）exit 0（2026-12-09 16:37Z 起跑）；
  此后提交（682e004 死代码删除、7ca33ac/2f58af7/3361360 脚本与修复、
  a7e2cdf/后续证据文档）各自伴随目标套件回归绿 + 架构检查
  `check_architecture: 0 violations`。
- M2 证据日志的 pid 重写已知现象：每次全量跑后恢复（本次亦然，
  提交前树始终干净）。

## CI_GATE: PASS（含一次已知 flake 的诚实处置）

- 首次推送（a7e2cdf）：ubuntu 1m44s + windows 8m50s 双绿。
- 末次推送（3361360）首跑：双 fail —— 失败点为
  `tests/fault_injection/test_a6_strict_process_proof.py::
  test_50_rounds_concurrent_claim_race`（**已知 A6 子进程就绪 flake**，
  与本批次改动零交集 —— fault_injection 区域本批次未触碰）。
  本地复跑该文件 exit 0。
- 处置：`gh run rerun --failed` → 复跑 ubuntu 1m27s + windows 12m39s
  **双绿**（run 48494553677）。flake 如实记录，未掩盖、未降阈值。

## PRODUCTION_STATE_INTEGRITY_GATE: PASS

真实状态根（worktree artifacts/r10_state）在批次内的全部变更来源
（逐项可追溯）：
1. **常驻运行时自身写入**：heartbeat/view/poll_state/macro_latest/
   bars/*.jsonl/four29/backfill 账本 —— 全部为活进程的真实业务产物；
2. **文档化操作**（证据文档逐项记录）：伪造 coverage×3 + 污染
   checkpoint 的隔离（D1_D3 文档）、宏观 cadence 三次重置（P1_GATES
   文档，均有缺陷-修复因果）；
3. **授权补采**：D4 窗口 197 行（BACKFILLED_REST 逐行标签）。
无任何测试/模拟会话写入真实根（D1 沙箱纪律 + 新 require_sandbox_root
门双保险；test_state_isolation 6 项钉住）。

## 移交事项（不擅自执行）

- 18-ETF 激活前窗口（~1,642 分钟 missed）如需补齐：REST 读取在
  Batch-2 签批 scope 内，可走 D4 同款流程 —— 待操作员裁决。
- BLS 出口 403 持续：需出口侧放行 api.bls.gov；代码侧零变更即恢复。
- BEA key 建议轮换：一次 raw 响应 dump 曾短暂回显 UserID 于会话日志。
