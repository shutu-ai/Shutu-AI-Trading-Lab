# R5–R7 Final Operational Readiness Gate — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the R5–R7 final operational readiness gate for PR #8: scheduler safety, catch-up/business time semantics, business success semantics, crash recovery, per-cycle evidence, polluted-ledger cleanup plan, test-isolation hardening, deployment readiness — without extending business features.

**Architecture:** Reuse the existing chain (`run_production.ps1` → `update_market_data.py` → `merge_market_data.py` → `run_business_mvp.py --mode daily` → shadows/learning/cockpit) and the existing `DailyWorkflow` state machine (idempotent per-session cycles, PENDING→next-open fills, reconciliation HALT). The wrapper gains a bounded decision-asof derivation (Python helper in `scripts/next_trading_day.py`), an explicit stage status contract, per-stamp evidence files, and a value-blind AUTH-A preflight. A pytest harness runs the REAL wrapper end-to-end offline against a fixture repo with a recording python shim.

**Tech Stack:** PowerShell 7 (wrapper; runs under WinPS 5.1 too), Python 3.11 + pytest (tests), Windows Task Scheduler (`schtasks`), no new dependencies.

**Spec:** user task directive "R5–R7 Final Operational Readiness Gate" (§1–§11, pasted 2026-12-04) + `docs/plans/R5-R7_master_plan.md` + `artifacts/evidence/ops/2026-12-04_final_acceptance_repair/` (prior round state).

## Global Constraints (from spec §1, §10 + AGENTS.md)

- HOLDOUT=SEALED; PAPER_WRITE=NOT_AUTHORIZED; LIVE=PROHIBITED; DeepSeek enabled (1000 calls/$20 unchanged); monthly cap OFF; AUTH-A not widened; no real broker orders; no fabricated operational evidence.
- No new business features, no unnecessary refactoring; reuse existing architecture/state machines.
- PR #8 stays OPEN/unmerged; push only to the existing PR branch `repair/r4-research-integrity-learning`; never merge.
- Evidence honesty: `DOCUMENTED / API_VERIFIED / UNVERIFIED / BLOCKED_ACCESS` and `BLOCKED_ENV / PENDING_FORWARD_WINDOW / PASS_WITH_SCOPE` labels; forward-run evidence stays `NOT_STARTED`/`PENDING` — simulation never substitutes.
- Cleanup/deployment/re-enable are OPERATOR-APPROVAL gated: prepare, verify preconditions, ask, never self-approve.
- Tests never write `C:\shutu` (session hash gate enforces); full pytest runs rewrite 3 committed M2 evidence logs (pid churn) — `git restore` them before committing (memory: `m2-evidence-logs-rewritten-by-tests`).
- Stage gates: no self-signed approvals; deployment and enablement await explicit user approval (§2, §8).
- Thresholds declared before execution, never lowered after failure.

## Verified Ground Truth (recon 2026-12-04, evidence for Task designs)

