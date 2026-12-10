# R10 production deployment record — 2026-12-10 (directive §2/§3)

**VERDICT: R10_PRODUCTION_RUNTIME_GATE = PASS (deployed, verified
live).** The R10 runtime now runs CONTINUOUSLY in production from the
frozen tree @ c8719e7, single-instance, heartbeat advancing, real IEX
session lifecycle active, zero unauthorized writes, zero unplanned
budget spend.

Sanitized in-repo record; ops originals land under
`C:\shutu\runs\r10\evidence\`. Executed under the 12-10 directive's
autonomous-operations clause (调度包技术步骤不再逐项交还操作者).

## Sequence (completed steps marked)

1. **Code** — PR #28 (production gate, CLI production mode, wrapper,
   guard exclusion, migration script, §7 no-AI twin, budget audit):
   local full suite exit 0; PR CI ubuntu+windows PASS; **merged
   726c139**.
2. **Dev-instance switchover** (no dual connections — directive §2):
   - dev runtime (PIDs 23580/28776): graceful STOP stopfile → exited
     between ticks → confirmed gone; STOP removed, ZERO stopfiles in
     the dev state (a migrated STOP would have stopped the production
     runtime — the migration excludes them by design).
   - dev dashboard (PIDs 30112/35276): stopped, confirmed gone.
3. **Freeze upgrade** — `C:\shutu\ops_repo` `afae782 → 726c139`
   (detached, `status --porcelain` = 0).
4. **Daily wrapper VerifyOnly @ 726c139** — 12/12 True, derived target
   2026-12-09, zero writes; `\ShutuDailyRun` action updated
   `-ExpectedRepoSha 726c139`, State=Ready.
5. **State migration** (directive §2: 保留已累积的真实证据) —
   `migrate_r10_dev_state_to_production.py`: **61 files /
   15,578,201 bytes** copied worktree `artifacts\r10_state` →
   `C:\shutu\state\r10`; sha256 manifest at
   `C:\shutu\state\r10\migration_manifest.json`; verified:
   `runtime\assessment_latest.json` present (assessment_id
   `8610e5f2…`, locked_at 2026-12-10T00:39:24Z), stream-auth record +
   6 source authorizations present, **0 stopfiles**. Copy-only — the
   dev tree keeps every byte (historical evidence).
6. **R10 wrapper VerifyOnly (value-blind) — found 2 defects BEFORE any
   probe ran** (TDD-fixed, pushed 8cd72bd→3d025f6, CI gate re-running
   before the probe):
   - the batch-2 record check demanded a flat `authorization_ref`;
     the REAL record carries `schema`/`batch`/approval keys instead;
   - the wrapper never dot-sourced the secret loaders — a
     scheduled-task launch (bare environment) would have run
     BLOCKED_ENV forever. Now: `-SecretsDir` (value-blind loaders +
     env-NAME presence checks only).

## Pending (ordered; each gated on the previous)

7. **DONE — preflight-fix merges** — PR #29 (batch-2 schema marker +
   secret loaders) → 581ae3d; PR #30 (frozen-tree src-path) →
   15c66ef; PR #31 (argparse default None) → **c8719e7**. Each merge
   re-frozen (`status --porcelain` = 0 each time); daily task SHA
   updated each time; `\ShutuDailyRun` Ready @ c8719e7. All three
   defects were found by LIVE verification (VerifyOnly / probe) and
   were invisible to CI (CI installs the package; the frozen venv
   does not). The two failed probe attempts consumed ZERO budget and
   touched no wire (both failed pre-runtime; ledger stayed 177 rows /
   $0.159001 throughout).
8. **DONE — bounded probe `-Once` @ 15:06:25Z** — exit 0; evidence
   `r10_runtime_evidence_20261210_150625.json`: phase SESSION_START,
   **stream_state SUBSCRIBED** (real IEX connection, market open),
   fed_press OK, gdelt_doc OK (rate-limit respected), bea/bls
   CADENCE_WAIT, edgar NO_FETCHER_WIRED (honest), **analyses 0 →
   ZERO DeepSeek delta** (ledger mtime unchanged, 177 rows before ==
   after); single IEX connection (dev instance stopped first).
9. **DONE — `\ShutuR10Runtime` registered, CONTINUOUS mode**
   (directive §3 持续运行; the scheduling package's PT8H window
   superseded — recorded here): daily 00:00 trigger +
   StartWhenAvailable + IgnoreNew + ExecutionTimeLimit PT0S
   (unlimited) + restart-on-failure 3×/1min +
   RunOnlyIfNetworkAvailable + batteries ignored; principal =
   ShutuDailyRun's interactive SID; action = PS7 absolute path
   `-File C:\shutu\ops_repo\scripts\run_r10_runtime.ps1
   -ExpectedRepoSha c8719e7`. STOP/STOP_ALL stopfiles remain the
   operator control plane; the runtime's own session lifecycle opens
   and truly closes the stream.
10. **DONE — post-deployment auto-verification (directive §2)**:
    - running SHA = frozen SHA c8719e7 (task action pins it; freeze
      gate would refuse drift);
    - single instance: exactly one runtime process pair
      (stub 29132 ← pwsh; interpreter 34932 ← 29132);
      `runtime\runtime.pid` = 34932;
    - heartbeat live and ADVANCING: tick 1 → 2 within one interval,
      phase **IN_SESSION**, pid matches the lock;
    - real data flow: `poll_state.json` updating (edgar poll
      15:06:27Z fresh; cadence gates hold for bea/bls);
    - analysis file present: `runtime\assessment_latest.json`
      (migrated assessment id `8610e5f2…` — the 12-11 chain's C3
      bridge consumes it; the live runtime refreshes it on the next
      real synthesis trigger).

## Final review + fix pass (same evening)

An independent whole-branch review (56aca07..7864f50) returned
Critical: none; Important: 4 (3 as-graded + 1 re-graded by effect);
Minor: 8 (deferred, recorded in the plan ledger). All four Important
findings fixed RED→GREEN, full suite exit 0, PR #32 merged → main
**3e30a27**, frozen (`status --porcelain` = 0), BOTH task actions
updated (`\ShutuDailyRun` Ready, `\ShutuR10Runtime` Running @ 3e30a27
— the RUNNING runtime process predates the swap; the fix pass touched
no runtime-module code, so its in-memory behavior is identical; the
new code loads at the next process start).

VerifyOnly @ 3e30a27: daily wrapper 12/12 PASS (target 2026-12-09);
R10 wrapper 12/13 — the only failing check is
`no_live_single_instance_lock`, held by LIVE pid 34932: that IS the
legitimate production instance, i.e. the control correctly refuses a
second concurrent launch while the deployment is live. No re-launch
attempted; nothing remediated (nothing to remediate).

## 12-11 continuation (ordered)

1. 06:30 firing verifies §6 (collect [12-09..12-10], first fill,
   cross-process fill, group books B/C+twin activate from the 12-09
   anchor, C3 view consumption; check whether IEX stream frames flow —
   see the evening disclosure below).
2. AFTER that run verifies: add the evening ~23:30 CalendarTrigger to
   `\ShutuDailyRun` (D-0 steady state — rationale + command shape in
   the plan ledger; adding it earlier would have turned the 12-11
   morning run into a NO_OP). Directive 12-10 evening §5 grants this
   without further sign-off.
3. Evening: verify the first NORMAL same-day D-0 decision; refresh
   the cockpit; extend the closing gates report (5 gates remain
   PENDING_FORWARD until then). Then STOP concentrated dev closure —
   long-term observation only (directive §6).

## Evening addendum — CI fix + controlled switchover (17:30-17:40Z)

**CI failure found independently (directive §2)**: ubuntu run
48585416025 FAILED — both fix-pass constructor tests
(`DID NOT RAISE DevRootError`). Root cause: the production-root
refusal compared Windows-literal constants with `Path.relative_to` —
on POSIX the backslashes are literal filename characters that never
nest, and an unresolved target dodged the cwd-joined production root.
**Fix (PR #33, merged → be31a1f)**: fail-closed target resolve +
normalized STRING containment (mirrors the guard's exclusion matcher);
verified in BOTH frames locally before push (posix-resolve model +
real Windows). No test skipped, no assertion lowered, isolation
strengthened: `__post_init__` refuses production roots
UNCONDITIONALLY — `authorized=True` through the plain constructor is
powerless (pinned); only `bind()` assembles the real gate privately
via `__new__`.

**Switchover**: tree frozen @ be31a1f (clean); `\ShutuDailyRun` Ready
@ be31a1f; `\ShutuR10Runtime` switched via the CONTROLLED path
(STOP stopfile → graceful exit verified → action update → STOP
removed → Start) — ~2 min gap, zero dual connections. New instance
pid 37072 (lock takeover verified), heartbeat live IN_SESSION,
analysis provenance REAL.

**Incidents, honestly recorded**:
1. ~16:58Z: updating the task action with `Set-ScheduledTask` while
   the task was RUNNING terminated the instance (result 0xC000013A);
   restart-on-failure did NOT fire for an external termination; the
   orphaned python kept ticking ~20 min into a transient DNS-failure
   window (getaddrinfo failed — the SDK reconnect loop recorded it)
   then exited. Runtime DOWN ~17:18-17:24Z; recovered by Start-
   ScheduledTask at 17:22Z (stale-lock takeover, single instance).
   LESSON: never `Set-ScheduledTask` a Running task — the controlled
   stop-update-start path above is the standing procedure.
2. The new instance's stream diagnostics honestly self-report
   `NO_BARS_SINCE_OPEN` (SUBSCRIBED in-session, zero vendor frames
   since start; frame counters reset per process — whether the
   pre-16:58Z instance received frames is unknown from current
   counters). The runtime's own honesty label stands; IEX frame flow
   is a 12-11 morning acceptance check. The daily chain's REST bar
   path is unaffected.

VerifyOnly @ be31a1f: daily 12/12 PASS (target 2026-12-09); R10 12/13
— the single failing check is the single-instance lock held by the
LIVE production instance (the control correctly refusing a second
launch).
