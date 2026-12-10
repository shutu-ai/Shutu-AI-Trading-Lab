# R11 Wave-2 Production Activation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans
> (the 2026-12-10 directive supplies the execution authorization itself:
> "不需要将调度包四个普通技术步骤逐项交还操作者执行"; per-step operator
> handback is explicitly waived). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Put the R10 runtime into authorized production (continuous mode,
`\ShutuR10Runtime`), audit the shared DeepSeek budget ledger, and verify the
2026-12-11 daily chain end-to-end — closing the directive §12's eight gates
with honest labels.

**Architecture:** A new fail-closed `ProductionStateRoot` gate authorizes
EXACTLY `C:\shutu\state\r10` (+ evidence root `C:\shutu\runs\r10`) — the dev
gate (`DevStateRoot`) stays byte-untouched and keeps refusing `C:\shutu`.
`run_r10_runtime.py` gains a `--production` mode; a thin frozen-tree PS
wrapper mirrors the AUTH-C freeze/evidence discipline; dev instances are
stopped and their accumulated state migrated (copy-only, manifest-hashed)
before the production instance starts. A nightly-wrapper trigger-shape fix
(evening firing) enables the §6 D-0 evening cadence. Everything else is
read-only verification.

**Tech Stack:** Python 3 (stdlib + pydantic), pytest, PowerShell 7 wrapper,
Windows Task Scheduler (`schtasks`/`Register-ScheduledTask`), SQLite
(read-only `mode=ro` for audit), git frozen-tree deployment at `C:\shutu\ops_repo`.

**Spec:** user directive 2026-12-10 ("R11 Wave-2 验收裁决及正式运营收口", §1–§12)
+ `artifacts/plans/R10_RUNTIME_SCHEDULING_PACKAGE_2026-12-10.md` (task shape;
its §2 PT8H window is superseded by directive §3 持续运行模式 — recorded in ops
evidence) + `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md`.

## Global Constraints

- `LIVE_TRADING=PROHIBITED`; `PAPER_WRITE=NOT_AUTHORIZED`; `Holdout=SEALED`.
- DeepSeek: ONE shared ledger `C:\shutu\state\llm\budget.sqlite3`;
  `monthly_cap_usd=UNSET`; total $20 / 1000 calls. NEVER reset, delete, or
  overwrite any ledger; audit is read-only (`mode=ro`).
- Production isolation gates are NEVER disabled — the production mode is a
  NEW dedicated authorization, not an opening of the existing gate.
- The dev tree never writes `C:\shutu`; tests never write production
  (`refuse_production_write_under_pytest` + session guard stay in force).
- The frozen tree (`C:\shutu\ops_repo`) runs only CI-green merged SHAs,
  clean worktree, `-ExpectedRepoSha` pinned.
- Evidence honesty: every gate label PASS/READY/OBSERVING/PENDING/
  INCONCLUSIVE per the wave-2 vocabulary; 零分母 → INCONCLUSIVE; no early
  PASS for READY/OBSERVING items (directive §1).
- The old dev R10 runtime + dashboard (PIDs 23580/28776, 30112/35276 —
  one logical pair each, venv-stub parent + interpreter child) must be
  stopped BEFORE the production instance starts (no dual IEX connections,
  no duplicate API calls).

## Review Focus

1. **pytest is always active in tests** — `ProductionStateRoot.bind()` must
   refuse under `PYTEST_CURRENT_TEST`; only the fixture constructor builds
   sandbox instances. Test: bind-refusal test in Task 1.
2. **Traversal/redirection escape from the production root** — a junction
   planted at `C:\shutu\state\r10` must fail containment. Test: resolve of
   an escaping relative path refuses (`OUTSIDE_AUTHORIZED_ROOT`).
3. **Migrated STOP/STOP_ALL stopfiles must not survive into production**
   (a migrated STOP would silently stop the new runtime). Test: migration
   manifest/review step asserts no `runtime/STOP*` in the destination.
4. **Shared-ledger appends by the live runtime must not fail the pytest
   session guard** — the guard exclusion set must equal the gate's
   authorized set (drift pin test in Task 4); the nightly active-run ban
   stays unchanged.
5. **Probe budget honesty** — the `-Once` probe books real DeepSeek calls;
   its evidence records the exact ledger delta. Verified in the probe's
   evidence JSON (Task 6 step), not a unit test.

---

### Task 1: `ProductionStateRoot` — dedicated production write gate (TDD)