- Task `\ShutuDailyRun`: **Enabled**, Ready, next run **2026-12-05 06:30 EET (Saturday)**, action `pwsh.exe -File C:\shutu\runs\run_production.ps1`, never run (267011), InteractiveToken, StartWhenAvailable=true, P1DT6H, IgnoreNew. XML captured.
- Deployed wrapper `C:\shutu\runs\run_production.ps1` sha256 `0D687D09…` (OLD, weekend no-op deadlock); canonical repo copy sha256 `481168E6…` (has catch-up guard + `$CycleExit`, still has UtcNow-asof + unconditional COMPLETED).
- Latest merged base selected by the wrapper: `C:\shutu\data\merged\forward_20261201_run_20261202_213859` (window.end **2026-12-02**) → derived target **2026-12-03** (the §3 scenario). Bars are `PIT_ASSUMED_NEXT_OPEN`: `ts_available_utc` = next session 14:30Z (e.g. 12-02 bar available 12-03T14:30Z).
- `DailyWorkflow._cycle` resolves `session = last snapshot session ≤ asof_ET_date`, and **blocks** (`CALENDAR_COVERAGE_BLOCKED`, still exit 0) when `asof_ET_date > sessions[-1]` → with `asof=UtcNow` a catch-up run can never decide (the P0). A mid-series session IS decidable when `asof_ET_date ≤ sessions[-1]` (backfill supported natively).
- `InfoBundle.usable(asof)` keeps only `max(available_at, received_at) ≤ asof` → a bounded catch-up asof excludes late-fetched events (PIT-clean).
- Pending fills: `next_open_price(sym, decision_session)` = first bar strictly after that session; drain executes when `fill_session ≤ current session < ∞` and `decision_session < current session`; fill-once via `state.pending` removal + idempotent `processed_sessions`.
- `run_learning_daily.py`: NOT_DUE exits 0, prints verdict JSON, writes nothing. `run_learning_shadow.py` exits 0/2/5. `fetch_info_events.py` exits 3 on network failure; wrapper currently ignores its exit and passes `info\events.jsonl` unconditionally.
- AUTH-A gate (`update_session.resolve_update_authorization`): live requires env `CURRENT_DATA_AUTHORIZED=SIGNED` **AND** operator record scope exactly matching (continuous: SPY/QQQ, window ⊆ [2026-11-30, 2026-12-31], ≤1 trading day, per-day budget ≥ requested). Record `AUTH-A-CONTINUOUS-20261130` covers target 12-03.
- `degradation_daily.json` sha256 `DB7BB67D…` **== frozen evidence copy**; 3 entries: `2024-01-02` (synthetic, reason=null), `2024-09-17` (synthetic, pytest path), `2026-12-02` (legitimate). Top level mirrors the newest-written entry (writer: `daily_degradation.update_degradation_daily_state` — top-level = fresh entry + `updated_at=now`, entries newest-first, capped).
- `C:\shutu\runs\production\` is EMPTY (nightly never ran). Production cycle state `C:\shutu\state\daily_r4\` exists (`daily_state.json` + exec sqlite/audit).
- Cockpit discovery: `daily_cycle_YYYYMMDD_HHMMSS` (strict regex) + `<run>/summary.json`; acceptance evidence at `production/acceptance_evidence.json` — new layout MUST keep these anchors.
- LLM ledger tail: real spend recorded, cache hits working; ledger is credential-free JSONL.

## Review Focus (failure modes → owning tests)

1. **Lookahead in catch-up**: a backfilled decision must never admit post-target information (bars OR info events fetched later). → Task 2 tests: bounded asof + `received_at` exclusion + identical marks vs timely-run frame.
2. **Skipped decision / double fill after mid-run crash**: every session in `(last_processed, target]` gets exactly one cycle; every pending fills exactly once at its fill-session open; conservation holds or HALT latches. → Task 2 recovery tests + Task 5 fault-injection matrix.
3. **Masked failure**: an optional stage failing must yield PARTIAL (exit 7), a critical stage ABORTED (exit 6); NOT_DUE/PENDING are legal, never failures. → Task 5 status-matrix tests.
4. **Test→production writes via unresolved paths or subprocesses**: path-resolution failure must refuse (fail closed), ANY `C:\shutu` target refuses under pytest (not just exact-default equality). → Task 8 interlock tests incl. subprocess case.
5. **Stale wrapper / unauthorized enablement**: deployed copy must equal canonical (hash-checked at deployment), preflight must BLOCK on record-scope mismatch, scheduling stays disabled until operator approves. → Task 4 auth tests + Task 10 checklist; Task 0 disables now.

---

### Task 0: Scheduler safety — evidence + disable (§2)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-05_readiness_gate/README.md`
- Create: `artifacts/evidence/ops/2026-12-05_readiness_gate/task_definition_before_disable.xml`
- Create: `artifacts/evidence/ops/2026-12-05_readiness_gate/task_state_before_disable.json`, `task_state_after_disable.json`

**Interfaces:** Produces the evidence dir all later tasks append to (`2026-12-05_readiness_gate/`).

