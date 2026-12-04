# R5–R7 Final Release & Operational Freeze — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the final limited-scope release gate for PR #8: re-verify the accepted SHA chain, fix exactly the four registered operational-safety findings (M6 credential isolation, M7 publication-wait test/ops mutex, M9 operational version freeze, D shadow-recovery gap), run regression + CI, and deliver the final matrix + MERGE_READY verdict. Stop at the merge gate.

**Architecture:** Reuse the existing chain unchanged (`run_production.ps1` → derivation/auth/stages → evidence). Three wrapper-level mechanisms are added: a heartbeat run-lock file covering the full operational lifecycle (M7), a fail-closed test-context refusal before any secret is sourced (M6), and a frozen-repo gate (`-ExpectedRepoSha` + clean-worktree check, script-relative `-RepoRoot` default) so formal scheduling runs from a detached git worktree instead of the dev worktree (M9). The shadow/learning_blend stage loops learn cross-run recovery: each book independently backfills sessions the MAIN account decided but the book lacks (D), relying on `DailyWorkflow.apply_decision` per-session idempotence.

**Tech Stack:** PowerShell 7/5.1 (wrapper), Python 3.11 + pytest, Windows Task Scheduler, git worktree. No new dependencies, no new deployment platform.

**Spec:** operator directive "R5–R7 Final Release & Operational Freeze" (§1–§9, pasted 2026-12-04) + `docs/plans/R5-R7_master_plan.md` + AGENTS.md discipline.

## Global Constraints

- Scope is CLOSED: no R8, no new features, no unrelated refactoring, other registered minors stay registered (spec §1, §4).
- HOLDOUT=SEALED; PAPER_WRITE=NOT_AUTHORIZED; LIVE=PROHIBITED; DeepSeek 1000 calls/$20 unchanged, monthly cap OFF; AUTH-A scope unchanged (spec §8).
- No self-signed approvals: merge (AUTH-CODE), deployment re-execution, AUTH-C, and enablement are operator steps; scheduler stays Disabled this round (spec §4–§5).
- Tests never write `C:\shutu` (session hash gate); tests must never LOAD production credentials, even offline (spec §3.A).
- Forward evidence stays `NOT_STARTED` until a real scheduled firing; simulation never substitutes (spec §6). Historical backfill never masquerades as real-time decisions (spec §3.D).
- Stale acceptance SHAs are forbidden: FINAL_CODE_SHA = the post-fix head that CI verifies (spec §2).
- Thresholds declared before execution, never lowered after failure.
- Full pytest runs rewrite 3 committed M2 evidence logs (pid churn) — `git restore` them before committing. Trust exit codes for pytest on Windows (redirected logs lose the summary tail).

## Verified Ground Truth (recon 2026-12-04, all read-only)

