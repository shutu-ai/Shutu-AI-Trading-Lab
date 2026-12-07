# R10 最小缺陷收口 (Round-3 Adjudication) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复裁决文档 (2026-12-07) 的 4 项 P0 + 3 项 P1 缺陷(各配最小反例测试)，补完整事件后效窗口 E2E 样板(HTML/图表/截图)，定稿三份授权包，推送并组装正式研发 PR。

**Architecture:** 全部修复落在 R10 data/intel/cockpit/apps 平面(`contracts/**` 字节冻结不动)。每个缺陷 = RED 反例测试 → 最小实现 → GREEN → commit。修复后跑全量回归 (worktree `.venv`, Python 3.13.15) + M3 身份核对，最后组装 PR 证据。

**Tech Stack:** Python 3.13 / pydantic v2 / pytest；gh CLI (PR)；Edge headless (截图)。

**Spec:** 用户裁决文档 2026-12-07（转录至 `docs/plans/R10_contract_closing_round3_adjudication_2026-12-07.md`，Task 0）。

## Global Constraints

- HOLDOUT=SEALED；PAPER_WRITE=NOT_AUTHORIZED；LIVE_TRADING=PROHIBITED。真实券商/资金操作禁止。
- 暂不授权：研发代码合并 main、生产部署、新增真实数据访问。生产冻结 `e3cb183` 不动，`C:\shutu` 零写入。
- `src/trading_lab/contracts/**` 字节冻结 (M3-R2)；新代码只进 `data/`、`intel/`、`apps/`、`cockpit/`、`scripts/`；身份测试 (`test_m3_r2_identity_*`) 必须保持绿。
- 旧证据文件 (`artifacts/evidence/**` 已提交文件) 不可改写——本轮证据一律新文件；不得改旧证据哈希规避身份检查。
- 全量回归用 worktree `.venv/Scripts/python.exe -m pytest -q`，以退出码为准（Windows 重定向丢统计行）。全量后若 M2 证据日志被 pid 抖动改写，提交前 `git checkout --` 恢复。
- cockpit 扁平导入纪律：`blocks_market_intel` 用 `from page import ...`，禁止 self-package 导入。
- 提交内容：无密钥、无受限原始行情/第三方新闻正文、无生产账本/真实预算账本、无机器专属路径 (`C:\Users\jabin\...`)。
- 未跟踪的 ops 生产收据 (12-05/12-06 五个文件) 保持未跟踪，不进本 PR（生产轨独立，§8）。
- DeepSeek 正常启用、月帽关闭、总预算与调用上限不变（无代码动作，仅为边界）。
- commit 格式 `<type>(r10): <desc>`，末行 `Co-Authored-By: Claude Code <noreply@anthropic.com>`（沿用仓库既有实践）。
- A/B/C/D 线继续开发 (§5) 不在本计划内——收口优先，随后另立计划/会话推进。

## Review Focus

1. **naive/aware datetime 混入** completeness/聚合边界 → Task 6 拒绝测试钉死。
2. **生产根解析失败被静默跳过** → Task 1 fail-closed 反例。
3. **离线模拟记录标 LIVE_FORWARD 混入研究评价** → Task 3 验证器拒绝。
4. **部分窗口 move-so-far 被当最终后效指标** → Task 7 status/final 分离 + dashboard 标注。
5. **修订事件早于目标合法可用时间回写 PIT 历史** → Task 4 拒绝测试。

---

### Task 0: 推送 24 提交 + 创建正式研发 PR + 裁决转录

**Files:**
- Create: `docs/plans/R10_contract_closing_round3_adjudication_2026-12-07.md`（裁决全文转录，标注"用户裁决 2026-12-07"）

**Interfaces:**
- Produces: 远端 `origin/r10/market-intelligence` = 本地 HEAD；PR 编号供 Task 12 绑定证据。

- [ ] `git push origin r10/market-intelligence`（本地领先 23，普通推送；核对 `git rev-parse HEAD` == 远端 HEAD == `80af10c`）
- [ ] `gh pr create --base main --head r10/market-intelligence`，标题 `R10: market intelligence — contracts, gates, offline vertical slice (dev)`；正文声明：研发 PR、四门 PASS_WITH_SCOPE、**合并 USER_PENDING**（§1 暂不授权合并）、后续提交为本轮缺陷收口
- [ ] 提交裁决转录文件并推送（PR 自动更新）