- [ ] Step 1: Capture pre-state: `schtasks /query /tn ShutuDailyRun /xml > …task_definition_before_disable.xml`; export `Get-ScheduledTask -TaskName ShutuDailyRun | Select State,TaskPath` + `Get-ScheduledTaskInfo` (NextRunTime, LastTaskResult) into `task_state_before_disable.json`.
- [ ] Step 2: Disable: `Disable-ScheduledTask -TaskName "ShutuDailyRun"` (definition retained; reversible). Confirm `State: Disabled` via fresh query → `task_state_after_disable.json`.
- [ ] Step 3: Refresh cockpit schedule snapshot (`cockpit/refresh.ps1`) so the dashboard shows Disabled honestly; note it in README.
- [ ] Step 4: Write README: what was disabled, when, why (missing formal AUTH-C approval + unresolved wrapper P0s per directive §2), exact re-enable path (`Enable-ScheduledTask`, gated on Task 10 approval), sha256 of the XML. Commit.
- [ ] Step 5: Re-query `schtasks /query /tn ShutuDailyRun /v` and confirm NextRunTime is cleared/State Disabled — record literal output in README.

### Task 1: Bounded decision-asof helper (§3) — extend `scripts/next_trading_day.py`

**Files:**
- Modify: `scripts/next_trading_day.py`
- Test: `tests/realops/test_next_trading_day.py` (new)

**Interfaces:**
- Produces: `next_trading_day.py --session <YYYY-MM-DD>` (optional; default = derived next session) emits JSON now including, alongside existing keys: `decision_asof_utc` (ISO instant), `availability_basis` (`"prev_bar_available_at"` | `"session_et_midnight"`), `target_session` (the session in question), `information_available_at` (== decision_asof_utc; the PIT bound). Helper function `bounded_decision_asof(bars_before_session: list[dt.datetime], session: dt.date, et_tz) -> dt.datetime` = `max(max(prev-bar ts_available_utc), ET-midnight-of-session)`; raises on naive inputs.
- Consumes: existing `VersionedMarketCalendar` + manifest window; `trading_lab.data.calendar.ET`.

- [ ] Step 1: Write failing tests: (a) EST session: prev bar available `T14:30Z` → asof `T14:30Z`; (b) DST/EDT session: prev bar available `13:30Z` → asof `13:30Z`; (c) first session ever (no prev bar) → ET midnight of session; (d) holiday skip: snapshot ends Wed, Thu=holiday → next_session=Fri and `--session Fri` works; (e) naive prev-bar availability refused (ValueError); (f) existing default output unchanged (regression: `last_session`/`next_session`/`supply_valid_until` keys intact).
- [ ] Step 2: Run `pytest tests/realops/test_next_trading_day.py -v` → FAIL (no `--session` flag / function missing).
- [ ] Step 3: Implement `bounded_decision_asof` + `--session` flag. ET-midnight via the repo's `ET` zone (no hardcoded 05:00Z). Availability instants come from the SNAPSHOT's recorded `ts_available_utc` (never re-derived — snapshot_source rule).
- [ ] Step 4: Run tests → PASS. Commit `feat(ops): bounded decision-asof derivation in next_trading_day (--session)`.

### Task 2: Python-level real-path scenario proofs (§3 six scenarios + §5 recovery semantics)

**Files:**
- Test: `tests/realops/test_production_catchup_scenarios.py` (new)
- Fixture helper: reuse existing snapshot-builder pattern from `tests/realops/test_learning_blend.py` (synthetic `collection_manifest.json` + `bars.jsonl`) — extract/import, don't duplicate.

**Interfaces:**
- Consumes: real `run_business_mvp.py --mode daily` (subprocess, `--llm` OFF → MOCK), real `scripts/next_trading_day.py`, real `merge_market_data.py`; all state/outputs under `tmp_path`.
- Produces: proof of the semantic model Task 4–6 rely on (assertions below are the contract).

