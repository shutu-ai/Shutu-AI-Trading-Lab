# PIT_CONTRACT_GATE — evidence record (2026-12-07)

**Status: PASS_WITH_SCOPE — 七类时间 + 精度 + 证据等级 + 修订/重放/前向区分契约与 no-lookahead 测试全绿;最终签批 USER_PENDING。**

## 判据(master plan §9)

七类时间 + 精度 + 证据等级 + 修订/快照 + 重放/前向区分的契约与 no_lookahead 测试全绿。

## 契约面(src/trading_lab/data/events_r10.py,数据面)

- 七类时间: occurred/published/first_observed/ingested/actual_available(事件侧)+ analysis_generated_at/decision_time(分析与决策记录侧,schema.py / 决策层)。
- 精度: SECOND/MINUTE/DAY/UNKNOWN;证据等级: VENDOR_FACT(强制 evidence_detail)/DERIVED/ASSUMED(禁止 detail)/UNKNOWN(value 必须 None)。
- fail-closed 时间序: INGESTED_BEFORE_OBSERVED / ACTUAL_AVAILABLE_BEFORE_OBSERVED / ACTUAL_AVAILABLE_BEFORE_PUBLISHED / OCCURRED_AFTER_PUBLISHED(contract 层校验,本轮未改动)。
- 修订: revision_of + 可见性优先解析(P0-A)+ 非法修订拒绝。
- 重放/前向: dataset_class HISTORICAL_REPLAY / LIVE_FORWARD 显式区分,B线适配器默认 HISTORICAL_REPLAY(fixture 诚实性)。

## No-lookahead 测试(本轮新增)

| 边界 | 测试 |
|---|---|
| 事件视图:PIT 硬边界 actual_available ≤ asof,strict | `test_asof_query_respects_actual_available_boundary` |
| 事件修订:asof 时刻不可见修订不隐藏原版本 | `test_effective_view_pit.py`(5 tests) |
| 分析无前视:LLM 只见分钟收盘 ≤ 事件 actual_available 的 bar | `test_analysis_pipeline.py::test_pre_context_excludes_post_event_bars` |
| Bar 准入:分钟未结束的完整 Bar 禁入历史(P1-D) | `test_minute_bar_store.py::test_bar_invisible_before_own_minute_closes` 等 |
| Bar 迟到修订:修订者自身可用后才接管视图 | `test_revision_supersedes_only_once_admissible` |
| 既有策略面 no_lookahead 套件未改动、保持全绿(见回归记录) |

## 既有 M3 身份冻结核查

- contracts/** 字节不变;M3 身份测试与历史证据未触碰(回归含 identity 套件,exit 码见回归记录)。