### Task 1: P0-1 — DevStateRoot 生产根解析失败 fail-closed

**Files:**
- Modify: `src/trading_lab/data/dev_root.py:69-78`（`_validate` 生产根循环）
- Test: `tests/r10_events/test_dev_root_isolation.py`（class `TestProductionRootResolution`）

**Interfaces:**
- Produces: 新错误码 `PRODUCTION_ROOT_RESOLUTION_FAILED`（DevRootError 消息前缀）。

- [ ] **RED 测试**：`test_production_root_resolution_failure_refused` — monkeypatch `trading_lab.data.dev_root.PRODUCTION_STATE_ROOTS` 为含一个 `.resolve()` 抛 OSError 的 Path 子类实例的元组；`DevStateRoot.bind(tree/"state"/"r10", dev_tree=tree)`（当时签名；Task 2 清扫时随全部调用点改 `_bind_isolation_fixture`）必须 raise `DevRootError` 且 match `PRODUCTION_ROOT_RESOLUTION_FAILED`；断言 scaffold 内无状态目录被创建
- [ ] 跑测试确认 FAIL（当前 `continue` 静默放行）
- [ ] **实现**：`except OSError as exc: raise DevRootError(f"PRODUCTION_ROOT_RESOLUTION_FAILED: {prod} 无法解析 — fail-closed 拒绝评估包含关系") from exc`（替换 `continue`）
- [ ] 跑测试 PASS；`pytest tests/r10_events/test_dev_root_isolation.py -q` 全绿
- [ ] Commit `fix(r10): DevStateRoot production-root resolution failure fails closed (P0-1)`

### Task 2: P0-4 — dev_tree 测试覆盖参数与正式入口结构分离

**Files:**
- Modify: `src/trading_lab/data/dev_root.py`（bind 签名 + 私有构造器 + docstring）
- Modify: `tests/r10_events/test_dev_root_isolation.py`、`tests/r10_intel/test_slice_pipeline.py:30,94`、`tests/r10_intel/test_market_intel_dashboard.py:32`（12 处 `dev_tree=` 调用点）
- Test: `tests/r10_events/test_dev_root_isolation.py`（class `TestOfficialEntryBypass`）

**Interfaces:**
- Produces: `DevStateRoot.bind(root=None, *, env_var="SHUTU_R10_STATE_ROOT")` — **公开签名不再有 `dev_tree`**；`DevStateRoot._bind_isolation_fixture(root=None, *, env_var=..., dev_tree)` — 仅测试用的私有构造器，二者共用同一验证（生产根拒绝同样适用于 override）。

- [ ] **实现**：`bind()` 删除 `dev_tree` 参数（repo 发现是唯一树来源）；新增 `_bind_isolation_fixture` 类方法承载原 override 路径；模块 docstring 同步
- [ ] **RED 测试**（写完先跑，确认旧签名下 signature 测试 FAIL）：
  - `test_bind_signature_has_no_dev_tree` — `inspect.signature(DevStateRoot.bind).parameters` 不含 `dev_tree`（正式入口无法从代码传入）
  - `test_bind_reads_dev_tree_from_nowhere` — bind 源码不读任何环境变量作为 tree（以 signature + 现有 env-var 测试组合证明：env var 只影响 candidate root，仍受生产根+树包含双重校验）
  - `test_env_var_production_root_refused_official_path` — 真实仓库内 `bind()`（无 dev_tree）+ `SHUTU_R10_STATE_ROOT=<PRODUCTION_STATE_ROOTS[0]>\state_r10_dev` → `PRODUCTION_ROOT_FORBIDDEN`（bind 只读验证，无写入；参照 `test_slice_pipeline.py::test_entry_script_rejects_production_root` 的路径约定）
  - `test_fixture_constructor_still_refuses_production` — 既有 `test_explicit_production_root_refused` 改用 `_bind_isolation_fixture` 保持绿
- [ ] 12 处测试调用点改 `_bind_isolation_fixture(...)`；全文件 pytest 绿
- [ ] Commit `fix(r10): dev_tree override separated into test-only constructor, official bind cannot carry it (P0-4)`

### Task 3: P0-2 — 数据来源 / 运行模式 / 有效性证据等级 三分离