**Files:**
- Create: `src/trading_lab/data/production_root.py`
- Test: `tests/r10_runtime/test_production_root.py`

**Interfaces:**
- Consumes: `_resolve_fail_closed`/`_under`/`_is_reparse_point` patterns from
  `trading_lab.data.dev_root` (import the helpers, do not copy them).
- Produces:
  - `R10_PRODUCTION_STATE_ROOT: Path` = `C:\shutu\state\r10`
  - `R10_PRODUCTION_EVIDENCE_ROOT: Path` = `C:\shutu\runs\r10`
  - `R10_PRODUCTION_WRITES: tuple[Path, ...]` = (state, evidence) — the ONE
    source of truth for the test-guard exclusion (Task 4).
  - `SHARED_LEDGER_FILES: tuple[Path, ...]` = budget.sqlite3, llm_calls.jsonl,
    assessment_cache.jsonl under `C:\shutu\state\llm` (the §4 shared ledger —
    legitimately written by the live runtime outside nightly windows).
  - `class ProductionStateRoot` (frozen dataclass: `root: Path`) with
    `bind()` classmethod (no arguments accepted other than None → the
    constant; any other root → `PRODUCTION_ROOT_NOT_AUTHORIZED`) and
    `resolve(relative: str) -> Path` (containment-checked like
    `DevStateRoot.resolve`, error label `OUTSIDE_AUTHORIZED_ROOT`).
  - `bind()` refuses when `PYTEST_CURRENT_TEST` is set
    (`PRODUCTION_BIND_UNDER_PYTEST`); the test-only constructor
    `_bind_for_tests(root: Path)` builds sandbox instances (never part of
    the public surface).

- [ ] **Step 1: Write the failing tests** — under pytest `bind()` raises;
     `_bind_for_tests` + `resolve` containment: inside-root path passes,
     `../` escape refuses, reparse-point root refuses, other-root bind
     refuses; `R10_PRODUCTION_WRITES`/`SHARED_LEDGER_FILES` constants exact.
- [ ] **Step 2: Run to verify FAIL** — `.venv/Scripts/python.exe -m pytest
     tests/r10_runtime/test_production_root.py -v` (module absent).
- [ ] **Step 3: Implement** `production_root.py` — same fail-closed shapes
     as `dev_root.py`; containment on the FULLY RESOLVED path; reparse-point
     refusal at bind; production-root checks N/A here (it IS production) but
     the root must be a FIXED literal, never env/config/operator-supplied.
- [ ] **Step 4: Run tests to PASS**; then the FULL r10_runtime suite.
- [ ] **Step 5: Commit** — `feat(r11): ProductionStateRoot dedicated production write gate (fail-closed)`

### Task 2: runtime CLI `--production` mode + root-accessor fix (TDD)

**Files:**
- Modify: `scripts/run_r10_runtime.py`
- Test: `tests/r10_runtime/test_runtime_launch_settings.py` (create)

**Interfaces:**
- Consumes: Task 1 `ProductionStateRoot`; existing `DevStateRoot.bind`.
- Produces: pure helper `resolve_launch_settings(args) -> LaunchSettings`
  (frozen dataclass: `state_root`, `auth_dir`, `stream_auth_record`,
  `deepseek_activation`, `production: bool`) — dev mode identical to today
  (`DevStateRoot.bind`); production mode binds `ProductionStateRoot` and
  defaults `auth_dir=<state root>\auth\sources`,
  `stream_auth_record=<state root>\auth\stream_auth_a_rt_batch2_record.json`.
  `--production` together with an explicit `--state-root` → refuse
  (`CONFLICTING_ROOT_FLAGS`). Also fixes the single-instance guard's root
  accessor (`state_root.path` never existed on `DevStateRoot` — use
  `getattr(bound, "root", Path(arg))` so BOTH gate types hit the resolved
  pid-lock path).

- [ ] **Step 1: Write failing tests** — dev defaults unchanged; production
     defaults derived from the authorized root; conflicting flags refuse;
     guard accessor returns `.root` for both gate types.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS.**
- [ ] **Step 5: Commit** — `feat(r11): run_r10_runtime --production mode; fix single-instance guard root accessor`

### Task 3: frozen-tree wrapper `run_r10_runtime.ps1`

**Files:**
- Create: `scripts/run_r10_runtime.ps1`

**Interfaces:**
- Consumes: `scripts/run_production.ps1` patterns (freeze gate, evidence
  JSON, `-VerifyOnly` value-blind preflight, test seams).
