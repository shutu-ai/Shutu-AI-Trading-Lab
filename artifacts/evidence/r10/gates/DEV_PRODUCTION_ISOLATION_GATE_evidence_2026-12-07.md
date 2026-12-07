# DEV_PRODUCTION_ISOLATION_GATE — evidence record (2026-12-07)

**Status: PASS_WITH_SCOPE — 隔离实测全绿、无第二真实账本、传输权限运行时校验在环;最终签批 USER_PENDING。**

## 判据(master plan §9)

状态/数据/输出/缓存/测试/临时目录隔离实测;无第二真实账本;传输权限运行时校验在环。

## 入口级门(P0-C,本轮新增)

`src/trading_lab/data/dev_root.py` — `DevStateRoot`:

- 绑定:显式参数 → `SHUTU_R10_STATE_ROOT` 环境变量 → 默认 `<repo>/artifacts/r10_state`(repo 由 pyproject.toml 标记发现,找不到即拒绝 REPO_ROOT_NOT_FOUND,绝不按 cwd 猜测)。
- 拒绝(fail-closed,全部审计性报错):`PRODUCTION_ROOT_FORBIDDEN`(复用 `PRODUCTION_STATE_ROOTS`,即 `C:\shutu`)、`OUTSIDE_DEV_TREE`(含 `..` 穿越)、junction/symlink 重定向(在完全 resolve 后的路径上做包含校验,Windows junction 与 POSIX symlink 均实测)、`ROOT_IS_REDIRECTED`(根本身为重解析点)、`RESOLUTION_FAILED`。
- sink 级既有防线 `refuse_production_write_under_pytest` 未改动,继续兜底。

## 实测(tests/r10_events/test_dev_root_isolation.py, 9 tests + 切片集成)

| 威胁 | 实测 |
|---|---|
| 误配置(生产根环境变量) | `test_entry_script_rejects_production_root`:真实入口子进程 + `SHUTU_R10_STATE_ROOT=C:\shutu\...` → 任何写之前 exit≠0,PRODUCTION_ROOT_FORBIDDEN |
| 路径穿越 | `test_traversal_escape_refused` |
| Windows 目录重定向 | `test_junction_redirection_outside_tree_refused`(_winapi.CreateJunction 实建 junction) |
| 根被重定向 | ROOT_IS_REDIRECTED(重解析点检测) |
| 解析失败 | `test_resolution_failure_fails_closed`(monkeypatch resolve 抛错 → 拒绝) |
| 切片状态 confined | `test_slice_state_confined_to_root`:run 前后 diff,新文件全部在 root 内 |

## 无第二真实账本

- 模拟账本 `intel/sim_budget.py`:JSONL、行级 `OFFLINE_SIMULATION` 标记、无 SQLite、不触全局路径;真实 `BudgetLedger`/`CostLedger` 未被复制或绕过(无真实调用存在)。

## 传输权限运行时校验在环

- verdict 在分析调用路径内执行(先于任何模拟 LLM 调用与预算预留):`test_analysis_pipeline.py::test_unauthorized_event_refused_before_any_llm_or_budget_write`;切片真实运行中 geo-0001 被 TRANSMISSION_REFUSED(理由三项,见 dashboard 截图)。

## 生产轨确认

生产冻结 e3cb183 未触碰;R10 状态全部在 `<worktree>/artifacts/r10_state/`(gitignored);生产 `C:\shutu` 在本轮中只被读取性拒绝判定触及,零写入。