**Files:**
- Modify: `src/trading_lab/data/events_r10.py:61-64`（DatasetClass 增成员）
- Modify: `src/trading_lab/intel/schema.py`（新枚举 + AnalysisOutcome 字段 + 验证器）
- Modify: `src/trading_lab/intel/sim_llm.py:107`（真实来源派生 + 新字段）
- Modify: `apps/market_gateway/sim_stream.py:149,168`（fixture 事件改 SIM_SYNTHETIC）
- Modify: `cockpit/blocks_market_intel.py`（分析卡加一枚来源/模式/等级 chip）
- Test: `tests/r10_intel/test_analysis_schema.py`、`tests/r10_events/test_sim_stream_fixture.py`、`tests/r10_intel/test_corroboration.py:50`（`_analysis` helper 同步）

**Interfaces:**
- Produces: `DatasetClass.SIM_SYNTHETIC = "SIM_SYNTHETIC"`；`RunMode(StrEnum)` 仅 `OFFLINE_SIMULATION`；`EvidenceGrade(StrEnum)` 仅 `SIM_DOCUMENTED`（docstring：前向等级待真实数据授权后另立）；`AnalysisOutcome` 新字段 `run_mode: RunMode`、`evidence_grade: EvidenceGrade`；验证器 `SIM_RECORD_DISCIPLINE`：run_mode 必须 OFFLINE_SIMULATION、dataset_class 必须 SIM_SYNTHETIC、evidence_grade 必须 SIM_DOCUMENTED，否则 ValueError（本 schema 即离线模拟记录层——真实数据分析层将来另立 schema）。

- [ ] **RED 测试**（test_analysis_schema.py）：`test_live_forward_record_refused`（dataset_class=LIVE_FORWARD → `SIM_RECORD_DISCIPLINE`）、`test_run_mode_forced`（run_mode 传其他值/缺省 → 拒绝）、`test_full_discipline_record_accepted`（三字段齐备 + SIM_SYNTHETIC → 通过）
- [ ] 跑测试 FAIL；**实现** schema 字段与验证器
- [ ] sim_stream 两事件 + 派生修订改 `dataset_class=DatasetClass.SIM_SYNTHETIC`；sim_llm `dataset_class=event.dataset_class, run_mode=RunMode.OFFLINE_SIMULATION, evidence_grade=EvidenceGrade.SIM_DOCUMENTED`
- [ ] test_sim_stream_fixture.py 断言 fixture 事件 dataset_class == SIM_SYNTHETIC（若既有断言 LIVE_FORWARD 则改为新断言——这是缺陷修复，非削弱）
- [ ] test_corroboration.py `_analysis` helper 改 SIM_SYNTHETIC + 新字段；dashboard 分析卡 chip：`SIM_SYNTHETIC · OFFLINE_SIMULATION · SIM_DOCUMENTED`
- [ ] `pytest tests/r10_intel tests/r10_events -q` 全绿；Commit `fix(r10): analysis records separate data source, run mode, evidence grade (P0-2)`

### Task 4: P0-3 — 修订事件不得早于目标合法可用时间

**Files:**
- Modify: `src/trading_lab/data/event_store.py:121-133`（revision relation 检查）
- Test: `tests/r10_events/test_revision_relations.py`

**Interfaces:**
- Produces: 拒绝理由 `REVISION_BEFORE_TARGET_AVAILABILITY`（并入既有 `REFUSED_INVALID_REVISION_RELATION` reasons 集合，沿用收集式不 fail-fast）。

- [ ] **RED 测试**：`test_revision_available_before_target_refused` — 目标 actual_available=T，修订 actual_available=T-1s（其余关系合法、fingerprint 不同）→ `IngestStatus.REFUSED_INVALID_REVISION_RELATION` 且 reasons 含 `REVISION_BEFORE_TARGET_AVAILABILITY`；`test_revision_at_target_availability_allowed`（T 时刻相等 → INGESTED）
- [ ] 跑测试 FAIL；**实现**：`if event.actual_available_at.value < target.actual_available_at.value: reasons.append("REVISION_BEFORE_TARGET_AVAILABILITY")`
- [ ] 既有修订测试（含 sim_stream late revision：+10min > 目标）保持绿；`pytest tests/r10_events -q` 全绿
- [ ] Commit `fix(r10): refuse revisions available before their target's legal availability (P0-3)`

