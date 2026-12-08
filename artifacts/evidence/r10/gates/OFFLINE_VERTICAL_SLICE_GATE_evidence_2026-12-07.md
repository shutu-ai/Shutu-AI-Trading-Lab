# OFFLINE_VERTICAL_SLICE_GATE — evidence record (2026-12-07)

**Status: PASS_WITH_SCOPE — 端到端真实贯通(非独立测试报告);全链 OFFLINE_SIMULATION 标注;最终签批 USER_PENDING。**

## 判据(master plan §9 / 任务书 §5)

SPY/QQQ 分钟(合成 Fixture)→ Fed 事件 → AI 结构化分析 → 行情交叉验证 → 后效跟踪 → 研究登记 → Dashboard 端到端;全链显式标注"离线模拟",不冒充实时。

## 端到端链路(真实运行,scripts/run_r10_vertical_slice.py,exit 0)

一次 `run_vertical_slice` 行走全部模块(非模块间互不知晓的报告堆):

1. **SPY/QQQ 模拟 1m 行情**: `ScriptedEventStream.default_spy_qqq()` → `MinuteBarStore` 准入(收盘可用语义)。
2. **Fed 模拟事件**(合法冻结 fixture)+ GDELT-sim 事件 → `EventStore`(逐类别授权摄取,2 ingested)。
3. **结构化 AI 模拟分析**: `run_event_analysis` — verdict 在调用路径内 → SimLLM(deterministic)→ `AnalysisOutcome`(事实现/推断/依据/方向/置信度/矛盾证据/未知项强制分离,OFFLINE_SIMULATION 标签校验强制)→ 隔离模拟预算 reserve/commit。
4. **行情交叉验证**: 逐资产(修复过跨资产污染缺陷)、相关性语言、零分母 INCONCLUSIVE。真实运行结果:SPY/QQQ 均 CONTRADICT(sim 假设方向 vs 合成价格,如实呈现)。
5. **事件后效跟踪**: 窗口未覆盖 → `window_complete=False`(PENDING,不外推);move_bps 逐资产真实计算。
6. **研究证据登记**: 8 条 JSONL 证据(EV-<digest12>),SIM_* 类强制携带 OFFLINE_SIMULATION 标记,digest 可复核。
7. **Dashboard**: `cockpit/blocks_market_intel.py` 独立页面(反伪造测试 6 项:横幅/来源 _sim 标注/拒绝可见/字段分离/空态诚实/无伪造数字)。

## 交付物

- 端到端样板: `src/trading_lab/intel/slice_pipeline.py` + `scripts/run_r10_vertical_slice.py`
- Dashboard HTML: `artifacts/evidence/r10/dashboard_snapshot_2026-12-07.html`(真实运行产物副本)
- 截图: `artifacts/evidence/r10/dashboard_screenshot_2026-12-07.png`(headless Edge,1280×1400,目检核对)
- 证据 JSONL(运行产物,gitignored): `<worktree>/artifacts/r10_state/evidence/evidence.jsonl`

## 模拟与诚实性声明

- 全链 OFFLINE_SIMULATION:合成 bar、模拟事件、确定性 sim-LLM、隔离模拟预算($0.0008 占用,与 dashboard 快照一致)。
- 不冒充真实行情/真实 LLM/前向策略有效性;sim-LLM 方向为文档化 fixture 假设(BEARISH@0.4),其 CONTRADICT 结果如实展示。
- 传输拒绝真实呈现:geo-0001 三理由(SOURCE_LLM_NOT_ALLOWED / EVENT_DECLARATION_FALSE / PAIR_OUTSIDE_ATTESTED_SCOPE)。

## 证据命令

```
.venv/Scripts/python.exe -m pytest tests/r10_intel -q      # exit 0 (40 tests)
.venv/Scripts/python.exe scripts/run_r10_vertical_slice.py # exit 0, fresh state
```
