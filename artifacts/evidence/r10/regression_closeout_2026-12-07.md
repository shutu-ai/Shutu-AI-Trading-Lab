# R10 收口轮全量回归证据 — 2026-12-07 (round-3)

## 环境

- worktree 独立 venv: `.venv` (Python 3.13.15, 与 CI python-version 3.13 同 minor);未修改系统全局 Python。
- 命令: `.venv/Scripts/python.exe -m pytest -q`(仓库根);以退出码为准(Windows 重定向丢统计行,本机已知)。
- 最终绑定: HEAD `e59eb95`(全量回归与 CI 同一树)。

## 结果

| 轮 | 树 | 结果 | 说明 |
|---|---|---|---|
| 1 | 006de71(修复轮工作树) | **exit 0** | 七项反例测试全部在套件内;期间工作树仅改测试断言(平台项),故在最终树复跑 |
| 2 | e59eb95 | **exit 0** | 七项收口修复后的绑定回归 |
| 3(终审修复轮) | c5edef3 树 | **exit 0** | 独立终审报告收到后、修复轮开始前的基线复核 |
| 4 | b01bfac 前一工作树 | **exit 0** | 终审修复(A/B/C/D/F5)完成后复核 |
| **5(最终)** | **`b01bfac`** | **exit 0** | 全部修复(含 F13 升级修复)后的最终树绑定回归;原始日志 `regression_closeout_final_run.log`(重定向输出) |

## 终审修复轮反例测试(全部 RED→GREEN, 2026-12-07 独立终审)

- F1+F2 `TestAftermath::test_second_precision_availability_still_completes` / `test_leading_gap_stays_pending` + 槽位级覆盖规则(`_slot_coverage`)
- F5 `TestCrossValidation::test_window_minutes_reports_covered_data_not_horizon`(实测覆盖分钟)
- F3 `TestSliceEndToEnd::test_full_window_scenario_isolated_from_default_state`(场景状态隔离,区分性断言=完整入库 3 事件)
- F4 `TestLoadTimeRevisionValidation::test_store_with_revision_before_target_refuses_to_load`(存储打开时重验修订可用性次序)
- F13(按效果升级) `TestAggregation::test_duplicate_slot_bucket_not_fabricated`(重复槽位不伪造完整桶)

## 裁决 §3 反例测试清单(全部在套件内 RED→GREEN)

- P0-1 `TestProductionRootResolution`(PRODUCTION_ROOT_RESOLUTION_FAILED)
- P0-2 `TestSimulationRecordDiscipline`(SIM_RECORD_DISCIPLINE)+ `test_fixture_events_are_sim_synthetic` + dashboard 无 LIVE_FORWARD 断言
- P0-3 `TestRevisionAvailabilityOrder`(REVISION_BEFORE_TARGET_AVAILABILITY)
- P0-4 `TestOfficialEntryBypass`(签名无 dev_tree / 官方路径环境变量拒绝 / override 保持生产拒绝)
- P1-1 `TestBarIngestTally`(五键分离计数)
- P1-2 `TestCompletenessInputRejection`(七例)
- P1-3 `TestAftermath`(三态)+ §4 `TestFullWindowFixture`(含 dashboard==原始证据一致性)

## 冻结与身份核对(裁决 §3)

- `git diff 0847761 -- src/trading_lab/contracts/` → **空**(contracts 字节级不变;未改旧证据哈希)。
- M3-R2 身份测试(`test_m3_r2_identity_*`)在套件内通过 → backtest/contracts/security/validation 身份范围精确重算,历史证据未变。
- `scripts/check_architecture.py` → 6 packages (89 files), **0 violations**, exit 0。

## M2 证据日志完整性

两轮全量运行后 3 个 M2 证据文件均被 pid 抖动改写(`a5-true-process-race` / `a6-strict-process-proof` / `final-send-claim`),均已 `git checkout --` 恢复;提交时 git status 干净(仅本目录新证据与未跟踪 ops 收据)。

## CI 绑定(裁决 §3)

- **代码树 `b01bfac`(终审修复轮最终) → run 47885338617: success(ubuntu-latest + windows-latest)**;其前 `e59eb95`(收口修复最终) → run 47871089762 success、`c5edef3`(docs) → run 47874833566 success。
- docs 提交(本文件所在 commit)之后若再触发 CI,结论见 PR 正文绑定行(PR body edits 不产生 commit,以 body 记载的最终 run 为准)。
- 中间 SHA 的失败史(如实记录): `006de71`/`8cce697`/`e70eeb4`/`690e40a` 均仅因同一既有测试 `test_entry_script_rejects_production_root` 在 ubuntu 的平台化断言失败(入口行为 fail-closed 正确,断言写死 Windows 专属错误码;POSIX 上以 OUTSIDE_DEV_TREE 拒绝)。修复 commit `e59eb95`(CI 日志为该分支的 RED 证据);windows job 全程绿。
- 已知 ubuntu 子进程 readiness flake(A6 claim-race)未出现;如复现按惯例 rerun --failed 并如实记录。

## 提交前扫描(裁决 §7)

本轮 29 个变更文件扫描: 密钥模式 0;受限原始行情/第三方新闻正文 0(全部为 sim fixture 合成内容);生产账本/真实预算账本引用 0(dashboard"非真实账本"声明文本除外);机器专属绝对路径 0(计划文档中作为扫描规则文本的两处已通用化)。历史已提交文件(旧 plans/cockpit/realops 测试)中存在机器路径命中——属此前轮次范围,如实披露,不在本轮整改(裁决 §2"不再扩大整改范围")。

## 生产状态零污染

- R10 状态写入全部限定 `<worktree>/artifacts/r10_state/`(gitignored,DevStateRoot 强制);生产 `C:\shutu` 零写入。
- 五个 12-05/12-06 ops 生产收据保持未跟踪,不进本 PR(生产轨独立,裁决 §8)。

## 门状态

收口轮回归 **PASS_WITH_SCOPE(本机 venv 3.13 全绿 + CI e59eb95 success)**;合并签批 USER_PENDING(裁决 §1)。