### Task 5: P1-1 — bars_admitted 只计实际准入，拒绝/重复单独计数

**Files:**
- Modify: `src/trading_lab/intel/slice_pipeline.py`（新增 tally 函数 + SIM_INGEST payload）
- Test: `tests/r10_intel/test_slice_pipeline.py`（class `TestBarIngestTally`）

**Interfaces:**
- Produces: `tally_bar_ingest(bar_store: MinuteBarStore, bars) -> dict[str, int]`，键：`bars_admitted`（INGESTED 且非 premature，即实际可准入）、`bars_premature_audited`（INGESTED 但 `admit().complete` 为 False，仅审计永不可见）、`bars_duplicate`、`bars_revised`、`bars_rejected`（BarSemanticsError）。SIM_INGEST evidence payload 由单一 `bars_admitted=len(load_all())` 换为上述五键。

- [ ] **RED 测试**：构造 3 正常 + 1 重复 + 1 premature bar → tally 断言 `{admitted:3, premature_audited:1, duplicate:1, revised:0, rejected:0}`；`test_sim_ingest_evidence_counts_separately` — 跑 slice 读 evidence.jsonl SIM_INGEST 行，断言五键存在且 `bars_admitted == len({admit(b).complete for admitted bars})` 语义
- [ ] 跑测试 FAIL；**实现** tally + pipeline 接线（append 循环改用 tally；`from trading_lab.data.bars_r10 import admit` 判 premature）
- [ ] `pytest tests/r10_intel/test_slice_pipeline.py -q` 全绿；Commit `fix(r10): bars_admitted counts actually-admissible bars only (P1-1)`

### Task 6: P1-2 — completeness 拒绝混合资产 / naive 时间 / 非法时段

**Files:**
- Modify: `apps/market_gateway/aggregate.py:115-127`（`completeness` 入口校验）
- Test: `tests/r10_bars/test_aggregation.py`（class `TestCompletenessInputRejection`）

**Interfaces:**
- Produces: `BarSemanticsError` 新消息码：`MIXED_ASSETS`（复用既有）、`NAIVE_DATETIME`（window_start/window_end 无 tzinfo）、`INVALID_WINDOW`（end <= start）、`WINDOW_NOT_MINUTE_ALIGNED`（秒/微秒非零）。拒绝先于任何槽位计算。

- [ ] **RED 测试**五例：混合资产（SPY+QQQ bars）→ raise；window_start naive → raise；window_end naive → raise；end<=start → raise；非分钟对齐（含秒）→ raise；外加 `test_valid_window_unchanged`（既有合法调用结果不变）
- [ ] 跑测试 FAIL；**实现**入口校验（复用 `_ts_of` 风格，独立函数 `_validate_completeness_window(bars, window_start, window_end)`）
- [ ] `pytest tests/r10_bars -q` 全绿；Commit `fix(r10): completeness rejects mixed assets, naive times, illegal windows (P1-2)`

### Task 7: P1-3 — 后效 PENDING 与完整窗口结果严格分离

**Files:**
- Modify: `src/trading_lab/intel/corroboration.py:106-139`（AftermathRecord 重构 + track_aftermath）
- Modify: `src/trading_lab/intel/slice_pipeline.py`（`_asdict` 不变，字段自然跟随）、`cockpit/blocks_market_intel.py`（`_aftermath_block`）、`scripts/run_r10_vertical_slice.py:73-75`（打印行）
- Test: `tests/r10_intel/test_corroboration.py`（TestAftermath 重写）

**Interfaces:**
- Produces: `AftermathStatus(StrEnum)`: `PENDING` / `COMPLETE`；`AftermathRecord` 新形状：`event_id, horizon_minutes, asset, status: AftermathStatus, move_so_far_bps: Decimal|None, final_move_bps: Decimal|None`。不变式（track_aftermath 保证）：COMPLETE ⇔ final_move_bps 非 None；PENDING 时 final_move_bps 恒 None（move-so-far 保留但永不充当最终指标）；模块 docstring 声明：**研究评价只允许消费 `final_move_bps`**。移除旧字段 `realized_move_bps`、`window_complete`。

