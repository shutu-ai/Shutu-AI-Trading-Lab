# RULING 2026-12-11 — 业务闭环收口及长期自主运营授权（正式裁决 + 执行记录）

> Status: **OPERATIONS_MODE** (R11 closed, R12 NOT opened). This file is the
> canonical record of the operator's ruling received 2026-12-11 ~16:45 local
> and the execution plan it authorizes. Verbatim ruling first; then the
> verified machine state; then tonight's execution card (self-contained for
> any fresh session).

## 1. Operator ruling — VERBATIM

## 1. 最终裁决

最新main 93e889b及文档提交9422e3b已核查。

研发功能原则验收通过。

结束R11集中研发阶段，不启动R12。

系统正式转入持续业务运营、前向研究和长期效果验证。

此前真实业务优先及自动运营授权继续有效。

## 2. R10运行时受控切换授权

明确批准ShutuR10Runtime重新绑定当前正式冻结版本93e889b。

不必再次申请批准。

优先在今晚D-0运行完成后的非交易时段执行。

采用正常停止、保存状态、更新任务动作、重新启动、单实例及心跳核验的方式。

禁止直接修改正在运行的任务动作。

如切换前发生自然退出或异常崩溃，直接执行已授权恢复流程。

保持三个正式调度任务与实际冻结树的一致性。

后续冻结升级必须同步检查所有引用该冻结树的正式调度任务。

## 3. 今晚业务闭环验收

保持正常23:30自动调度。

在决策前自动检查R10最新真实综合分析的：

实际锁定时间。
来源覆盖。
数据新鲜度。
真实LLM provenance。
有效期。
与当前决策时点的PIT一致性。

如存在值得分析的新信息且当前综合研判缺失或过期，按既有授权自动进行真实DeepSeek分析。

不重复分析无变化的旧信息，不伪造分析锁定时间。

核验D-0 NORMAL决策、实际数据截止、预算、AI有效消费、B与B_no_ai对照、七账本连续性及Cockpit更新。

记录实际结果。

无AI决策影响、无成交、NOT_DUE均为合法结果。

不强行制造交易或学习行为。

## 4. 建立自动业务验收闭环

复用已有E4报告、运行日志和调度证据。

正常运行结束后自动完成业务状态核查及每日运营报告。

无需操作者每天召唤Agent执行常规验收。

每日报告至少包含：

- 真实行情及信息覆盖。
- 最新AI市场研判及实际决策消费。
- 模拟账户资产、仓位及成交。
- B与B_no_ai决策及效果对照。
- R6学习状态。
- R7研究状态及候选策略。
- 实际费用、数据异常及运行状态。

仅在实质性异常、授权不足或需操作者处理的事项出现时请求人工介入。

## 5. 长期持续研究与自适应学习

继续运行R10、R5、R6、R7及全部影子账户。

形成：

市场感知→综合分析→量化决策→模拟执行→效果观察→研究假设→独立验证→候选竞争→学习反馈。

保留完整可追溯证据。

不使用历史追赶结果冒充按时前向结果。

不少于20个匹配真实前向会话后，开展初步效果评价。

同时保留AI不可用时的实际运营表现，单独统计AI覆盖率和降级情况，避免只选择AI成功的会话评价系统。

未经充分验证的候选策略不得自动替换正式策略。

## 6. 代码和报告管理

9422e3b为纯文档提交。

允许后续正常归档及条件合并，不因此触发不必要的生产重新冻结和运行时重启。

保留有效架构，及时清理无用代码。

不再成立集中开发轮次。

仅针对实际运营缺陷、安全问题和有证据支持的业务改进进行最小开发。

## 7. 授权管理

DeepSeek正常启用。
monthly_cap_usd=UNSET。
共享总预算及调用上限保持不变。

AUTH-A/C到期前提醒操作者完成续期。

BEA密钥轮换按既有流程处理。

Holdout=SEALED。
PAPER_WRITE=NOT_AUTHORIZED。
LIVE_TRADING=PROHIBITED。

本指令不授权真实券商订单及真实资金交易。

## 8. 正式运营目标

