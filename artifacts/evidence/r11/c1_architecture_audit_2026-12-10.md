# C1 Architecture Audit — Does R10 Intel Reach the R5–R7 Decision Chain?

Date: 2026-12-10 · Audited tree: worktree `business-mvp-v01`, branch `r10/phase3-real-runtime` @ bb17f8d ·
Scheduled production runs the FROZEN ops worktree `C:\shutu\ops_repo` @ e3cb183 (PR #9 merge).

## Verdict

**NOT_WIRED.** The R10 AI market-intelligence products (`artifacts/r10_state/runtime/analysis_state.json`,
`macro_latest.json`, `view_latest.json`, `sources/events.json`, `assessment_latest.json`) have a **closed reader
set**: the R10 runtime itself (writer + state restore), the R10 dashboard (display-only HTML), R10 diagnostic
scripts, and tests. No strategy, portfolio, risk, OMS, shadow-account, or research component reads any of them.
The R5 daily decision chain runs independently and consumes its **own, older** information channel (Fed press
releases → `business.information` events → RULE + DeepSeek LLM analyzers) — so "AI reaches decisions" is
partially true via the R4-era channel, but R10's multi-source market intelligence does not reach any decision.

Proof is in §3; wiring recommendation in §5.

---

## 1. INVENTORY

| Component | Path(s) | Role (one line) | Entry points / schedule |
|---|---|---|---|
| R3/R4 strategy research | `scripts/run_r2_research.py`, `scripts/run_r3_competition.py`, `scripts/run_m3_baselines.py`, `scripts/run_m3_r2_baselines.py`, `src/trading_lab/business/research.py`, `src/trading_lab/backtest/` | Pre-registered historical research: baselines, fair WF competition over the research-window snapshot (SPY/QQQ) | Manual, one-shot; outputs `artifacts/evidence/…` reports |
| R5 Forward Daily engine (main account) | `src/trading_lab/business/daily.py` (`DailyWorkflow`), `decision.py`, `strategies.py`, `router.py`, `regime.py`, `analyzers.py`, `information.py`, `continuous.py`, `scripts/run_business_mvp.py` | One decision instant per cycle: PIT features → info-event assessments → regime hysteresis → candidate strategies → SchemaGate → router → TargetPortfolio; PENDING fills at next session open through RiskEngine→OMS→FakeBroker | **Scheduled**: `\ShutuDailyRun` daily 06:30 → `scripts/run_production.ps1` stage `daily_cycle_<session>`; state `C:\shutu\state\daily_r4` |
| R6 adaptive portfolio (learning) | `src/trading_lab/strategy_learning/` (`daily_loop.py`, `blend.py`, `trigger.py`, `incumbent_engine.py`, `challenger.py`, `weight_learner.py`, `degradation.py`, `daily_degradation.py`, `rebalance.py`, `lifecycle.py`), `scripts/run_learning_daily.py`, `scripts/run_learning_shadow.py`, `scripts/run_c_learning_replay.py` | Monthly preregistered retrain trigger (≥28d) over research-window snapshot; version register → learning-blend weights → independent shadow book | Trigger + blend-shadow stages inside `run_production.ps1` (daily 06:30); register `C:\shutu\state\learning\versions.json` (last trained 12-01) |
| R7 autonomous research | `src/trading_lab/research_agent/` (`hypothesis_gen.py`, `dsl.py`, `validate.py`, `experiment_registry.py`, `factor_library.py`, `hypothesis.py`), `scripts/run_r7_research_cycle.py` (deterministic), `scripts/run_r7_ai_cycle.py` (DeepSeek gateway) | Closed research loop: hypotheses (≤6/round AI via gateway) → equal-basis WF experiments → append-only registry → report | **Manual only**; last runs 12-01/12-02 (`artifacts/evidence/r7/`) |
| Risk engine | `src/trading_lab/risk/` (`engine.py` `evaluate()`, `policy.py`, `producer.py`) | Per-leg risk verdict inside every execution; `RiskDecision` contract | In-chain (no standalone schedule) |
| Portfolio management | `src/trading_lab/contracts/events.py` (`TargetPortfolio`/`AllocationItem`) + `business/decision.py` `_build_portfolio` + `strategy_learning/rebalance.py` (band + weight quantum) | Target-portfolio construction, gate admission, rebalance banding | In-chain |
| OMS | `src/trading_lab/oms/` (`engine.py`, `journal.py` `OrderJournal`, `egress.py`, `fence.py`, `states.py`) | Order journal, fence, egress; single-writer state machine on sqlite in the account state dir | In-chain |
| Shadow accounts (R5 A线, fixed books) | `src/trading_lab/business/shadow.py` (`SHADOW_STRATEGIES` = B1_buy_hold_50_50 / core_satellite_70_30 / vol_target_10), `scripts/run_shadow_accounts.py` | Each fixed strategy's CURRENT target through an independent `DailyWorkflow` state dir (real gate→risk→OMS→fake-broker chain), idempotent per session | **Scheduled**: stage `shadow_accounts` in `run_production.ps1`; books at `C:\shutu\state\shadow\<book>\` (last write 12-10 06:30) |
| Paper trading | `src/trading_lab/brokers/fake.py` (FakeBroker) + `business/mockexec.py` (`MockExecutionStack`), `business/continuous.py` (`ContinuousMockRunner`) | Virtual fills at next-session open, commissions, ledger conservation; LIVE is dry-run-only by contract (`contracts/runtime.py`) | In-chain; no standalone paper daemon |
| M3.5 S8 real shadow (separate plane) | `scripts/run_m35_s8_shadow_real.py` (`check-config`/`selftest`/`collect`/`status`), `apps/trading_daemon/` (SYNTHETIC_REPLAY-only forward harness), `scripts/run_m35_shadow_replay.py` | Operator-gated read-only real-shadow window collection; offline synthetic replay harness | Manual / operator-scheduled cycles; terminal window receipts |
| Cockpit (ops dashboard) | `cockpit/generate.py` + `discovery.py`/`metrics.py`/`blocks_*.py`/`page.py` (flat, no `__init__.py`, no sibling imports) | Read-only HTML over production runs/merged/state trees → `C:\shutu\state\cockpit\index.html`; **does NOT read `r10_state`** | **Scheduled**: stage `cockpit_refresh` daily 06:30 |
| R10 runtime (intel production) | `apps/r10_runtime/runtime.py` (`R10Runtime`), `fused_synthesis.py`, `dashboard.py`, `acceptance.py`, `assessment_io.py`, `stream_diagnostics.py`; `scripts/run_r10_runtime.py`, `scripts/run_r10_live_dashboard.py` | 60s tick: poll sources (alpaca_news/fed_press/gdelt/bls/bea/edgar) → EventStore → fused LLM synthesis → view_latest/macro/analysis_state + heartbeat; dashboard loop → `market_intel_real.html` | **Manual launcher** `artifacts/r10_state/runtime/launch_r10.ps1` (no Windows task); **live now** (PID 32620, heartbeat 12-10 10:05Z); state `artifacts/r10_state` (gitignored dev root, `data/dev_root.py` gate) |
| R10 data planes | `apps/market_gateway/` (A: Alpaca WS/historical), `apps/info_gateway/` (B: fed/bls/bea/edgar fetchers), `apps/llm_gateway/` (`deepseek_client.py` `CostedDeepSeekClient` + budget) | Vendor adapters, fetch ledger, source authorization, costed LLM | Library + R10 runtime / r7 scripts |
| Gateways shared with R5 | `apps/llm_gateway` (R5 `--llm-activation`, R7, R10), `apps/info_gateway/fed_releases.py` (feeds both `fetch_info_events.py` for R5 and R10 B-line) | DeepSeek cost/budget; Fed RSS → `events.jsonl` (business schema) | See above |

## 2. Scheduled task (what actually runs daily)

`\ShutuDailyRun` (only Shutu/R10 task registered), daily 06:30, next run 12-11 06:30:

```
Command : pwsh.exe -File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha e3cb183
```

`run_production.ps1` stage chain (frozen worktree @ e3cb183): freeze gate → authorization gate →
`update_market_data.py` (SPY/QQQ, AUTH-A counter) → `merge_market_data.py` → `fetch_info_events.py`
(Fed press RSS, OPTIONAL) → **`run_business_mvp.py --mode daily`** per unprocessed session (CRITICAL) →
`run_shadow_accounts.py` (3 fixed books) → `run_learning_daily.py` (R6 trigger) → `run_learning_shadow.py`
(learning_blend book) → `cockpit/generate.py` → idempotent replay → evidence JSON.
**No R10 stage exists anywhere in the chain.** `scripts/daily_run.ps1` is the older manual/acceptance variant
(documented schtasks example never installed).

R10 runtime is started **manually** via `artifacts/r10_state/runtime/launch_r10.ps1` (pins this worktree,
creds dot-sourced from `C:\shutu\secrets`, single-instance pid lock); no scheduled task references it.
Verified live: python.exe PID 32620 matches `runtime.pid`; heartbeat/view_latest 12-10 10:05Z,
`market_intel_real.html` 10:06Z (60s dashboard loop). `analysis_state.json`: 101 analyzed events, last
fused analysis 12-10T00:39Z, fired window `2026-12-09T13:35`. `view_latest.json`: assessment PRESENT,
provenance all REAL, bars DISCONNECTED (after-hours staleness), per-asset read SPY/QQQ=UNCERTAIN,
sectors NEUTRAL.

## 3. THE ANSWER — reader proof (absence)

Every reference to the R10 intel products in the tree (grep + codegraph, artifacts/tests excluded from the
reader claim):

| Product | Writers | Readers |
|---|---|---|
| `runtime/analysis_state.json` | `apps/r10_runtime/runtime.py:786` (`_save_analysis_state`) | `apps/r10_runtime/runtime.py:772` (`_load_analysis_state` — self-restore only) |
| `runtime/view_latest.json` | `apps/r10_runtime/runtime.py:1045` | `apps/r10_runtime/dashboard.py:86` (display HTML); `apps/r10_runtime/runtime.py` self-restore; tests |
| `runtime/macro_latest.json` | `apps/r10_runtime/runtime.py:848-856` | `apps/r10_runtime/dashboard.py:88` (display HTML); tests |
| `runtime/assessment_latest.json` | `runtime.py:812`, `apps/r10_runtime/fused_synthesis.py:141` | `apps/r10_runtime/dashboard.py:84` (display) |
| `runtime/heartbeat.json` / `poll_state.json` / `licensed_texts.json` | `runtime.py:1056/710/370` | `dashboard.py:85-89` (display); runtime self-restore |
| `sources/events.json` (R10 EventStore) | `runtime.py:249` (ingest) | `apps/r10_runtime/fused_synthesis.py:110` (synthesis input), `scripts/run_r10_phase2_sources_demo.py` (demo), tests |

Module-level confirmation: `trading_lab.intel` and `apps.r10_runtime` are imported **only** by
`apps/r10_runtime/*`, `src/trading_lab/intel/*`, `scripts/run_r10_*.py`, and tests. Zero imports from
`business/`, `strategy_learning/`, `research_agent/`, `oms/`, `risk/`, `apps/trading_daemon/`, `cockpit/`.
The scheduled chain (`run_production.ps1`) contains no `r10` reference. The ops cockpit reads only
`C:\shutu\runs|data|state` trees (`cockpit/discovery.py`), never `r10_state`.

**The one interface the chains share is coincidental, not a wire**: `apps/info_gateway/fed_releases.py`
serves both `scripts/fetch_info_events.py` (R5: one Fed press item → `events.jsonl` business schema →
RULE + DeepSeek analyzers inside `DailyWorkflow._decide`) and the R10 B-line adapters (same Fed feed into
the R10 EventStore schema, richer sources). The two event formats and stores are distinct
(`business.information` loader schema vs R10 `EventStore` revisions/categories); no component converts
between them. Last production evidence (`C:\shutu\runs\production\acceptance_evidence.json`, 12-10 04:30Z):
status COMPLETED exit 0, CATCHUP target 12-08, `ai_provider` REAL:DEEPSEEK — decisions happened, fed by the
legacy info channel only.

## 4. Shadow / paper execution

- **Shadow account ledger**: `C:\shutu\state\shadow\{B1_buy_hold_50_50, core_satellite_70_30, vol_target_10, learning_blend}\daily_state.json` + `exec\` sqlite stack. **Scheduled** daily 06:30 inside `run_production.ps1` (OPTIONAL stages `shadow_accounts` and `learning_blend_shadow`), driven by `scripts/run_shadow_accounts.py` / `scripts/run_learning_shadow.py` with bounded per-session asof. All four books last wrote 12-10 06:30.
- **Paper trading**: no separate daemon — the `MockExecutionStack` (FakeBroker, `src/trading_lab/brokers/fake.py`) is embedded in every `DailyWorkflow` account (main `C:\shutu\state\daily_r4\exec`, shadow books). Fills only at the next session's open; risk re-checks every leg.
- **M3.5 S8 real shadow** (`run_m35_s8_shadow_real.py collect`) and the **M3.5 synthetic daemon** (`python -m apps.trading_daemon --mode synthetic-replay`): manual/operator-gated, not on the daily task.
- **R10 runtime**: manual launcher; currently alive (PID 32620).

## 5. R5/R6/R7 liveness check

- **R5**: ALIVE — scheduled daily; evidence 12-10 06:30 (`daily_cycle_20261210_043002`, COMPLETED/exit 0; decision session 12-08 catch-up, bounded asof `2026-12-08T14:30Z`).
- **R6**: ALIVE as trigger cadence — `learning_trigger` + blend-shadow ran 12-10 06:30 (`degradation_daily.json`, `challenger.json` updated); `versions.json` unchanged since 12-01 (monthly trigger NOT_DUE since; learning-blend book applies the 12-01 version daily).
- **R7**: DORMANT — manual only; latest cycles 12-01 (`cycle_20261201`, registry) and 12-02 (two AI rounds); nothing scheduled, nothing since.
- Other `artifacts/` subdirs: `r10_state` (live, today), `evidence` (audit trail), `poc` (frozen). No other runtime state dirs in the worktree; all R5/R6 operational state lives under `C:\shutu\state` + `C:\shutu\runs\production`.

## 6. Minimal wiring point (recommendation)

**Seam of least surface: `DailyWorkflow._decide()` — `src/trading_lab/business/daily.py:448-480`.**

The assessments list built at `daily.py:463-471` is the ONLY place information enters the decision, and it
already flows everywhere downstream without new surface:

- `regime.step(asof, features, assessments, vol_history)` at `daily.py:472` (regime hysteresis in
  `business/regime.py`),
- `orchestrator.decide(..., info_assessments=assessments)` at `daily.py:475` →
  `candidate.propose(asof, features, regime, info_assessments, exposure)` (`business/decision.py:136`) and
  `router.select(..., info_assessments=...)` with existing **INFO_VETO** semantics
  (`business/decision.py:155-157`, `business/router.py`), then rationale trail.

Concretely: a small reader that converts `artifacts/r10_state/runtime/view_latest.json` (per-asset
`market_read`, provenance, `generated_at`) into `InformationAssessment` contracts
(`src/trading_lab/business/models.py:91` — `event_id="r10_view:<generated_at>"`, `asset=SPY/QQQ/…`,
`direction` from the per-asset read, `category=MACRO`, `analyzer="R10:market_state_view"`,
`confidence`/`status` honest, `evidence_ref=view_latest.json`) and appends them to `assessments` in
`_decide` (or injects them as an extra analyzer/bundle member in `DailyWorkflow.open`,
`daily.py:301-325`, mirroring the existing `info_file` parameter pattern). Zero contract changes
(`InformationAssessment` already carries everything), zero execution-path changes — the gate/risk/OMS
chain is untouched.

Required discipline at that seam (consistent with existing rules):
1. **Freshness gate**: refuse/fail-open STALE views (compare `generated_at` against decision `asof`;
   `EVENT_VALIDITY_DAYS` pattern at `daily.py:118` / `valid_until`) and record the degradation honestly
   (`R10_VIEW_STALE_REUSED` style reason) — R10 bars carry a 90s staleness bound; a daily 06:30 consumer
   must declare its own bound.
2. **Schema/format bridge**: R10 `EventStore` events ≠ `business.information` events; read the fused
   view, not raw events, to avoid a PIT-format conversion layer.
3. **Operational wiring** (only after the code seam): a new OPTIONAL stage in `scripts/run_production.ps1`
   passing the view file to the daily cycle (the `--info-file` pattern at `run_production.ps1:476-495`,
   `562-567`). Note production runs the FROZEN `C:\shutu\ops_repo` @ e3cb183 — any wiring change requires
   a new accepted SHA and re-freeze (stage-gate process), not just a dev-tree commit.

**Alternative narrower seam** (selection-only influence, no proposal change): feed R10-derived assessments
only to `CandidateRouter.select` (`business/router.py`) so the existing INFO_VETO path can block/veto
candidates on intel — smallest possible behavior delta.

**Baseline chain that already runs without R10**: R5 daily cycle inputs = merged SPY/QQQ snapshot
(`C:\shutu\data\merged\production_*`), Fed-press info events (`fetch_info_events.py`, fresh-or-stale-reuse),
DeepSeek LLM activation (`provider_activation.yaml`), persistent state `C:\shutu\state\daily_r4`.
R6 inputs = same snapshot + `versions.json`. Neither consumes any R10 product.