- [ ] **RED 测试**（重写 TestAftermath）：`test_complete_window_yields_final`（status==COMPLETE、final==move_so_far、数值钉死 25.0）；`test_pending_window_final_is_none`（有 bars 但未覆盖：status==PENDING、move_so_far 非 None、**final is None**）；`test_empty_window_pending`（无 bars：PENDING、两个 bps 均 None）
- [ ] 跑测试 FAIL（旧字段不存在即 FAIL）；**实现**新形状
- [ ] 同步调用点：dashboard 行 `PENDING` 显示 move-so-far 但列名改 `move so far (非最终)`，COMPLETE 行显示 `final move`；入口打印 `status=... move_so_far=... final=...`；dashboard 测试同步
- [ ] `pytest tests/r10_intel -q` 全绿；Commit `fix(r10): aftermath separates PENDING move-so-far from final window result (P1-3)`

### Task 8: §4 端到端完整后效窗口样板（fixture + HTML + 图表 + 截图 + 一致性测试）

**Files:**
- Modify: `apps/market_gateway/sim_stream.py`（新增 `full_aftermath_window()` 类方法）
- Modify: `src/trading_lab/intel/slice_pipeline.py`（`run_vertical_slice(*, root, stream=None, ...)` 参数化；`SliceResult` 增 `chart_series: tuple[dict, ...]`）
- Modify: `cockpit/blocks_market_intel.py`（inline SVG 价格路径图：pre bars + post bars + baseline 横线，无外部资源）
- Modify: `scripts/run_r10_vertical_slice.py`（`--scenario {default,full-window}`，不新增独立演示脚本）
- Test: `tests/r10_events/test_sim_stream_fixture.py`（fixture 断言）、`tests/r10_intel/test_slice_pipeline.py`（`TestFullWindowFixture` + `test_dashboard_matches_raw_evidence`）
- Artifacts (新文件): `artifacts/evidence/r10/e2e_full_window_dashboard_2026-12-07.html`、`artifacts/evidence/r10/e2e_full_window_screenshot_2026-12-07.png`、`artifacts/evidence/r10/E2E_FULL_WINDOW_ACCEPTANCE_2026-12-07.md`

**Interfaces:**
- Consumes: Task 3/5/7 的全部新形状。
- Produces: `ScriptedEventStream.full_aftermath_window()`；`SliceResult.chart_series`（per event×asset：`{"event_id","asset","baseline_close","points":[[iso,close_str],...]}`）。

- [ ] **fixture 设计（数值钉死）**：BASE=2026-12-04 14:30 UTC；1m bars 14:30–15:09（40 分钟 × SPY/QQQ，`ts_available=ts+1m`）。
  - `fed-0001` MONETARY/OFFICIAL_PRIMARY，actual_available=14:32:02 → 基准=14:31 收盘（SPY 600.25 / QQQ 520.10）；后效 30m 窗至 15:02:02；SPY post close `600.25 - 0.1*(m-31)`（m=分钟偏移，15:01 收 597.25 → final −50.0 bps → BEARISH 预测 **AGREE**）；QQQ post close `520.10 + 0.05*(m-31)`（15:01 收 521.55 → final +27.9 bps → **CONTRADICT**，证明逐资产分离）。两资产 status=COMPLETE。
  - `fed-0002` MACRO/OFFICIAL_PRIMARY，actual_available=15:05:06 → 30m 窗至 15:35:06 超出数据 → **PENDING**（move-so-far 有值、final=None）。
  - `geo-0001` INTERNATIONAL/gdelt_sim → 传输拒绝路径照旧展示。
  - 14:32 bar（收盘 14:33 > 14:32:02）不得进 fed-0001 基准——测试断言基准恰为 600.25/520.10（可用性门控证明）。
- [ ] **RED 测试**：fixture 断言（事件数/资产/时间）→ `TestFullWindowFixture`：2 分析、1 拒绝、4 后效（fed-0001 SPY COMPLETE final=Decimal("-50.0")；QQQ COMPLETE final=Decimal("27.9")；fed-0002 ×2 PENDING final None）；corroboration SPY=AGREE、QQQ=CONTRADICT
- [ ] 实现 stream/slice 参数化 + chart_series + SVG 渲染；entry `--scenario full-window`
- [ ] `test_dashboard_matches_raw_evidence`：渲染结果读 evidence.jsonl，断言 HTML 含 SIM_AFTERMATH 的 final bps 字符串、PENDING 标注、SIM_INGEST bars 计数——**dashboard 与原始证据完全一致**
- [ ] 全套相关测试绿后，`.venv/Scripts/python.exe scripts/run_r10_vertical_slice.py --scenario full-window` 实跑；复制 HTML 到 evidence 目录；Edge headless 截图（`msedge --headless=new --screenshot=... --window-size=1280,2400 file:///<html>`，失败则 Playwright 兜底）；写 E2E_FULL_WINDOW_ACCEPTANCE 记录（六项证明逐条对应裁决 §4）
- [ ] Commit `feat(r10): full-aftermath-window E2E fixture + acceptance artifacts (§4)`