- Produces: modes `-VerifyOnly` (value-blind: python exists, stream-auth
  record exists AND parses as JSON with kind/scope keys — values never
  printed; r10 activation yaml exists; state root usable; calendar supply
  exists; `runtime\STOP_ALL` absent; no live pid lock; SHA match + clean
  worktree under `-ExpectedRepoSha`), `-Once` probe, default continuous.
  Evidence per firing → `C:\shutu\runs\r10\evidence\r10_runtime_evidence_<stamp>.json`
  (schema `r10_runtime_evidence_v1`: mode, pid, repo_sha, exit, tick phase,
  stream_state, analyses_triggered, assessment_latest.json present+mtime+sha,
  heartbeat mtime, ledger_delta when computable read-only). Test seams:
  `-Python`, `-StateRoot`, `-RunsRoot`, `-NowUtc`. NO secret values echoed.

- [ ] **Step 1: Check for an existing PS-wrapper test pattern
     (`tests/realops/`); if present follow it, else rely on live
     `-VerifyOnly` + probe evidence (honest: UNVERIFIED→API_VERIFIED at
     probe time).**
- [ ] **Step 2: Implement** the wrapper (structure mirrors
     `run_production.ps1`'s gates; ~200 lines, focused).
- [ ] **Step 3: Live `-VerifyOnly` run against the DEV state root sandbox
     paths** (all seams redirected; zero writes outside tmp) — exit 0.
- [ ] **Step 4: Commit** — `feat(r11): run_r10_runtime.ps1 frozen-tree wrapper (VerifyOnly/probe/continuous, evidence v1)`

### Task 4: test-guard scope exclusion for the authorized R10 write set (TDD)

**Files:**
- Modify: `tests/helpers_production_guard.py` (extract pure
  `is_excluded_production_path(path) -> bool`; the session guard skips
  excluded paths in the before/after diff)
- Modify: `tests/conftest.py` (no behavior change expected — verify wiring)
- Test: `tests/test_production_guard_scope.py` (create)

**Interfaces:**
- Consumes: Task 1 `R10_PRODUCTION_WRITES` + `SHARED_LEDGER_FILES`
  (import from `trading_lab.data.production_root`; if the tests-helper
  import is awkward, import in the pinning test and assert equality).
- Produces: `is_excluded_production_path` — subtree exclusion for
  `R10_PRODUCTION_WRITES` members, exact-file exclusion for
  `SHARED_LEDGER_FILES` members; everything else under `C:\shutu` still
  diffs (a test writing `C:\shutu\state\daily_r4` STILL fails the session).

- [ ] **Step 1: Write failing tests** — synthetic paths: excluded vs covered
     (subtree member, file member, sibling of file member covered, unknown
     production path covered); drift pin: guard's exclusion set ==
     production_root constants.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS + full local suite
     green (with the dev runtime still live — this proves the exclusion).**
- [ ] **Step 5: Commit** — `fix(r11): production guard excludes the authorized R10 write set (drift-pinned)`

### Task 5: state migration script (TDD)

**Files:**
- Create: `scripts/maintenance/migrate_r10_dev_state_to_production.py`
- Test: `tests/r10_runtime/test_state_migration.py` (create)

**Interfaces:**
- Consumes: nothing from production at test time (tmp dirs only).
- Produces: `plan_migration(src, dst) -> MigrationPlan` + `apply(plan)`
  — copy-only (no deletes), refuses a non-empty destination
  (`DESTINATION_NOT_EMPTY`), refuses under pytest
  (`refuse_production_write_under_pytest`), writes a manifest JSON
  (per-file sha256, sizes, count, timestamps, src/dst) next to the
  destination and prints a summary. Defaults: src = this worktree's
  `artifacts\r10_state`, dst = `C:\shutu\state\r10` (overridable args;
  the production values are passed explicitly at ops time).

- [ ] **Step 1: Write failing tests** — dry-run plan lists files without
     writing; apply copies content bit-exact (sha asserted); non-empty dst
     refuses; existing dst files never deleted.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS.**
- [ ] **Step 5: Commit** — `feat(r11): R10 dev→production state migration script (copy-only, manifest)`

### Task 6: ops switchover — freeze, migrate, probe, register, start

No new code. Each step records output into
`artifacts/evidence/ops/2026-12-10_r11_wave2/R10_PRODUCTION_DEPLOYMENT_2026-12-10.md`
(dev-tree evidence; ops originals under `C:\shutu\runs\r10\evidence\`).

- [ ] **Step 1: Merge Tasks 1–5 as one PR → CI green → merge → update the
     frozen tree** `git -C C:\shutu\ops_repo fetch && checkout --detach <sha>`
     + install nothing (no dep drift expected) → `status --porcelain` empty.
- [ ] **Step 2: Stop the dev dashboard** (PIDs 30112+child 35276, taskkill
     /T) — read-only renderer; verify gone via tasklist.
- [ ] **Step 3: Graceful-stop the dev runtime** — create
     `<worktree>\artifacts\r10_state\runtime\STOP`, wait ≤120 s for
     23580/28776 exit; verify; DELETE the STOP file (must NOT migrate).
- [ ] **Step 4: Update `\ShutuDailyRun`** action `-ExpectedRepoSha <new>`
     (disabled → VerifyOnly 12/12 → enabled → State=Ready).
- [ ] **Step 5: Migrate state** — run the Task-5 script against production
     defaults; assert: manifest written, `runtime\assessment_latest.json`
     present, `auth\` records present, NO `runtime\STOP`/`STOP_ALL`.
- [ ] **Step 6: Wrapper `-VerifyOnly`** (value-blind, from the frozen tree)
     → exit 0, every check True; record output.
- [ ] **Step 7: Bounded probe** — `run_r10_runtime.ps1 -Once` → evidence
     JSON shows phase, stream_state, analyses_triggered, assessment file
     written/refreshed, ledger delta rows; IEX single connection (dev
     instance already stopped). Record the exact DeepSeek call/cost delta.
- [ ] **Step 8: Register `\ShutuR10Runtime`** — daily 00:00 local +
     StartWhenAvailable + IgnoreNew + unlimited execution time (PT0S) +
     restart-on-failure (3×/1 min) + RunOnlyIfNetworkAvailable; action =
     PS7 absolute path (12-06 rider pattern) `-File
     C:\shutu\ops_repo\scripts\run_r10_runtime.ps1 -ExpectedRepoSha <new>`;
     package §2's PT8H window superseded by directive §3 持续运行模式
     (recorded in evidence). `/Run` it → verify: ONE python
     `run_r10_runtime.py` from `C:\shutu\ops_repo`, heartbeat fresh,
     poll_state updating, assessment_latest.json refreshing, evidence JSON
     in `C:\shutu\runs\r10\evidence\`.
- [ ] **Step 9: Post-deployment auto-verification (directive §2)** — record:
     running SHA == frozen SHA; single instance (no dev-tree runtime
     processes); heartbeat age < 2× interval; real data flow (poll_state
     sources fresh per cadence); analysis file present. All in the
     deployment evidence md with honest labels.

### Task 7: §4 shared-budget audit (read-only)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-10_r11_wave2/SHARED_BUDGET_RECONCILIATION_2026-12-10.md`
- Read-only tooling: `python -I` one-off queries (`sqlite3` `mode=ro`, JSONL
  counting) — commands recorded verbatim in the md; NO ledger writes.

- [ ] **Step 1: Dump schemas + rows**: `budget.sqlite3` (by status:
     COMMITTED/RESERVED/refund; by provenance/purpose R5/R6/R7/R10/daily),
     `llm_calls.jsonl` (count by UTC date + caller), `llm_calls.sqlite3`
     (legacy fragment — identify writer-era, keep untouched),
     `assessment_cache.jsonl` (cache hits ≠ external calls).
- [ ] **Step 2: Reconcile 112 (12-08 report) vs 14 (12-10 rider)** — from
     the data, not narrative: identify which population each number counted
     (likely jsonl lines incl. dev-era calls vs committed ledger rows after
     the legacy migrations); state the exact filter for each.
- [ ] **Step 3: Verify caps live**: total committed ≤ $20 and ≤ 1000 calls;
     `monthly_cap_usd` UNSET in the activation; ledger unicity (one
     budget.sqlite3; others documented as legacy/derived).
- [ ] **Step 4: Write the reconciliation md** — per-purpose table, both
     historical numbers explained, verdict + honest gate label for
     SHARED_BUDGET_RECONCILIATION_GATE.
- [ ] **Step 5: Commit** — `docs(r11): shared-budget reconciliation audit (§4)`

### Task 8: 12-11 daily-chain verification (§5/§6/§7) + trigger-shape fix

- [ ] **Step 1 (tonight, if merged): inspect `\ShutuDailyRun` triggers**
     (`schtasks /Query /TN ShutuDailyRun /V` + XML). ANALYSIS (pre-verified
     from the wrapper source): a morning-only firing converges to D-1
     bounded forever — target == today requires merged-end == yesterday at
     06:30, which only an after-publication (≥21:15Z) decision on the
     previous day produces. The gates report promised "same-day evening
     flow sustains D-0" (§5) and the directive §6 requires it
     (核验同日晚间D-0节奏) → add an evening CalendarTrigger (~23:30 local =
     21:30Z) to the SAME task (idempotency + processed_sessions guard make
     double firings safe; evening firing decides the same-day session
     NORMAL real-clock). Record the change + rationale in ops evidence.
- [ ] **Step 2: 06:30 run verification** — from
     `acceptance_evidence_20261211_*.json`: collect_window == [12-09..12-10];
     decision target == 12-10; sessions decided oldest-first at bounded
     asof; run_mode CATCHUP disclosed; PIT frames bounded (no future
     information).
- [ ] **Step 3: first simulated fill + continuity** — the pending 12-08
     decision fills at the 12-09 open during the first cycle; broker
     event-seq persisted across processes (CROSS_PROCESS_FILL_GATE);
     OMS ledger + cash continuity inspected from the state files;
     first-fill date recorded AS OBSERVED (no pre-claim).
- [ ] **Step 4: group books** — B/C books activate from the 12-09 anchor
     (GROUP_BOOK_CONTINUITY_GATE); independent recovery + cross-day
     continuity checks; fairness: inspect `run_ai_group_books.py` vs the
     Group-A runner — confirm identical baseline decision logic, only the
     AI input differs; if NOT identical, record that B−A ≠ AI increment
     honestly and evaluate a matched no-AI control book (no history
     rewrite).
- [ ] **Step 5: AI consumption (§5)** — evidence shows
     `r10_view.status=WIRED` + the consumed assessment_id, lock time,
     digest, validity (locked_at ≤ asof), and the strategy effect; classify
     honestly WIRED→CONSUMED→DECISION_INFLUENCED (EFFECTIVENESS_OBSERVED
     stays OBSERVING until ≥20 sessions).
- [ ] **Step 6: evening D-0 verification** — the evening firing (Step 1's
     trigger) decides session 12-11 NORMAL at real clock ~23:15+ local;
     CHAIN_FRESHNESS_GATE label from the observed steady state.
- [ ] **Step 7: R7 (§8)** — `\ShutuR7Research` unchanged; registry shows
     the 12-10 round consuming prior evidence; NOT_DUE/NO_NEW_EVIDENCE
     legal outcomes documented (no new run needed today unless due).
- [ ] **Step 9: §9 continuity checks** — 18-ETF watch pool vs SPY/QQQ
     research pool isolation intact; BLS 403 stays an honest block; BEA
     rotation: locate the 12-06/12-07 rotation record, verify whether the
     rotation was completed, and either record its completion evidence or
     file the outstanding item (no bypass of any access control).
- [ ] **Step 10: §10 cockpit** — after the evening run, regenerate and
     verify the cockpit shows business results (group books, R7, AI
     contribution, costs) — the wave-1 F cockpit already does; confirm no
     regression, no new development.
- [ ] **Step 11: Commit evidence** — `docs(r11): 12-11 daily-chain verification evidence (§5/§6/§7)`

### Task 9: closing report (§12)

**Files:**
- Create: `artifacts/evidence/ops/2026-12-10_r11_wave2/WAVE2_PRODUCTION_GATES_REPORT.md`

- [ ] **Step 1: The eight directive gates with honest labels** —
     R10_PRODUCTION_RUNTIME_GATE, REAL_AI_CONSUMPTION_GATE,
     DECISION_INFLUENCE_OBSERVED, CHAIN_FRESHNESS_GATE,
     CROSS_PROCESS_FILL_GATE, GROUP_BOOK_CONTINUITY_GATE,
     R7_AUTONOMOUS_RESEARCH_GATE, SHARED_BUDGET_RECONCILIATION_GATE;
     each: label + evidence pointer + what remains forward-accumulating.
- [ ] **Step 1b: §11 renewal minimal materials** — draft the smallest
     renewal package for AUTH-A/AUTH-C (expiry 2026-12-31): what ran under
     them, budget actually consumed, evidence pointers — prepared in
     advance, NOT executed past expiry without fresh approval.
- [ ] **Step 2: Commit** — `docs(r11): wave-2 production gates report (§12)`
