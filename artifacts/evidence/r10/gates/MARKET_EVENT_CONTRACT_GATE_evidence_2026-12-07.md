# MARKET_EVENT_CONTRACT_GATE — evidence record (2026-12-07)

**Status: PASS_WITH_SCOPE — 判据全绿(本机 venv 3.13 + canonical CI 待确认);最终签批 USER_PENDING。**

## 判据(master plan §9)

MarketEvent/MarketBar 契约 + 事件存储骨架 + 模拟流 Fixture 冻结;去重/乱序/修订/时间边界/冲突证据/来源许可/**授权拒绝**/状态隔离测试全绿。

## 本轮 P0 修复(任务书 §2)

| 项 | 修复 | 反例测试 |
|---|---|---|
| P0-A PIT修订 | `effective_view` 可见性优先:先筛 asof 可见集,再在可见集内解析修订;修订未生效不隐藏原事件 | `tests/r10_events/test_effective_view_pit.py` (5 tests: 修订前原版本/修订生效/多级链/重开一致/无关事件不受影响) |
| P0-A 非法修订 | 跨来源/跨事件组/分支修订一律 REFUSED_INVALID_REVISION_RELATION + 审计,不静默覆盖 | `tests/r10_events/test_revision_relations.py` (5 tests) |
| P0-B 授权绑定 | verdict 校验 activation.source_id==event.source_id、category∈activation.data_categories、(source,category) 对 ∈ 运行时 scope;event 布尔仅为必要条件 | `tests/r10_events/test_llm_transmission_gate.py` (11 tests, 含 4 反例) |
| P0-B 存储类别 | EventStore 摄取校验 category∈activation.data_categories → REFUSED_CATEGORY_NOT_AUTHORIZED + 审计 | `tests/r10_events/test_storage_category_authorization.py` (4 tests) |
| P1-D 分钟Bar | `data/bars_r10.py`:完整Bar=分钟收盘后可用;premature 永不入历史视图;迟到修订=同槽位新指纹,修订者可用后才取代 | `tests/r10_bars/test_bar_admission.py` + `test_minute_bar_store.py` (14 tests);fixture 改为收盘可用 |

## 契约冻结核查

- `git diff 0847761 -- src/trading_lab/contracts/` → 空(字节级不变,M3 身份范围未动)。
- `apps/market_gateway/sim_stream.py` 仅 avail时间诚实性修正(+1m 收盘可用)。
- `scripts/check_architecture.py` → 0 violations(exit 0)。

## 覆盖面(与判据逐项对应)

- 去重: `test_event_store.py::test_duplicate_*`
- 乱序: `test_out_of_order_ingestion_preserved` / `test_out_of_order_ingest_sorted_by_close`
- 修订: P0-A 两组测试 + fixture revision knob
- 时间边界: `test_asof_query_respects_actual_available_boundary` + bar admission 全组
- 冲突证据: `test_conflicts_queryable_by_dedup_group`
- 来源许可: fixture(geo llm_allowed=False)+ `test_fixture_is_pure_in_memory`
- 授权拒绝: `test_unactivated_source_refused_and_audited` + storage/category 组
- 状态隔离: `test_state_isolation.py` + `test_dev_root_isolation.py`(入口级,P0-C)

## 证据命令

```
.venv/Scripts/python.exe -m pytest tests/r10_events tests/r10_bars -q   # exit 0 (94 tests)
```

范围说明:本机 worktree venv(Python 3.13.15,与 CI 同 minor);canonical CI 结论以 CI 运行为准。
