# Wave-2 production gates — closing report (updated 2026-12-11 morning)

The directive §12's eight gates, honestly labeled per the wave-2
vocabulary. Updated after the 2026-12-11 06:30 acceptance run.

## Closed

| Gate | Status | Evidence |
|---|---|---|
| R10_PRODUCTION_RUNTIME_GATE | **PASS** | `R10_PRODUCTION_DEPLOYMENT_2026-12-10.md` + its evening addendum: continuous runtime live @ be31a1f; survived a session boundary in one process; post-close verification 21:13Z — phase CLOSED, transport STOPPED:SESSION_CLOSE (real disconnect at close), 3,395 frames ingested in-session, off-hours sources on cadence, heartbeat fresh throughout |
| SHARED_BUDGET_RECONCILIATION_GATE | **PASS** | `SHARED_BUDGET_RECONCILIATION_2026-12-10.md`: ONE ledger; both historical numbers explained; caps enforced. Post-audit delta exactly +1 call (+$0.001, the 12-11 daily cycle's REAL call) — 178 rows / $0.16003 |
| R7_AUTONOMOUS_RESEARCH_GATE | **PASS** (mechanism) | task Ready; 12-10 round archived; NOT_DUE outcomes legal (12-11 learning trigger: NOT_DUE recorded) |
| CHAIN_FRESHNESS_GATE | **PASS** | the 12-11 06:30 run: collect_window == [12-09..12-10] in ONE range request per symbol (AUTH-A unchanged); decided 12-09 + 12-10 oldest-first at bounded frames (asof 14:30Z, basis prev_bar_available_at); CATCHUP honestly labeled; the evening trigger (06:30+23:30, added 12-11 morning, XML before/after archived at `C:\shutu\runs\repair_replay_20261211\`) carries the D-0 steady state from tonight |
| GROUP_BOOK_CONTINUITY_GATE | **PASS** (post-repair) | all seven books independent and continuous: legacy A/D books caught up through 12-10 (7 sessions) AFTER the broker_event_seq repair (journal-derived counters 4/4/2/4, backups archived, replay exit 0 — the fail-closed guard worked as designed and the repair followed its own prescription); B/C/B_no_ai carry 12-09+12-10 from their own 12-09 anchor with per-session summaries in SEPARATE trees (groups/ vs groups_noai/) |

## Forward (honest — never pre-claimed)

| Gate | Status | What is proven / what remains |
|---|---|---|
| REAL_AI_CONSUMPTION_GATE | **WIRED** (mechanism proven; first true CONSUMPTION = tonight's D-0) | the 12-11 run: `r10_view.status = WIRED` in evidence AND both session summaries; the bounded catch-up frames LAWFULLY refused the view (locked 17:01Z > asof 14:30Z — the validity gate held; no influence forced through) — exactly the directive's "AI分析晚于决策时间时必须拒绝" |
| DECISION_INFLUENCE_OBSERVED | **OBSERVING** (first data points recorded) | 12-09/12-10: B(view) = B_no_ai = ma_cross_trend — influence 0 BY DESIGN (bounded frames + UNCERTAIN view); the twin pair recorded cleanly in separate trees; first real-clock influence data = tonight 23:30 D-0 |
| CROSS_PROCESS_FILL_GATE | mechanism **VERIFIED**; first fill PENDING_FORWARD | the 12-08/12-09/12-10 decisions were all-cash HOLD (target cash_weight=1): the 12-09 and 12-10 cycles each executed the prior pending cross-process CLEANLY (fills 0, refusals 0, no event-id collisions — nothing to fill); the first ACTUAL fill lands when the strategy first signals a position (recorded AS OBSERVED, no pre-claim) |

## The 12-11 morning repair (PARTIAL → resolved)

The 06:30 run completed the catch-up but reported PARTIAL(7):
`shadow_accounts` (exit 1) + `learning_blend_shadow` (exit 5) refused
the four PRE-FIX books — the 871ca7b fail-closed guard correctly
declined to guess the broker event counter. Repair per the guard's own
prescription (`scripts/maintenance/backfill_broker_event_seq.py`, TDD):
journal-derived counters (EVT max-n: 4/4/2/4), backups archived to
`C:\shutu\runs\repair_replay_20261211\`, replay of both stages exit 0,
all books caught up through 12-10. Counter location: `exec` dict
(restore_state reads `raw["exec"]`, daily.py:776) — a stray top-level
key from the first attempt was cleaned in the rewrite.

## 2026-12-11 midday addendum — D-0 pre-flight + the R10 pin gap

D-0 pre-flight, verified read-only 09:35–10:05Z:

- `\ShutuDailyRun`: evening trigger live (23:30 local = 21:30Z, enabled,
  NextRun 12-11 23:30); action pins `-ExpectedRepoSha 93e889b` ==
  `C:\shutu\ops_repo` HEAD (clean) → tonight's freeze gate passes as-is.
- Morning leftover `active_run.lock` is stale (heartbeat 04:30:24Z, pid
  dead); the staleness rule is heartbeat > 30 min — benign for tonight
  (empirically: every 06:30 run since 12-07 started over a stale lock).
- Mode derivation: `NORMAL` iff decision target == today → the 23:30
  firing decides the 12-11 session at real clock; the morning CATCHUP
  stays honestly labeled. 2171256 (backfill fix) IS in 93e889b — the
  production tree carries the morning repair.
- R10 runtime healthy: pid 37072 live since 12-10 19:37 local, tick 910,
  heartbeat fresh, phase PRE_OPEN; the 12-10 session closed cleanly
  (SESSION_CLOSE, 0 transport errors, 0 reconnects); 12-10 analysis
  provenance REAL @ 17:01Z. Today's post-close analysis (~17:0xZ) should
  lock BEFORE the 21:30Z decision (lock ≤ asof → lawfully consumable —
  to be verified tonight, not pre-claimed).

**NEW FINDING — `\ShutuR10Runtime` pin gap (directive §2's SHA concern):**
the task still pins `-ExpectedRepoSha be31a1f` while ops_repo HEAD is
93e889b (the daily task's pin requires the newer tree). While the live
instance keeps running this is invisible (IgnoreNew refuses re-fires —
0x800710E0 as observed at today's 00:00); the gap bites only on
RESTART: crash recovery / reboot / post-maintenance start would fail
CLOSED at the freeze gate (`REPO_SHA_MISMATCH`, exit 5) — correct
freeze behavior, but it means R10 stays down until the pin is updated.
Per directive §2 the fix is the controlled switchover
(正常停止→保存状态→更新任务→启动→单实例核验), NOT an in-place
Set-ScheduledTask on the running task (the 12-10 termination incident).
Runbook: at the maintenance window — STOP the runtime normally, confirm
state files flushed, update the task action pin to the current frozen
SHA, `/Run`, verify ONE python instance + fresh heartbeat + single pid
lock. Until then: if the runtime dies on its own, recovery IS the
switchover (no live instance → task safe to re-pin → start → verify);
rolling ops_repo back to be31a1f is NOT an option (it would break the
daily task's 93e889b freeze gate — one checkout, two pins, only the
forward pin is consistent).

Cosmetic: the dev checkout's local `main` ref sits at dee96b2 (an
ancestor); origin/main 93e889b is authoritative.

## Discipline notes (§11)

- HOLDOUT=SEALED; PAPER_WRITE=NOT_AUTHORIZED; LIVE_TRADING=
  PROHIBITED — unchanged; the "first fill" above is a MOCK-account
  event whenever it happens.
- AUTH-A/AUTH-C renewal materials remain ready, not self-granted.
- BEA rotation remains operator-only per the A4 runbook.
- Post-verification the project enters LONG-TERM OBSERVATION (§6):
  no new dev rounds; ≥20 matched forward sessions before any
  effectiveness evaluation; 20 sessions ≠ effectiveness.
