# R10 全量回归证据 — 2026-12-07

## 环境

- worktree 独立 venv: `.venv` (Python 3.13.15,与 CI python-version 3.13 同 minor);未修改系统全局 Python。
- 命令: `.venv/Scripts/python.exe -m pytest -q`(仓库根)。
- 本机已知说明(0847761 提交信息)所称 3 个隔离子进程测试 BLOCKED_ENV,系全局 Python 3.14 缺 editable install 所致;**在本 venv 中全部通过**(见下),不再适用。

## 三轮全量回归(问题逐轮暴露、逐轮修复,最终全绿)

| 轮 | 结果 | 发现 | 处置 |
|---|---|---|---|
| 1 | exit 1,1 失败 | `tests/realops/test_cockpit.py::test_readonly_and_independence_guarantees`:新 blocks 模块用 `from cockpit.page import` 违反 cockpit 扁平导入纪律(allowlist 禁 self-package import) | 改为兄弟模块导入 `from page import ...`;测试与入口脚本经 sys.path 注入 cockpit 目录;commit `fix(r10): cockpit flat-import convention` |
| 2 | exit 1,2 失败 | `test_m3_r2_identity_*` ×2:M3-R2 code_hash 不再重算匹配——Task 17 的 `protocol_r10.py` 落在 `validation/**`(IDENTITY_PACKAGES 成员),污染身份范围 | **裁决**:迁至 `intel/protocol_r10.py`(0847761 先例:events_r10 置 data/ 而非 contracts/);身份测试恢复绿;commit `fix(r10): relocate protocol_r10 to intel plane` |
| 3(最终) | **exit 0,0 失败** | — | — |

最终运行日志: `.superpowers/sdd/2026-12-07-r10-contract-closing/full_regression3.txt`(工作区暂存,评审后随工作区清理;结论已转录于此)。

## 冻结与历史证据核对(任务书 §3)

- `git diff 0847761 -- src/trading_lab/contracts/` → **空**(contracts 字节级不变)。
- `src/trading_lab/validation/**`、`backtest/**`、`security/**` 与 M3-R2 runner:身份测试 `test_m3_r2_identity_recomputes_unchanged_at_current_head` + `test_m3_r2_identity_still_recomputes_unchanged` **通过** → 记录的 code_hash 精确重算,M3 历史证据未变。
- `scripts/check_architecture.py` → 0 violations(exit 0)。
- M2 证据日志:两轮全量后被 pid 抖动改写,均已 `git checkout --` 恢复(提交前核对 git status 干净)。

## 生产状态零污染

- 全部 R10 状态写入限定于 `<worktree>/artifacts/r10_state/`(gitignored,DevStateRoot 强制);生产 `C:\shutu` 零写入(入口子进程测试实测 PRODUCTION_ROOT_FORBIDDEN 拒绝)。
- 新增测试证据全部位于 `artifacts/evidence/r10/` 与测试目录,不触碰生产调度/账本/授权正本。

## 门状态

四个门证据见 `gates/*.md`:均 **PASS_WITH_SCOPE(本机 venv 3.13 全绿;canonical CI 结论以 CI 为准),最终签批 USER_PENDING**。