- PR #8: OPEN / MERGEABLE / CLEAN, head `88642952bb1efcf6e03610c0d2f302e8dd162155` == CI run 47393240331 headSha == local HEAD (success, both platforms). Commit `8864295` vs `e7ff240` touches ONLY `artifacts/evidence/ops/2026-12-05_readiness_gate/` (7 files) — docs/evidence-only, confirmed.
- Deployed wrapper `C:\shutu\runs\run_production.ps1` sha256 `881AC921…` == canonical @ e7ff240/8864295 (commit touched no code). Scheduler `\ShutuDailyRun` Disabled per committed before/after evidence — re-verify live in Task 6.
- Wrapper defaults: `-RepoRoot` hardcoded to THIS dev worktree (`scripts/run_production.ps1:50`) — the M9 defect; secrets dot-sourced unconditionally at line 67 (`$SecretsDir` default `C:\shutu\secrets`) — the M6 surface; publication wait `scripts/run_production.ps1:306-309` touches zero files for hours — the M7 blind spot (`production_run_active` checks mtimes only, 30 min/10 min windows, `tests/helpers_production_guard.py`).
- Real production state (read-only): main `C:\shutu\state\daily_r4\daily_state.json` processed_sessions = `[2026-12-01, 2026-12-02]` + 1 PENDING; fixed shadows (B1_buy_hold_50_50, core_satellite_70_30, vol_target_10) each processed `[2026-12-01, 2026-12-02]`; `learning_blend` processed `[]`. Shadow book state shape: `<StateRoot>\shadow\<book>\daily_state.json` with `processed_sessions: [...]`.
- Wrapper shadow loops iterate ONLY `$S.sessions_decided` (current run) — a session decided by main in run N whose shadow stage failed/crashed is never retried in run N+1 (the book skips it forever). Existing evidence covers within-run multi-session shadow follow (`test_shadow_books_follow_every_backfilled_session`) and six interruption points (`test_wrapper_recovery.py`) — but NOT "main already processed, shadow missed" (Point-3 test uses a shim that never persists main state, so the re-run re-decides and shadows follow).
- `DailyWorkflow.apply_decision` is idempotent per session (fill-once, `processed_sessions` idempotent replay) — over-invoking a book for a session it already has is a harmless replay.
- Harness always passes all seven root params (`run_sandboxed`, `tests/realops/production_wrapper/fixtures.py:151-160`); the scheduler contract suite pins wrapper code by TEXT (`tests/realops/test_scheduler_contract.py`); cockpit fixtures pin `task_to_run` as fixture DATA only (`test_cockpit.py:352`).
- The wrapper's cockpit stage writes into the REPO (`--out RepoRoot\cockpit\index.html`, line 566-567) and `cockpit/refresh.ps1` writes snapshot+html into the repo — a frozen worktree would go DIRTY on first run, defeating the M9 gate; generated-artifact output must move to the ops state tree.

## Review Focus (failure modes → owning tests)

1. **Secrets loaded in a test-spawned wrapper** (default `-SecretsDir` dot-sources real keys before any check): pinned by the test-context refusal firing BEFORE the dot-source line (text-position contract + behavioral test with a production-shaped secrets path, shim log empty).
2. **Tests starting during the publication wait** (no file activity for hours): pinned by the fresh-lock check in `production_run_active` (stale lock → allowed; fresh lock → refused with reason).
3. **Freeze gate self-defeat or bypass**: pinned by dirty-worktree → BLOCKED, sha mismatch → BLOCKED, clean detached repo at expected sha → proceeds; cockpit/refresh outputs land OUTSIDE the frozen repo (text + behavioral pins).
4. **Shadow book permanently skipping a main-decided session**: pinned by the cross-run recovery test (main processed 12-01..12-03, blend book empty → blend invoked for each missed session at its bounded frame; caught-up books → target session only).
5. **Over-recovery rewriting forward evidence**: recovery candidates are bounded by the MAIN account's processed_sessions (real forward decisions) ∪ current-run decisions — never the snapshot's full history; asserted in the recovery control test.

---

### Task 1: M7 — run-lock covering the full operational lifecycle

**Files:**
- Modify: `scripts/run_production.ps1`
- Modify: `tests/helpers_production_guard.py`
- Test: `tests/realops/test_production_isolation.py` (guard tests)
- Test: `tests/realops/production_wrapper/test_wrapper_semantics.py` (lock artifact)
- Test: `tests/realops/test_scheduler_contract.py` (wait-loop heartbeat text pin)

**Interfaces:**
- Wrapper produces: `<OutRoot>\active_run.lock` — JSON `{"pid": int, "host": str, "started_utc": iso, "heartbeat_utc": iso}`; created once after the `-VerifyOnly` branch (before the auth gate), refreshed in `Touch-RunLock` called from: creation site, top of each publication-wait iteration, `Add-Stage`, `Write-Evidence`. NEVER deleted (staleness is the lifecycle; documented in header).
- Guard consumes: `production_run_active(root)` gains a lock check — `<root>\runs\production\active_run.lock` mtime newer than `_RUN_OUTPUT_FRESH_SECONDS` (30 min, existing constant) → `(True, "active run lock ... Ns old")`. Existing mtime checks unchanged.