- [ ] Step 1: Scenario tests (each asserts exact business facts, exit codes, and record fields):
  1. `test_normal_same_day_decides_on_target_session`: snapshot ends T; asof T21:20Z → session=T, decision PENDING, marks = T-1 closes (T bar NOT yet available — next-open rule), `pending_open=1`.
  2. `test_weekend_catchup_bounded_asof_matches_timely_frame`: snapshot ends 2026-12-02; run `next_trading_day` → 12-03; cycle at bounded asof (`12-03T14:30Z`) → session 12-03; an info event `available 12-04, received 12-05` is EXCLUDED (`info_status=NO_USABLE_EVENTS_AT_ASOF`); marks identical to a control run at 12-03T14:30Z produced "on time".
  3. `test_multi_day_missed_two_firings_no_skip`: runs at 12-05 then 12-06 (snapshot grows 12-03 then 12-04): first decides 12-03; second drains its pending at **12-04 open** then decides 12-04; exactly one fill per pending; `processed_sessions == {…,12-03,12-04}`.
  4. `test_merge_done_cycle_missing_backfills_session`: state has processed through 12-02, snapshot already ends 12-04 (merge succeeded, cycles crashed): single wrapper-equivalent invocation decides 12-03 (bounded asof, no re-collection) THEN 12-04; the 12-02 pending fills at 12-03 open in the 12-03 cycle; fill-log length grows by exactly 1.
  5. `test_data_not_published_is_honest_failure`: merge invoked with an update dir lacking the target's bars refuses (nonzero, gap disclosure) — no partial cycle record; retry after a second (simulated) update succeeds.
  6. `test_holiday_skipped_by_calendar`: calendar supply marks 12-25 a holiday; snapshot ends 12-24 → next session 12-26; bounded asof on 12-26 resolves session 12-26.
  7. `test_crash_replay_is_idempotent_fill_once`: re-run the same session+snapshot with the same state dir → `idempotent_replay=true`, fill count unchanged, conservation report clean; corrupting `exec.cash` → `DailyWorkflowHalt` latched (exit 4, never silent).
- [ ] Step 2: Run suite → all PASS (fix tests only if they encode the wrong expectation vs the verified semantics above; never weaken assertions to pass).
- [ ] Step 3: Commit `test(ops): offline real-path catch-up/recovery scenario proofs (§3/§5)`.

### Task 3: Offline wrapper test harness (fixture repo + recording python shim)

**Files:**
- Create: `tests/realops/production_wrapper/__init__.py`, `harness.py`
- Test: `tests/realops/production_wrapper/test_harness.py` (harness self-test)

**Interfaces:**
- Produces (used by Tasks 4–6):
  - `build_fixture_repo(tmp_path) -> Path`: minimal RepoRoot with `.venv` dir, `scripts/`, `configs/current_calendar.yaml`, `cockpit/generate.py` stub, and a **git init + 1 commit** (so `git rev-parse` works).
  - `ShimPython`: a `-Python` target (cmd shim → dispatcher py, stdlib only) that (a) appends every invocation `{script, argv}` to `invocations.jsonl`, (b) returns scripted `{stdout, exitcode}` per script+call-index from a test-provided `shim_config.json`, (c) exits 9 loudly on an unscripted script (no silent pass-through).
  - `run_wrapper(repo, args, shell) -> (exitcode, stdout, evidence_json)`: invokes the canonical `scripts/run_production.ps1` via `pwsh.exe` (fallback `powershell.exe`, both probed; `skipif` neither is available — so ubuntu CI skips, windows CI RUNS these, giving the wrapper dual-platform proof), with `-RepoRoot -DataRoot -StateDir -StateRoot -OutRoot -SecretsDir -LlmStateDir -Python` ALL pointed inside `tmp_path`. Asserts the subprocess wrote NOTHING outside `tmp_path` (walk-and-compare the fixture roots list).
  - Fixture secrets dir: benign `alpaca.env.ps1` / `deepseek.env.ps1` (set dummy env NAMES only), `provider_activation.yaml`, `continuous_data_authorization_record.json` with scope `{symbols:[SPY,QQQ], start:<fixture-epoch>, end:2999-01-01, budget:6, per_trading_day_budget:6}`, kind `continuous_trading_days`.
- Consumes: canonical wrapper's parameter surface (Task 4 locks it).

