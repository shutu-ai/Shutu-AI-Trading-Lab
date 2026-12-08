# R10 裁决 §2 缺陷处置映射 — round-3 (2026-12-07)

裁决文档: `docs/plans/R10_contract_closing_round3_adjudication_2026-12-07.md`。每项缺陷 = RED 反例测试（先观察失败）→ 最小修复 → GREEN → 独立 commit。

## P0

| 项 | 缺陷 | 处置 commit | 反例测试 |
|---|---|---|---|
| P0-1 | DevStateRoot 生产根解析失败 `continue` 后继续写入 | `8ff7804` | `test_dev_root_isolation.py::TestProductionRootResolution::test_production_root_resolution_failure_refused`（RED: DID NOT RAISE → GREEN: `PRODUCTION_ROOT_RESOLUTION_FAILED` fail-closed，无状态残留） |
| P0-2 | AnalysisOutcome 离线模拟恒标 LIVE_FORWARD | `59329b5` | `test_analysis_schema.py::TestSimulationRecordDiscipline`（schema 三字段 + `SIM_RECORD_DISCIPLINE` 拒绝 LIVE_FORWARD）+ `test_sim_stream_fixture.py::test_fixture_events_are_sim_synthetic` + dashboard chip 断言（页面永无 LIVE_FORWARD）。三分离：`dataset_class=SIM_SYNTHETIC`（数据来源）/ `run_mode=OFFLINE_SIMULATION`（运行模式）/ `evidence_grade=SIM_DOCUMENTED`（有效性证据等级） |
| P0-3 | 修订事件早于被修订目标的合法可用时间 | `27461d3` | `test_revision_relations.py::TestRevisionAvailabilityOrder`（早于 → `REFUSED_INVALID_REVISION_RELATION` + 审计理由 `REVISION_BEFORE_TARGET_AVAILABILITY`；恰等 → INGESTED） |
| P0-4 | dev_tree 测试参数可经正式入口绕过生产隔离 | `cddcca8` | `TestOfficialEntryBypass`（`bind` 签名无 `dev_tree`——inspect 钉死；真实仓库 bind() + 环境变量指向生产根 → `PRODUCTION_ROOT_FORBIDDEN`；override 构造器同样拒绝生产根）。override 移入 `_bind_isolation_fixture`（私有、仅测试），正式入口/配置/环境变量无通路 |

## P1

| 项 | 缺陷 | 处置 commit | 反例测试 |
|---|---|---|---|
| P1-1 | bars_admitted 混计一切追加 | `cdcbd4f` | `test_slice_pipeline.py::TestBarIngestTally`（2 准入 + 1 重复 + 1 premature 仅审计 + 1 拒绝 → 五键分离计数；拒绝 bar 不入审计）+ SIM_INGEST 证据五键断言 |
| P1-2 | completeness 不拒绝非法输入 | `bdb2288` | `test_aggregation.py::TestCompletenessInputRejection`（MIXED_ASSETS / NAIVE_DATETIME×2 / INVALID_WINDOW×2 / WINDOW_NOT_MINUTE_ALIGNED；合法输入行为不变） |
| P1-3 | 后效 PENDING 与完整窗口结果不分离 | `e20c721` | `test_corroboration.py::TestAftermath`（COMPLETE ⇔ final_move_bps 非None；PENDING 时 final 恒 None 而 move_so_far 保留；空窗双 None）。dashboard PENDING 行标注"非最终"，研究评价只允许消费 `final_move_bps` |

## 边界（未扩大整改范围）

- 其余已登记 minor 延期: 见 `deferred_minors_2026-12-07.md`。
- 未重构: 事件契约 (`contracts/**`) 字节未动；`IngestResult` 不携带 reasons 的既有 API 保持（审计文件为理由正本）；`track_aftermath` 基线约定（首根事后 bar 开盘）保持。
- 全量回归 + 身份核对: 见 `regression_closeout_2026-12-07.md`（Task 10）。