系统不依赖Claude、Codex或人工持续推动。

让真实市场数据、AI分析、模拟决策、自主研究及持续学习长期自动运行。

业务闭环的完成以真实运营证据为准，不以新增PR、测试数量或验收门数量为目标。

---

## 2. Verified machine state (read-only recon, 2026-12-11 16:45–17:00 local)

| Item | Observed |
|---|---|
| origin/main | **93e889b** = "Merge pull request #34 from shutu-ai/r11/wave-2-activation" — the frozen version named by §2. Dev checkout's local `main` ref is stale at dee96b2 (ancestor); origin/main is authoritative. |
| Branch state | `r11/wave-2-activation` tip = 9422e3b (pure docs, §6 archival grant), one commit ahead of what PR #34 merged. |
| `\ShutuDailyRun` | Ready; action pins `-ExpectedRepoSha 93e889b`; last run 12-11 06:30 (CATCHUP, PARTIAL exit 7 — see below); next 12-11 23:30. |
| `\ShutuR10Runtime` | **Running** (pid 37072 since 12-10 19:37 local); action still pins `-ExpectedRepoSha be31a1f` — **the pin gap §2 pre-approves closing tonight**. `LastResult 0x800710E0` = IgnoreNew refusing re-fire at 00:00 while the instance is alive — benign. |
| `\ShutuR7Research` | Ready; next 12-12 07:30; resolves the frozen tree from its own script path (ops_repo HEAD), no explicit pin → already consistent, unaffected by tonight's task-pin change. |
| ops_repo | HEAD = 93e889b, `status --porcelain` clean. |
| 06:30 run | CATCHUP→12-10; all required stages exit 0; PARTIAL(7) from two optional stages (`shadow_accounts` exit 1, `learning_blend_shadow` exit 5), single root cause: pre-fix books lacked `exec.broker_event_seq` and the 871ca7b fail-closed guard refused to guess. **Already repaired 12-11 ~10:53** (2171256: journal-derived counters 4/4/2/4 written inside `exec`, backups archived, both stages replayed exit 0). Disk verified: all 7 book state files carry `exec.broker_event_seq` (4/4/0/0/0/4/2). Tonight should run COMPLETED. |
| R10 runtime health (14:47Z snapshot) | IN_SESSION, tick 1211, stream SUBSCRIBED HEALTHY, bars fresh (~16 s), 0 transport errors, 0 reconnects; sources on cadence; `gdelt_doc` 429 recorded (known throttle, benign); analysis provenance REAL but `last_analysis_at` = **12-10 17:01Z** (today's post-close analysis expected ~17:0xZ — T1 below verifies). |
| AUTH-A / AUTH-C | Both run **through 2026-12-31** (20 days left). Renewal minimal materials ready: `artifacts/evidence/ops/2026-12-10_r11_wave2/RENEWAL_MIN_MATERIALS_2026-12-10.md`. §7 reminder duty — operator reminder issued 12-11; re-surface in every nightly record until renewed. |
| E4 daily report | `scripts/run_daily_business_report.py` (R11 directive E4, 12-10) already wired into `run_production.ps1:973`; sections 1–9 cover every §4 minimum; ran exit 0 this morning. §4's automatic-report requirement is therefore ALREADY MET mechanically; residual = durable nightly *verification/escalation* (see §6 of this file). |
| Timezone | Host local = UTC+2 (23:30 trigger = 21:30Z; US cash session 16:30–23:00 local). |

## 3. Tonight's execution card (2026-12-11 evening)

Machine facts used throughout:
- State root: `C:\shutu\state\r10`; pid lock `runtime\runtime.pid`; heartbeat
  `runtime\heartbeat.json`; graceful stop = create `runtime\STOP`; emergency
  (NOT tonight) = `runtime\STOP_ALL`.
- Runs root: `C:\shutu\runs\production` (per-cycle dirs, `logs\`,
  `evidence\acceptance_evidence_*.json`, `summary.json`).
- Frozen tree: `C:\shutu\ops_repo` @ 93e889b — **never modified tonight**;
  the switchover changes ONLY the task action's `-ExpectedRepoSha`.
- Standing hard limits: never `Set-ScheduledTask` a RUNNING task (12-10
  incident 0xC000013A); never roll ops_repo back to be31a1f (would break the
  daily task's 93e889b freeze gate); HOLDOUT=SEALED;
  PAPER_WRITE=NOT_AUTHORIZED; LIVE_TRADING=PROHIBITED; no fabricated lock
  times or evidence; zero-denominator → INCONCLUSIVE.

### T1 — 19:37 local (17:37Z): pre-decision analysis check (§3)

Read-only. Files:
`C:\shutu\state\r10\runtime\heartbeat.json` (`modules.analysis`) and
`C:\shutu\state\r10\runtime\assessment_latest.json`.

Check and record: `last_analysis_at` is TODAY (~17:0xZ, i.e. after the
12-10 17:01Z value); provenance = REAL; `locked_at` ≤ tonight's decision
asof (the 23:30 firing decides at real clock ≈ 21:30Z); validity window
covers the decision moment; source coverage recorded (cadence-wait sources
named); data freshness consistent with the lock.

Branch logic:
- Locked fresh & REAL → snapshot the values into the evening record. Done.
- Still showing 12-10 by 19:37Z+ε → check whether an analysis cycle is
  mid-flight (heartbeat age, module state), diagnose from runtime state.
  Only if the synthesis will be missing/stale at decision time AND new
  information exists worth analyzing (a full trading day will have
  elapsed — assume yes unless evidence says otherwise), trigger the REAL
  DeepSeek synthesis via the existing authorized entry
  (`scripts/run_r10_fused_synthesis.py`, AUTH-B rider; budget ledger
  enforced, shared caps unchanged, monthly_cap UNSET). The script records
  its own real lock time and provenance — never hand-edit either.
  Do NOT re-analyze unchanged old information.

### T2 — 23:30 local: D-0 fires (automatic)

Do nothing during the run; never manually fire the task. Expected:
mode NORMAL, target 2026-12-11, decision asof ≈ 21:30Z.

### T3 — ~23:45 local: post-run acceptance (§3)

Watch `C:\shutu\runs\production\evidence\acceptance_evidence_*.json`
(newest) + the cycle dir. Verify and record AS OBSERVED:
- status COMPLETED (if PARTIAL/BLOCKED → record honestly + diagnose which
  stage/log; do not rerun stages without cause);
- run_mode NORMAL, target_session 2026-12-11, real data cutoff;
- `r10_view` WIRED and **lawfully consumed** (analysis locked_at ≤ decision
  asof) — this is the first true REAL_AI_CONSUMPTION data point; if the
  bounded gate refused the view, record that refusal as the lawful outcome;
- decision + reasons persisted; budget ledger rows only for real calls
  (`C:\shutu\state\llm\llm_calls.jsonl`, `budget.sqlite3` read-only);
- B vs B_no_ai: per-session summaries in `groups\` vs `groups_noai\`;
- seven books continuous; cockpit refreshed (mtime); E4 report emitted
  (`artifacts/evidence/r11/e4_daily_business_report_2026-12-11.md`).
NO AI influence / no fills / NOT_DUE are all LEGAL outcomes — record, do
not force trades or learning.

### T4 — after T3, in non-trading hours (US closed since 23:00 local): controlled switchover (§2)

```powershell
# 0) archive before-state
Export-ScheduledTask -TaskName ShutuR10Runtime |
  Out-File C:\shutu\runs\r10_repin_20261211\task_before.xml -Encoding utf8
# 1) graceful stop
New-Item -ItemType File C:\shutu\state\r10\runtime\STOP
# 2) wait for graceful exit (tick ~60 s): pid from runtime.pid gone,
#    heartbeat stops advancing; timeout ~5 min, then verify Get-Process
# 3) confirm task State is NOT Running (Get-ScheduledTask ShutuR10Runtime)
# 4) update the action pin ONLY NOW (12-10 order: update → then STOP removal)
#    new arguments: ... run_r10_runtime.ps1 -ExpectedRepoSha 93e889b
#    (clone the existing action object, replace only Arguments)
# 5) value-blind preflight @ the new pin, zero writes:
#    pwsh -File C:\shutu\ops_repo\scripts\run_r10_runtime.ps1 `
#      -VerifyOnly -ExpectedRepoSha 93e889b   → expect PASS (lock now free)
# 6) REMOVE C:\shutu\state\r10\runtime\STOP   (a leftover would kill the
#    next instance on first tick)
# 7) Start-ScheduledTask -TaskName ShutuR10Runtime
# 8) verify within ~5 min: ONE python run_r10_runtime instance; runtime.pid
#    = new pid; heartbeat last_tick_utc fresh (<3 min); phase label recorded
#    as observed (off-hours phase expected — do not require IN_SESSION);
#    0 stopfiles under the state root
Export-ScheduledTask -TaskName ShutuR10Runtime |
  Out-File C:\shutu\runs\r10_repin_20261211\task_after.xml -Encoding utf8
```

If the runtime died on its own BEFORE T4: recovery IS the switchover — no
live instance → task safe to re-pin → start → verify (§2's pre-authorized
recovery path). Expect a `NO_BARS_SINCE_OPEN` self-report on any off-hours
restart (per-process frame counters reset at 12-10; it resolved by 12-11
morning) — record, don't treat as failure by itself.

Consistency close-out (§2): all three tasks consistent with the frozen
tree — DailyRun pins 93e889b (already), R10Runtime pins 93e889b (now),
R7Research resolves ops_repo HEAD = 93e889b (already). ops_repo untouched.

### T5 — records & report

Write the evening verification record (T1–T4 outcomes, AS OBSERVED) into
this directory (`EVENING_VERIFICATION_2026-12-11.md` + evidence JSON where
applicable); update auto-memory; report to the operator — including the
AUTH-A/C 2026-12-31 renewal reminder — ONLY flagging substantive anomalies;
a clean night needs a one-line record, not a summons.

## 4. Standing authorizations this ruling activates

- R11 closed, R12 NOT opened; no new development rounds (§6: minimal dev
  only for operational defects / security / evidence-backed improvements).
- The §2 switchover is PRE-APPROVED — no further approval request needed.
- DeepSeek enabled, monthly_cap_usd=UNSET, shared budget & call caps
  unchanged; BEA rotation per existing runbook; AUTH renewal reminder duty.
- Docs archival & conditional merge of docs commits allowed (9422e3b +
  this file's commit) without production re-freeze or restart.

## 5. Gate expectations for tonight (no pre-claims)

- REAL_AI_CONSUMPTION: first true consumption IF the T1 lock precedes the
  decision asof — otherwise the lawful refusal is the recorded outcome.
- CROSS_PROCESS_FILL: first fill only if the strategy first signals a
  position; all-cash HOLD continues to be legal.
- DECISION_INFLUENCE: first forward twin data point (may legitimately be 0).
- Forward-session counter for §5's ≥20-session evaluation: tonight = the
  first D-0 NORMAL session (12-10 morning catch-ups stay honestly labeled
  CATCHUP and do NOT count as on-time forward sessions).

## 6. §4 residual — durable nightly verification (design note, NOT tonight)

Mechanical verification/escalation beyond what run_production.ps1 already
emits (E4 report + acceptance evidence). Constraints discovered today:
(a) the verifier must live OUTSIDE `C:\shutu\ops_repo` — an untracked file
would dirty the frozen tree and trip the freeze gate; (b) a 4th Windows
scheduled task is a structural change to the "three formal tasks" — propose
to the operator before registering; (c) session-scoped agent schedulers die
with the session — durability must come from a script + scheduled task, not
from an agent session. Candidate: `C:\shutu\ops_local\verify_business_state.ps1`
@ ~00:20 local, reads newest acceptance evidence + E4 report + heartbeat +
ledger continuity, writes `C:\shutu\state\ops_verification\<date>.json`
(PASS / ANOMALY + reasons), surfaces ANOMALY to the operator; agent
judgment stays available on demand. Build in daytime with tests, never
rushed before a firing.