- [ ] Step 1: Implement harness + self-test: shim records argv & returns scripted output; fixture repo passes `-VerifyOnly` once the wrapper exists (self-test asserts no writes outside tmp).
- [ ] Step 2: Commit `test(ops): offline wrapper harness (fixture repo + recording shim)`.

### Task 4: Wrapper temporal semantics (§3) — catch-up asof + NO_OP/wait + auth preflight binding (§2)

**Files:**
- Modify: `scripts/run_production.ps1` (canonical)
- Modify: `scripts/next_trading_day.py` — none (Task 1 done)
- Test: `tests/realops/production_wrapper/test_wrapper_temporal.py` (new)

**Interfaces:**
- Wrapper params (locked): existing six + `-SecretsDir` (default `C:\shutu\secrets`), `-LlmStateDir` (default `C:\shutu\state\llm`), `-Python` (default `Join-Path $RepoRoot ".venv\Scripts\python.exe"`). Secrets dot-sourcing + activation + AUTH record all resolve under `-SecretsDir`.
- Auth preflight (before the update stage; also part of `-VerifyOnly` checks): parse the record VALUE-BLIND (only `authorization_ref`, `kind`, scope dates/symbols/budgets — never key material, never echoed), require `kind=continuous_trading_days`, `SPY,QQQ ⊆ scope.symbols`, `scope.start ≤ Target ≤ scope.end`, `per_trading_day_budget ≥ 6`; on any miss: evidence `BLOCKED`, reason code, **exit 5**, and `$env:CURRENT_DATA_AUTHORIZED` is set ONLY after this passes. `authorization_ref` recorded in evidence.
- Time contract per run (evidence fields, exact names): `run_mode` ∈ `NORMAL|CATCHUP|NO_OP`; `target_session`; `execution_started_at` (real UtcNow at process start); `decision_asof` (NORMAL: UtcNow at cycle time; CATCHUP: helper's `decision_asof_utc`); `information_available_at` (== decision_asof); `market_data_cutoff` (read from cycle summary `data.data_cut_utc`); `pending_execution_session` (read from cycle summary when decision PENDING: first snapshot session > decision session, else null).
- Catch-up decision loop: after update+merge, iterate sessions `S` from the snapshot's `session_dates` with `S > max(state processed_sessions)` and `S ≤ Target`, oldest first; cycle each at `bounded_decision_asof(S)`; per-session outputs under `<run>/sessions/<S>/`. One DATA collection per run (target only — AUTH-A pacing unchanged). Decision session = Target on NORMAL runs (single cycle, as today).

- [ ] Step 1: Write failing wrapper tests (harness): (a) future target → exit 0, `run_mode=NO_OP`, zero python invocations beyond the two derivations; (b) past target (Sat-fires-for-Wed shape): shim scripts `update` success → asserts shim saw `--start/--end == Target`, cycle invoked with `--asof == <helper's bounded instant for Target>`; `run_mode=CATCHUP`; (c) merge-done-cycle-missing shape: two cycle invocations (12-03 then 12-04) in one run, each with its own bounded asof; (d) auth record scope NOT covering Target → exit 5, `status=BLOCKED`, env var NOT set (shim asserts it never saw live transport), reason code present; (e) record valid → shim saw the run proceed, `authorization_ref` in evidence; (f) `-VerifyOnly` extended: record-scope check included, still no network (shim scripts exist but VerifyOnly never calls them), exit codes 0/5 only.
- [ ] Step 2: Run → FAIL (wrapper lacks params/loop/preflight).
- [ ] Step 3: Implement. Keep the existing future-only no-op (`-lt $Target`) and `$targetCloseUtc` wait (string contracts in `test_scheduler_contract.py` stay green); keep exit-6 ABORTED for update/merge/cycle critical failures.
- [ ] Step 4: Run new tests + `test_scheduler_contract.py` → PASS. Commit `feat(ops): wrapper catch-up decision-asof binding + value-blind AUTH-A preflight`.

### Task 5: Wrapper business success semantics + per-cycle evidence (§4, §5)

**Files:**
- Modify: `scripts/run_production.ps1`
- Test: `tests/realops/production_wrapper/test_wrapper_semantics.py` (new)

**Interfaces (status contract — exact):**
- Stage registry: CRITICAL = `update`, `merge`, `daily_cycle` (every session's cycle); OPTIONAL = `fetch_info`, `shadow_accounts`, `learning_trigger`, `learning_blend_shadow`, `idempotent_replay`, `cockpit_refresh`.
- Run status ∈ `COMPLETED|PARTIAL|ABORTED|BLOCKED|NO_OP`; exit codes: COMPLETED/NO_OP=0, PARTIAL=7, BLOCKED=5, ABORTED=6. Rules: any CRITICAL failure → ABORTED(6); ≥1 OPTIONAL failure (or replay mismatch: exit≠0 OR `idempotent_replay!=true`) → PARTIAL(7); all invoked stages exit 0 → COMPLETED(0).
- Learning verdict parsed from `run_learning_daily` stdout JSON (`verdict` field): `NOT_DUE` → stage OK with `legal_no_op=true`; never a failure.
- `fetch_info` fallback ladder: exit 0 → use fresh file; exit≠0 + prior `info\events.jsonl` exists → reuse + `info_status=STALE_REUSED_DISCLOSED` + PARTIAL; exit≠0 + no prior → omit `--info-file` + `info_status=NONE` + PARTIAL.
- Evidence: per-stamp `runs/production/evidence/acceptance_evidence_<Stamp>.json`, REWRITTEN after every stage (crash leaves the last completed stage's statuses); compat copy to `runs/production/acceptance_evidence.json`; `<run-dir>/summary.json` = target session's summary (discovery anchor preserved). Fields: status, exit_code, run_mode, target_session, execution_started_at, decision_asof, information_available_at, market_data_cutoff, pending_execution_session, sessions_decided[], stages{} (per-stage: exit, optional?, summary/log paths), business_result{} (from target summary.json: `cycle_id`, `action`, `decision_status`, `session_date`, `pending_open`), authorization_ref, production_git_sha, info_status.
- Stage stdout/stderr → `<run-dir>/logs/<stage>.log` (append per session for cycles).

- [ ] Step 1: Failing tests (each forces one stage nonzero via shim and asserts status/exit/evidence): update-fail→ABORTED 6; merge-fail→ABORTED 6; cycle-fail→ABORTED 6; fetch_info-fail→PARTIAL 7 with each fallback branch; shadow-fail / learning-fail / blend-fail / cockpit-fail → PARTIAL 7; replay-mismatch (`idempotent_replay:false`) → PARTIAL 7; all-green → COMPLETED 0 with full evidence field set + `business_result` read from real summary.json the shim emits; NOT_DUE stdout → COMPLETED (legal no-op recorded); per-stamp file exists AND compat copy exists; incremental rewrite (delete evidence mid-run via a scripted stage → post-crash file ends at the crash stage).
- [ ] Step 2: Run → FAIL. Step 3: Implement. Step 4: Run all wrapper suites → PASS. Commit `feat(ops): wrapper stage status contract + per-cycle evidence (COMPLETED/PARTIAL/ABORTED/BLOCKED/NO_OP)`.

### Task 6: Wrapper fault-injection recovery matrix (§5 six interruption points)

**Files:**
- Test: `tests/realops/production_wrapper/test_wrapper_recovery.py` (new)

**Interfaces:** Consumes harness + Task 4/5 wrapper. Each scenario = run once with a shim failure injected at point k, then run again clean, assert the invariants on REAL state dirs (fixture) — no code changes expected beyond what Tasks 4/5 already implement (if a scenario fails, fix the wrapper, not the test).

- [ ] Step 1: Six scenarios (interrupt AFTER: update / merge / decision-cycle / shadow / learning-state-write / before evidence): each re-run asserts — target session not skipped (evidence `sessions_decided` covers it), no repeated business (processed sessions stable, fill count grows by exactly the pending drains due), `daily_state.json` conservation clean or HALT-latched with exit 4+BLOCKED evidence, AUTH-A requests only where a session's data was actually missing (shim invocation log), and per-stamp evidence never overwrites a previous stamp's file.
- [ ] Step 2: Run matrix → PASS. Commit `test(ops): cross-stage crash-recovery matrix (§5)`.

### Task 7: Polluted-ledger cleanup PLAN (§6) — prepare only, execution approval-gated

**Files:**
- Create: `scripts/maintenance/cleanup_degradation_pollution_2026_12_05.py`
- Create: `artifacts/evidence/ops/2026-12-05_readiness_gate/cleanup_plan.md`

**Interfaces:**
- Script behavior (DEFAULT dry-run; prints the exact planned rewrite): (1) read `C:\shutu\state\learning\degradation_daily.json`; (2) HARD precondition: sha256 == `DB7BB67D2C9C940B1F9BAF31D79D103E4FD25F8044E641BD9E51BC0055C1DFA2` AND exactly the 3 known entries with exact identity keys (`2024-01-02`, version=null, stream_last_session=null / `2024-09-17`, … / `2026-12-02`, …) — ANY mismatch → STOP, print diff, exit 2; (3) plan: drop the two synthetic entries, keep `2026-12-02` verbatim, top-level mirror = the kept entry's fields (writer semantics per `daily_degradation.update_degradation_daily_state`) with `updated_at` = cleanup instant; (4) `--execute` additionally requires `--approval-note <path>` (operator-signed file that does NOT exist yet → cannot run today), writes backup `degradation_daily.pre_cleanup_<ts>.json`, atomic `os.replace`, then re-reads + re-hashes; (5) emits before/after sha256 + unified diff + approval reference into the evidence dir.
- Plan doc: scope (2 records only), identity evidence (the frozen sha match + entry contents), non-goals (LLM cost ledger, AUTH-A ledger, order ledgers untouched), post-cleanup re-verification steps (run degradation/challenger state readers; challenger.json absence confirmed — no forward challenger state exists to corrupt), rollback (restore backup), approval basis line.

- [ ] Step 1: Write script + dry-run against a COPY of the production file placed in tmp (real file untouched) → plan output matches §6 requirements exactly.
- [ ] Step 2: Write cleanup_plan.md. Commit `feat(ops): approval-gated cleanup plan for 2 synthetic degradation entries (§6)`.

### Task 8: Test-isolation hardening (§7)

**Files:**
- Modify: `src/trading_lab/strategy_learning/runtime_isolation.py`
- Modify: `tests/conftest.py` (active-production check)
- Test: `tests/realops/test_production_isolation.py` (extend; keep existing 13 green)

**Interfaces:**
- `refuse_production_write_under_pytest` v2: (a) resolve failure / OSError → **raise** the refusal error (fail closed — currently silently passes); (b) under pytest refuse when the resolved target is the default path OR anywhere under the production root prefix (`Path(default_path).anchor + known root` — use the resolved default's top-level production root); outside pytest: unchanged no-op.
- conftest `production_state_guard`: before snapshotting, detect an ACTIVE nightly run (any mtime under `C:\shutu\runs\production` within the last 30 min or `daily_state.json` mtime < 10 min) → `pytest.exit(…, "production run active — tests prohibited now (§7)")` returncode 3.

- [ ] Step 1: Failing tests: (a) resolve failure (nonexistent-drive path / broken symlink) under pytest raises; (b) non-default path under the production root (e.g. `<root>\state\learning\variant.json`) refuses; (c) subprocess: spawn `python -c` child (inherits `PYTEST_CURRENT_TEST`) that calls a writer with a production path → child exits nonzero with the interlock message; (d) tmp_path targets still allowed (no false positive); (e) active-run guard triggers only with a fresh mtime fixture (inject via tmp monkeypatch of the checked root — never touch real `C:\shutu`).
- [ ] Step 2: Implement; run FULL `tests/realops/` + `tests/` touched suites → PASS. Commit `feat(security): fail-closed production-write interlock (resolution failure + root-prefix) + active-run test ban`.

### Task 9: Regression, evidence audit, PR #8 update (§9)

**Files:** no new code (fixes only if regression finds them).

- [ ] Step 1: Full `pytest tests/` (background, exit-code-trusted per memory `pytest-windows-redirect-summary-quirk`). Restore any pid-churned M2 evidence logs (`git status` → `git restore` the 3 known paths) before staging.
- [ ] Step 2: Evidence credential audit: grep the diff + `artifacts/evidence/` for secret-shaped strings (APCA/DEEPSEEK key prefixes, `api_key`, token values) — value-blind policy: only NAMES may appear. Machine-local absolutes (`C:\Users\jabin`) disclosed already in evidence are acceptable; anything NOT previously disclosed gets reviewed before push.
- [ ] Step 3: Sweep temp/probe leftovers (no stray probe scripts/scratch files in `git status`).
- [ ] Step 4: Commit remaining changes; push to the PR branch; `gh pr view 8` → confirm ubuntu+windows CI green; update PR #8 body with the readiness-gate summary + evidence links (no merge).
- [ ] Step 5: Regenerate cockpit (`cockpit/refresh.ps1` + `generate.py`) post-disable and post-wrapper-change; real-browser dark/light screenshots into the evidence dir (§8 COCKPIT_UI_GATE input).

### Task 10: Deployment readiness checks + final gate matrix (§8, §11) — deploy stays approval-gated

**Files:**
- Create: `artifacts/evidence/ops/2026-12-05_readiness_gate/ACCEPTANCE_REPORT.md`

- [ ] Step 1: Record checks: task XML RepoRoot consistency (task runs `C:\shutu\runs\run_production.ps1`; canonical defaults `-RepoRoot` to THIS worktree — stated), worktree git SHA ↔ evidence SHA identity, `.venv\Scripts\python.exe` exists + version, `pwsh.exe` resolves and its real path recorded (Store alias noted per memory), credential checks value-blind only (env NAMES in preflight output), AUTH-C formal approval still ABSENT (repo) → gate PENDING.
- [ ] Step 2: Run the CANONICAL repo wrapper `-VerifyOnly` (no network — shimless real python, VerifyOnly path only does existence checks + derivation) → capture exit code + full output into evidence. Confirm zero writes under `C:\shutu` (hash spot-check the touched paths).
- [ ] Step 3: Deployment package: exact backup+deploy+hash commands (`Copy-Item` after hashing both sides), the operator's own `-VerifyOnly` command, and the re-enable command — all listed in ACCEPTANCE_REPORT as PENDING APPROVAL steps (not executed).
- [ ] Step 4: Write ACCEPTANCE_REPORT.md with the §11 matrix (values per below), code acceptance vs operational acceptance separated. Present the three approval decisions (cleanup execution / wrapper deployment / re-enable + AUTH-C formal receipt) to the operator. Stop.

**Matrix rules for the report (declared NOW, not lowered later):** `TEST_PRODUCTION_ISOLATION_GATE` = PASS only if full suite green + hash gate green; `PRODUCTION_STATE_INTEGRITY_GATE` = PENDING_USER_CLEANUP_APPROVAL (unchanged until approved+executed+re-verified); `AUTH_C_FORMAL_APPROVAL` = PENDING (missing repo record); `TEMPORAL_INTEGRITY_GATE`/`CATCHUP_GATE`/`BUSINESS_SUCCESS_SEMANTICS_GATE`/`CRASH_RECOVERY_GATE` = PASS only with the Task 2/4/5/6 suites green; `SCHEDULER_PREFLIGHT_GATE` = PASS with `-VerifyOnly` exit 0 + BLOCKED-contract proven; `DEPLOYMENT_GATE` = PENDING approval (deployed hash ≠ canonical until approved); `COCKPIT_UI_GATE` = PASS with fresh dual-theme screenshots; `REGRESSION_GATE`/`CI_GATE` = PASS on green full run/dual CI; `PR8_STATUS` = OPEN+UPDATED; `CODE_MERGE_GATE` = USER_PENDING; `AUTONOMOUS_OPERATION_VERIFIED`/`LEARNING_BLEND_FORWARD_STATUS`/`CHAMPION_CHALLENGER_FORWARD_STATUS` = NOT_STARTED (require real forward runs — never simulated).