- [ ] Step 1: Failing guard tests in `tests/realops/test_production_isolation.py`: build a fake production root under `tmp_path` (`runs/production/` + `state/daily_r4/`); (a) fresh lock (mtime now) → `production_run_active` returns `(True, ...)` with reason containing "active run lock"; (b) stale lock (`set mtime 31 min ago`), no other files → `(False, "")`; (c) no lock + no fresh files → `(False, "")` (unchanged). Run → FAIL (no lock check yet).
- [ ] Step 2: Failing wrapper test in `test_wrapper_semantics.py` (all-green scenario): after the run, `<OutRoot>/active_run.lock` exists, parses as JSON, has non-empty `pid`/`started_utc`/`heartbeat_utc`, `heartbeat_utc >= started_utc`. Run → FAIL.
- [ ] Step 3: Implement `Touch-RunLock` + call sites in the wrapper (creation after the VerifyOnly branch; wait-loop top; Add-Stage; Write-Evidence). Header comment documents: lock is never deleted, staleness (>30 min) means idle, IgnoreNew covers task-vs-task, the lock covers ops-vs-tests.
- [ ] Step 4: Implement the lock check in `production_run_active` (OSError on stat → skip like existing checks).
- [ ] Step 5: Text contract in `test_scheduler_contract.py`: the publication-wait `while` loop body contains `Touch-RunLock` (extract the region between the `while ((UtcNow).Date -eq $Target` line and the loop's closing brace, assert membership) — the wait phase cannot be exercised live (900 s real sleep), so the heartbeat is pinned by code contract.
- [ ] Step 6: Run `pytest tests/realops/test_production_isolation.py tests/realops/production_wrapper/test_wrapper_semantics.py tests/realops/test_scheduler_contract.py -v` → PASS. Commit `feat(ops): run-lock lifecycle mutex + fresh-lock active-run detection (M7)`.

### Task 2: M6 — fail-closed test-context refusal before any secret is sourced

**Files:**
- Modify: `scripts/run_production.ps1` (guard block BEFORE line 67's dot-source)
- Modify: `tests/realops/production_wrapper/harness.py` (`run_wrapper` arg guard)
- Test: `tests/realops/production_wrapper/test_secret_isolation.py` (new)

**Interfaces:**
- Wrapper: immediately after `$ErrorActionPreference` (before any dot-source), if `$env:PYTEST_CURRENT_TEST` is set AND (any of `-SecretsDir/-DataRoot/-StateDir/-StateRoot/-OutRoot/-LlmStateDir` is case-insensitively under `C:\shutu` OR `-SecretsDir` was left at its default) → `Write-Error` with reason `TEST_CONTEXT_WITH_PRODUCTION_PATHS` and `exit 5` — before `alpaca.env.ps1` is sourced. Fixture-rooted runs (all roots in tmp) are unaffected.
- Harness: `run_wrapper` raises `AssertionError` before spawning if any of the seven root-flag values is under `C:\shutu` (defense in depth; RepoRoot included), with an explicit `allow_production_shaped=True` kwarg reserved for the M6 refusal-proof test (it must reach the wrapper to prove the wrapper's own guard).

- [ ] Step 1: Failing behavioral test (hermetic in BOTH phases — never loads the real secrets file, never writes production): `run_sandboxed`-style invocation with ALL roots in tmp EXCEPT `-SecretsDir "C:\shutu\secrets_no_test_access"` (a production-shaped path that does not exist) and an unscripted shim. Post-fix assertions: exit 5, output contains `TEST_CONTEXT_WITH_PRODUCTION_PATHS`, shim invocation log EMPTY (guard fired before derivation). Pre-fix the wrapper instead fails later with an auth/derivation refusal and a non-empty shim log → RED. Name: `test_wrapper_refuses_production_roots_under_pytest`.
- [ ] Step 2: Failing harness test: `pytest.raises(AssertionError)` when calling `run_wrapper` with `-SecretsDir C:\shutu\secrets`. Name: `test_harness_refuses_production_root_args`.
- [ ] Step 3: Failing text-position contract (in the new file, reading the canonical script): the `PYTEST_CURRENT_TEST` guard block appears BEFORE the first `. (Join-Path $SecretsDir` dot-source line — pins the unset/default `-SecretsDir` case, which must never be exercised live. Name: `test_secret_guard_precedes_secret_sourcing`.
- [ ] Step 4: Run the new file → RED (guard missing). Implement both guards. Run → GREEN, plus full `tests/realops/production_wrapper/` suite → PASS (fixtures unaffected). Commit `feat(security): fail-closed test-context refusal before secret sourcing (M6)`.

### Task 3: M9 — operational version freeze (detached worktree + ExpectedRepoSha gate)

**Files:**
- Modify: `scripts/run_production.ps1` (script-relative `-RepoRoot` default; `-ExpectedRepoSha` param; freeze gate; cockpit `--out` to `$StateRoot`)
- Modify: `cockpit/refresh.ps1` (generated artifacts default to the ops state tree; repo copy only on explicit `-RepoCopy`)
- Modify: `tests/realops/test_scheduler_contract.py` (deployment-shape contract)
- Modify: `artifacts/evidence/ops/2026-12-05_readiness_gate/AUTH_C_ENABLEMENT_PACKAGE.md` (freeze deployment section, `<MAIN_HEAD_SHA>` placeholders, AUTH-C form gains full hashes/code version/scope/time limits/stop conditions)
- Test: `tests/realops/production_wrapper/test_freeze_gate.py` (new)

**Interfaces:**
- Wrapper params: `-RepoRoot` default `""` → resolved to `Split-Path -Parent $PSScriptRoot` when empty (the frozen worktree runs its own copy; the hardcoded dev-worktree absolute path is removed). New `-ExpectedRepoSha` (default `""`).
- Freeze gate (only when `-ExpectedRepoSha` set; runs before the auth gate, after lock creation): `git -C $RepoRoot rev-parse --short HEAD` must equal `$ExpectedRepoSha` (case-insensitive) else `REPO_SHA_MISMATCH`; `git -C $RepoRoot status --porcelain` must be empty else `REPO_WORKTREE_DIRTY`. Production path: `Add-Stage "freeze_check"` + BLOCKED exit 5 + evidence. VerifyOnly: preflight lines `repo_sha_match` / `repo_worktree_clean`, exit 5 on miss.
- Cockpit stage + `refresh.ps1` write generated artifacts to `<StateRoot>\cockpit\` by default (the frozen worktree must stay clean); `refresh.ps1 -RepoCopy` additionally updates the in-repo copies for dev evidence commits. Committed `cockpit/schedule_snapshot.json` stays the CI-readable evidence cache (tests keep reading the repo copy).
- Enablement package: freeze deployment = `git worktree add --detach C:\shutu\ops_repo <MERGED_MAIN_SHA>`; task action becomes `pwsh.exe -File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha <SHA> -Python <venv python>`; wrapper/repo/venv-digest hashes recorded in the AUTH-C form; old `C:\shutu\runs\run_production.ps1` retired (backup kept). No new platform: git worktree + existing Task Scheduler.

- [ ] Step 1: Failing tests in `test_freeze_gate.py` (harness; fixture repo is a normal git repo): (a) `-ExpectedRepoSha <fixture head>` + clean repo → exit 0 path proceeds, evidence has `freeze_check` exit 0 (use a full NO_OP scenario for speed — future target, freeze gate still runs); (b) wrong sha → exit 5, stage reason `REPO_SHA_MISMATCH`; (c) untracked file created in fixture repo → exit 5, `REPO_WORKTREE_DIRTY`; (d) `-VerifyOnly -ExpectedRepoSha` mismatch → exit 5 with `repo_sha_match = False` line. Run → FAIL (unknown parameter / no gate).
- [ ] Step 2: Failing text contracts in `test_scheduler_contract.py`: replace `test_canonical_copy_documents_deployment_target` with pins for the NEW deployment shape — no `C:\dev-projects` literal in code, `Split-Path -Parent $PSScriptRoot` default present, `ExpectedRepoSha` gate present, cockpit `--out` bound to `$StateRoot`. Run → FAIL.
- [ ] Step 3: Implement wrapper changes (default, param, gate, cockpit `--out`). Update any `test_wrapper_semantics.py`/`test_wrapper_temporal.py` assertion that pinned the old cockpit `--out` path (check first; only the path literal may change, never weaken stage-contract assertions).
- [ ] Step 4: Update `cockpit/refresh.ps1` (StateRoot default + `-RepoCopy` switch); keep `schedule_snapshot.json` structure fields intact.
- [ ] Step 5: Run `pytest tests/realops/production_wrapper/ tests/realops/test_scheduler_contract.py tests/realops/test_cockpit.py -v` → PASS. Commit `feat(ops): frozen-worktree release gate — script-relative RepoRoot, ExpectedRepoSha, clean-tree check (M9)`.
- [ ] Step 6: Rewrite the freeze section of `AUTH_C_ENABLEMENT_PACKAGE.md` (placeholders, operator commands, AUTH-C form fields per spec §5: complete hashes, code version, run scope, time limit, stop conditions; rollback = Disable + restore old action). Commit `docs(ops): freeze-deployment section in AUTH-C enablement package (M9)`.

### Task 4: D — shadow/learning_blend cross-run recovery of missed sessions

**Files:**
- Modify: `scripts/run_production.ps1` (session lists for the two shadow stages; evidence fields)
- Test: `tests/realops/production_wrapper/test_wrapper_recovery.py` (extend)

**Interfaces:**
- Wrapper (before the fixed-shadow stage): read the MAIN processed list from `<StateDir>\daily_state.json` (`processed_sessions`, full list — the max-only read at lines 405-416 stays for the cycle loop). Candidates = (`mainProcessed` ∪ `sessions_decided`) ∩ `allSessions`, `S ≤ Target`, oldest first. Per stage, invoke for the sessions that stage's books lack:
  - fixed shadows: book floor = union of `processed_sessions` over `<StateRoot>\shadow\*\daily_state.json`; needed = candidates ∉ union.
  - learning_blend: floor = `<StateRoot>\shadow\learning_blend\daily_state.json` processed list; needed = candidates ∉ floor.
  - Missing state file(s) → that book needs ALL candidates (fresh book catches up to the main account's real forward decisions — bounded by mainProcessed, never the snapshot's full history).
  - Bounded asof for candidates not already in `sessionAsof`: derive via `next_trading_day.py --session` (same call as the cycle loop; abort on failure with the existing `BOUNDED_ASOF_FAILED` contract).
  - NORMAL-mode target session keeps its real-clock asof (unchanged).
- Evidence: new fields `shadow_sessions` (list invoked for fixed shadows) and `learning_blend_sessions` (list invoked for blend).
- Correctness anchor: `DailyWorkflow.apply_decision` is idempotent per session — a book that already has a candidate is never re-invoked (floor filter), and an over-inclusion would still be a harmless replay.

- [ ] Step 1: Failing tests in `test_wrapper_recovery.py`:
  (a) `test_shadow_books_recover_sessions_main_processed_without_them` — main state processed `[12-01, 12-02, 12-03]` (fixture `daily_state.json`), NO shadow book dirs; target 12-04, sessions `[12-01..12-04]`, bounded asofs scripted per session; expect `run_shadow_accounts.py` invoked for 12-01, 12-02, 12-03, 12-04 and `run_learning_shadow.py` likewise; evidence `shadow_sessions`/`learning_blend_sessions` carry the lists; recovered sessions use their BOUNDED asofs (assert `--asof` argv values).
  (b) `test_caught_up_books_invoke_target_session_only` — book dirs with processed `[12-01..12-03]` (`B1_buy_hold_50_50` shape: one dir per book under `state/shadow/` + `learning_blend/`), main processed through 12-03 → both stages invoked for 12-04 only.
  (c) partial: fixed shadows processed through 12-03 but blend empty → blend recovers, shadows don't.
  Run → FAIL (today the loops iterate `sessions_decided` only: (a) yields 12-04-only invocations).
- [ ] Step 2: Implement the wrapper changes (book-floor readers + needed-session computation + per-session invocation loops replacing the `foreach ($sIso in @($S.sessions_decided))` bodies; evidence fields).
- [ ] Step 3: Run `pytest tests/realops/production_wrapper/test_wrapper_recovery.py tests/realops/production_wrapper/test_wrapper_temporal.py tests/realops/production_wrapper/test_wrapper_semantics.py -v` → PASS. Existing within-run follow test (`test_shadow_books_follow_every_backfilled_session`) must stay green unchanged.
- [ ] Step 4: Cite (do not re-develop) the existing real-path evidence in the report: real shadow application per session at bounded frames is proven by the 12-01/12-02 production shadow state (`state/shadow/*/daily_state.json`) + `test_shadow_books_follow_every_backfilled_session` + recovery matrix. Commit `fix(ops): shadow/blend books independently recover main-decided missed sessions (D)`.

### Task 5: HISTORICAL_FORWARD_SEPARATION — read-only audit + citations

**Files:**
- No code. Findings go into the final `ACCEPTANCE_REPORT.md` section (Task 6).

- [ ] Step 1: Verify the forward path: the wrapper/cockpit forward discovery reads ONLY `C:\shutu\runs\production\daily_cycle_*` + `state/daily_r4` (grep `cockpit/generate.py` + wrapper); historical research artifacts live under repo `artifacts/evidence/M3*/` + `data/merged/research_window_*` and are never read by the wrapper chain (grep the wrapper's `$base` resolution: `merged\*` is selected by manifest window end — verify a research_window base cannot be selected once production_* merged dirs exist, and document the ordering rule honestly).
- [ ] Step 2: Verify the label chain: production evidence carries `run_mode`/`target_session`/`production_git_sha` (evidence schema `acceptance_evidence_v2`); historical M3 evidence carries PIT/protocol labels (`artifacts/evidence/M3/r1/protocol-freeze.md`); learning versions carry `train_end` (historical training window) while blend/shadow forward application lives in shadow state — no path feeds historical simulated decisions into main forward performance.
- [ ] Step 3: Record the audit as `HISTORICAL_FORWARD_SEPARATION_GATE` citations in the report (file paths + the one ordering caveat if found).

### Task 6: Final regression, CI, evidence, MERGE_READY — then STOP

**Files:**
- Modify: `artifacts/evidence/ops/2026-12-05_readiness_gate/ACCEPTANCE_REPORT.md` (final matrix per spec §9)
- No other code.

- [ ] Step 1: Independent version re-verification (read-only): `gh pr view 8` head == `git rev-parse HEAD` == `gh run view <latest>` headSha; live `schtasks` query confirms `\ShutuDailyRun` Disabled; live hash of deployed `C:\shutu\runs\run_production.ps1` recorded (it becomes STALE vs the new canonical — expected; redeploy is the post-merge operator step).
- [ ] Step 2: Fresh-context review of the branch diff (subagent code-reviewer): findings triaged; CRITICAL/HIGH fixed before push.
- [ ] Step 3: Full `pytest tests/` (background; trust exit code). `git status` → `git restore` the 3 pid-churned M2 evidence logs before staging. Credential audit over the diff (value-blind: names only, no key-shaped strings, no new machine-local absolutes beyond those already disclosed).
- [ ] Step 4: Commit evidence/docs; push to `repair/r4-research-integrity-learning`; `gh run watch` the PR CI → both platforms green on the final head.
- [ ] Step 5: Update `ACCEPTANCE_REPORT.md`: §2 version-chain verification results, per-gate values, and the FINAL delivery matrix exactly per spec §9 — `FINAL_CODE_SHA` = pushed head; `CI_GATE` = PASS (new run URL); M6/M7/M9/D gates = PASS with test citations; `RELEASE_FREEZE_GATE` = `CODE_READY (frozen deployment PENDING operator, post-merge)`; `DEPLOYMENT_GATE` = `STALE — redeploy frozen worktree post-merge (operator)`; `CODE_MERGE_GATE` = `USER_PENDING`; `AUTH_C_FORMAL_APPROVAL` = `PENDING`; `SCHEDULER_STATUS` = `Disabled (live-verified)`; forward gates = `NOT_STARTED`; `OPERATION_OBSERVATION_MODE` = `NOT_ENTERED`; `NEXT_ACTION` = merge authorization → freeze deployment → AUTH-C → enable → first-firing acceptance.
- [ ] Step 6: Update PR #8 body (final release summary). Report MERGE_READY to the operator. STOP — no merge, no deployment, no enablement.
