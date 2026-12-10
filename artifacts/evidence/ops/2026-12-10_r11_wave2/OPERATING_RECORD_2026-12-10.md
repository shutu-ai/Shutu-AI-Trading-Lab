# Operating record — trading day 2026-12-10 (Thursday, NYSE regular session)

Timezone convention: the host runs Egypt Standard Time (UTC+2). US
regular open 14:30 UTC = 16:30 local = 22:30 Beijing. All scheduled
tasks fire in host-local time per the AUTH-C approved trigger.

## Automatic operations (all real, scheduler-driven)

| Event | Local (+02:00) | UTC | Result |
|---|---|---|---|
| \ShutuDailyRun fired | 06:30:01 | 04:30 | exit 0, COMPLETED (CATCHUP) |
| Nightly cycle decided session | — | — | 2026-12-08, bounded asof 12-08T14:30Z, data cut 12-07T21:00Z |
| AI provider | — | — | REAL:DEEPSEEK (budget ledger; 14 calls/$0.016905 of 1000/$20) |
| Learning trigger | — | — | NOT_DUE (legal no-op, recorded) |
| Info fetch | — | — | FRESH (fed_press path; 36 items dated 12-10 in the dev-side R10 ledger) |
| Cockpit refresh | — | — | regenerated at C:\shutu\state\cockpit (frozen-tree code @ e3cb183) |
| Pending decisions | — | — | 1 open (the 12-08 decision; fills at its fill-session open per next-open rule) |

## Known issues, honestly stated

1. **D-2 chain lag (§5)**: today's run processed session 12-08 while
   12-09/12-10 data existed. Root cause = one-session-per-run
   collection + pre-update anchor derivation (diagnosed today; fix
   merged on r11/wave-2-activation, deploys with the next ops
   re-freeze). PIT integrity never broken (bounded frames).
2. **C3 view not yet consumed in production**: the R10 runtime has no
   production scheduling yet, so `C:\shutu\state\r10\runtime\`
   assessment_latest.json does not exist and the (post-freeze) chain
   will run FILE_MISSING_DEGRADED — disclosed in evidence, never
   fabricated.
3. **Cross-process fill defect (latent)**: broker event-seq was not
   persisted — the SECOND night that fills across processes would
   crash the drain. Production fill_log is still empty (0 fills ever);
   fix merged today and ships in the same re-freeze (before the first
   production fill, which tomorrow's run may produce).
4. **BLS 403**: degraded, non-blocking (wave-1 A3 evidence stands).
   GDELT 429: cadence-gated, disclosed in the intel report.

## Authorization state (as of this record)

- AUTH-C active (2026-12-05 正本 + 12-06 rider), horizon 2026-12-31,
  AUTH-A ≤6 GET/trading-day SPY/QQQ, DeepSeek 1000/$20 shared.
- AUTH-B-R7 rider granted 2026-12-10 by the Wave-2 directive
  (signature-substitution clause); R7 registry seeded into production
  state; trigger verdict DUE_SCHEDULED_WITH_NEW_EVIDENCE (8d since the
  12-02 round, 4 new decided sessions).
- LIVE_TRADING=PROHIBITED; LIVE_CAPITAL_EXPOSURE=0; HOLDOUT=SEALED;
  PAPER_WRITE=NOT_AUTHORIZED. All fills are mock-account only.

## Group books baseline (fair-competition forward experiment)

Existing books (production, INTERNAL_SHADOW): B1_buy_hold_50_50
(Reference), core_satellite_70_30 + vol_target_10 (Group A fixed),
learning_blend (Group D). Group B (pipeline + R10 view) and Group C
(alpha-blend of B and D targets) land with the next freeze and start
accumulating from their first real decided session — no history is
renamed or backfilled into them (directive §4 fairness).