### Task 9: 缺陷处置记录 + 延期 minor 清单

**Files:**
- Create: `artifacts/evidence/r10/DEFECT_DISPOSITION_round3_2026-12-07.md`
- Create: `artifacts/evidence/r10/deferred_minors_2026-12-07.md`

- [ ] 处置记录：裁决 §2 七项 → 逐项映射本计划 commit SHA + 反例测试名（P0-1..P0-4、P1-1..P1-3）
- [ ] 延期清单：从 `regression_2026-12-07.md`（10 项 Minor 暂缓记录）+ 四门证据重构可考条目；仅记录有出处的条目，标注 `DOCUMENTED`+来源；不可考处如实写"原始评审 transcript 未入库，仅汇总级记录"——不虚构
- [ ] Commit `docs(r10): round-3 defect disposition + deferred minors list`

### Task 10: 全量回归 + M3 身份 + 冻结核对（§3）

**Files:**
- Create: `artifacts/evidence/r10/regression_closeout_2026-12-07.md` + `regression_closeout_final_run.log`

- [ ] `.venv/Scripts/python.exe -m pytest -q`（退出码为准）→ exit 0；原始输出存 log
- [ ] `git diff 0847761 -- src/trading_lab/contracts/` → 空（字节级）；`scripts/check_architecture.py` → exit 0；`test_m3_r2_identity_*` 在套件内绿
- [ ] `git status` 核对：M2 证据日志若被改写先恢复；新证据文件之外无意外变更
- [ ] Commit `docs(r10): closeout full regression evidence (exit 0)`

### Task 11: 三份授权包定稿（§6，分批结构）

**Files:**
- Modify: `docs/auth/AUTH-A-RT_application_draft_2026-12-07.md`、`docs/auth/AUTH-INFO-SOURCES_batch1_draft_2026-12-07.md`、`docs/auth/AUTH-B-SCOPE_gdelt_metadata_draft_2026-12-07.md`（仅补缺，不重写）

- [ ] 逐份核对十要素：主机、接口、标的、频率、预算、存储权限、保留周期、数据用途、有效期限、停止条件；缺哪补哪，其余原文不动
- [ ] 分批标注：AUTH-A-RT 内区分第一批（SPY/QQQ 实时分钟）与第二批（18 只观察 ETF）；AUTH-INFO-SOURCES 区分 Fed（第一批）与 GDELT/BLS/BEA/SEC（第二批）；AUTH-B-SCOPE 标注第三批（DeepSeek 许可核查后的内容范围扩展）
- [ ] 各包明确：第二/三批不阻塞第一批业务准备；当前 Fed-only 授权不变；R7 真实 LLM 研究暂停维持
- [ ] Commit `docs(r10): finalize AUTH packages with batch phasing (§6)`

### Task 12: 提交前扫描 + PR 证据组装 + CI 绑定（§7）

- [ ] 扫描本轮新增文件：密钥模式、`C:\Users\jabin`、生产账本/真实预算账本引用、受限原始行情/新闻正文（sim fixture 内容除外）；发现即移除并记录
- [ ] `git status` 确认五个 ops 生产收据仍未跟踪、未混入
- [ ] `git push`；`gh pr edit` 更新正文：四门证据、处置记录、延期清单、回归证据、三份授权包、E2E HTML/截图（相对链接）——全部绑定至 PR 最新 SHA
- [ ] `gh run list --commit <最新SHA>` / `gh pr checks` 记录 CI 实际结果（ubuntu flake 则 `pytest --failed` 重跑并如实记录）；CI 结论写入 regression_closeout 记录的 canonical CI 栏
- [ ] PR 正文重申：合并 USER_PENDING（§1）；生产轨 e3cb183 独立运行验收（§8，12-08 06:30 由运维轨验收，本 PR 不触碰）
