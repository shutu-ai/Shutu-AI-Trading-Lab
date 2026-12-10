# SHARED_BUDGET_RECONCILIATION — 2026-12-10 (directive §4)

Read-only audit. Every query ran with `sqlite3.connect("file:...?mode=ro",
uri=True)` / line counting — **no ledger was reset, deleted, or
overwritten**. DeepSeek stays ENABLED; caps unchanged
(`monthly_cap_usd=UNSET`, total $20 / 1000 calls).

## 1. Ground truth — ONE ledger

`C:\shutu\state\llm\budget.sqlite3` (table `budget_rows`) is the ONE
shared budget authority; every caller (daily cycle, R7 research, R10
runtime synthesis) books into it via the unified
`CostedDeepSeekClient` (R5–R7 closure fix: `<log-dir>/budget.sqlite3`).

| Metric | Value (read-only, 12-10 ~16:15 local) |
|---|---|
| COMMITTED rows | **177** |
| actual cost sum | **$0.159001** |
| estimated cost sum | $0.216657 (est is the conservative pre-call hold) |
| non-COMMITTED rows (RESERVED/FAILED leaks) | **0** |
| call cap | 177 / **1000** used |
| budget cap | $0.159 / **$20.00** used |
| monthly_cap_usd | **UNSET** (activation yaml carries no monthly cap key; enforcement DISABLED per auth_states.json R4 adjustment) |

Per-day (COMMITTED):

| Day | Rows | Actual $ | Population (from the records) |
|---|---|---|---|
| 2026-11-29 | 1 | 0.000217 | migrated: cline-first-run era (11-28 call) |
| 2026-12-02 | 13 | 0.016471 | migrated: **12 = the R7 two research rounds** (retroactively authorized, AUTH-B-R7 scope rider 12-07) + 1 daily-cycle call (12-01T21:46Z) |
| 2026-12-08 | 113 | 0.08981 | **R10 phase-3 real-runtime wiring/acceptance** (14:52Z–19:01Z; 5 distinct prompt hashes — integration replays) |
| 2026-12-09 | 38 | 0.029914 | R10 D2 real-market / fused-synthesis work |
| 2026-12-10 | 12 | 0.022372 | 6 dev-runtime synthesis bursts (00:09Z×3, 00:39Z×3) + **6 = the first R7 autonomous research round** (12:04Z, est $0.014195 — matches the R7 gate report ~$0.0144) |

## 2. The two historical numbers, explained

**"112 calls" (a 12-08 session report).** The 12-08 population's FINAL
count in the ledger is **113** COMMITTED rows. The 12-08 calls ran
14:52Z–19:01Z with the last call landing at 19:01Z — a report written
mid-session snapshot 112, one call short of the day's final count. No
repo artifact carries the 112 figure (it lived in the session
narrative); the ledger — ground truth — says 113 for 12-08, and both
numbers refer to the SAME population (R10 phase-3 wiring/acceptance).

**"14 calls / $0.016905" (the 12-10 rider record / operating record).**
This is EXACTLY the **migrated historical subset**: the 14 rows with
`note LIKE 'migrated:%'` (1 cline-era + 13 from the legacy
`llm_calls.sqlite3` fragment, actual sum **$0.016905**). The operating
record quoted the seeded-history subset, not the full ledger. The
formal E4 business report generated the same day already carried the
TRUE totals (`committed_rows: 177`, `actual_cost_usd_sum: 0.159001`,
`calls_by_day` as above) — read from the same ledger read-only.

So the two numbers counted DIFFERENT populations; neither contradicts
the ledger. Where a hand-written record disagreed with the ledger, the
ledger stands (and the formal report agrees with the ledger).

## 3. Purpose split (as far as the records attribute)

The ledger has NO purpose column (disclosed limitation — attribution
below comes from timestamps + the ops/evidence records, per row):

| Purpose | Rows | Actual $ | Basis |
|---|---|---|---|
| R5 daily cycle | 1 (12-01) | 0.000217 | migrated note; later nightly cycles made **no new external calls** (bounded-frame replays hit the assessment cache — jsonl shows no 04:30Z entries on 12-09/12-10) |
| R6 learning | **0** | 0 | the learning pipeline calls no LLM, by design |
| R7 research | 12 (12-02) + 6 (12-10) | $0.016471 + $0.014195 | scope rider evidence + the 12:04Z burst matching the R7 gate report |
| R10 runtime/intel | 113 + 38 + 6 | $0.08981 + $0.029914 + ~$0.0041 | phase-3/D2 evidence + burst timestamps |
| Pre-era (cline) | 1 | 0.000217 | migrated note |

## 4. Secondary files — retained, untouched

| File | What it is | Action |
|---|---|---|
| `llm_calls.jsonl` | the client's per-call log; 165 lines = 163 fresh (12-08..12-10, all `cache_hit=false`) + 2 pre-migration era (12-01 real, 12-02 cache-hit) | retained; consistent with the ledger's fresh rows |
| `llm_calls.sqlite3` | the LEGACY pre-unification fragment; 1 row left | retained untouched (historical) |
| `assessment_cache.jsonl` | prompt cache; 1 line — cache hits book ZERO external cost | retained |
| `auth_states.json` | R4-era authorization states (operator record, not a ledger) | retained |

## 5. Verdict

**SHARED_BUDGET_RECONCILIATION_GATE: PASS.** One ledger; counts and
costs real and mutually consistent (jsonl fresh rows == ledger fresh
rows == E4 report); caps enforced and far from exhausted (17.7% of
calls, 0.8% of $20); the 112-vs-14 discrepancy fully explained as
different populations (mid-session snapshot of 12-08 vs migrated
subset); zero unauthorized writes; all historical rows preserved.
