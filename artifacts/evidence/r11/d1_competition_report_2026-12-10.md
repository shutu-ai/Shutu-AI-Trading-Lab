# R11 D1 — group competition report (2026-12-10)

Books = `C:\shutu\state\shadow` subdirectories containing `daily_state.json` (read-only aggregation; deterministic given the state files).

## Per-book comparison

| book | group | sessions | first | last | cum return | ann. return | max DD | filled legs | halted | last target |
|---|---|---|---|---|---|---|---|---|---|---|
| B1_buy_hold_50_50 | reference_buy_hold | 6 | 2026-12-01 | 2026-12-08 | -2.75% | -75.50% † | -3.29% | 2 | no | QQQ 0.5000, SPY 0.5000 +cash 0.0000 |
| core_satellite_70_30 | A_fixed_quant | 6 | 2026-12-01 | 2026-12-08 | -2.61% | -73.58% † | -3.02% | 2 | no | QQQ 0.3500, SPY 0.6500 +cash 0.0000 |
| learning_blend | C_adaptive | 6 | 2026-12-01 | 2026-12-08 | -1.81% | -60.08% † | -2.04% | 2 | no | QQQ 0.1640, SPY 0.5508 +cash 0.2852 |
| vol_target_10 | A_fixed_quant | 6 | 2026-12-01 | 2026-12-08 | -1.35% | -49.63% † | -1.44% | 1 | no | SPY 0.5994 +cash 0.4006 |

† geometric annualization over very few periods — an extrapolation (LOW_SESSION_COUNT), not a forecast.

## Group mapping & fairness

| group | books present | caveat |
|---|---|---|
| A_fixed_quant | core_satellite_70_30, vol_target_10 | Fixed quantitative allocation books. Fair to compare against the other present groups on common sessions: same initial capital, same paper-execution and recorded-equity marking conventions. |
| B_c3_bridged | - | MISSING today — NOT fabricated. The ops-chain DailyWorkflow state (see ops_chain_state_observation) shares the state schema but is not an ops-activated competing book; its recorded cycles show plain router decisions, not C3-bridged ones. No Group B metrics are produced until such a book exists. |
| C_adaptive | learning_blend | Adaptive (learning-driven) book. Fair to compare against Group A on common sessions under the same conventions; adaptive weights make later-session divergence the treatment effect being observed. |
| reference_buy_hold | B1_buy_hold_50_50 | Buy&hold benchmark. Reference line only — not a competition group; no fairness claims attach to it. |
| unmapped | - | Book present in the state root but not declared in GROUP_MAP — shown for completeness, excluded from group-level claims. (none present this run) |

### Comparison fairness (derived)

- common sessions across readable books: 6 (2026-12-01 .. 2026-12-08)
- initial cash equal across books: True
- A-vs-C comparison verdict: VALID on common sessions (same initial capital, same paper-execution and recorded-equity marking conventions)
- latest recorded session across books: 2026-12-08
- caveat: Books are isolated state directories sharing one mock account id; executions are paper fills (PAPER: order-id prefix) — no real broker or funds involved.
- caveat: Equity is the recorded per-cycle mark; where positions are open it is cross-checked against exec cash + tracker_prev_closes marks (per book: last_equity_crosscheck).
- caveat: Recorded data_quality/source_mode flags (per book: data_quality_observed) mark these as exploratory records — not forward-performance claims.

### Ops-chain state (observed, NOT a group)

- path: `C:\shutu\state\daily_r4\daily_state.json` — read_ok: True
- last recorded cycle: 2026-12-08 strategy=ma_cross_trend allocation={} cash_weight=1.0 open_positions=[]
- R5 DailyWorkflow ops-chain state — same state schema as the books, but it is the chain's own book, not an ops-activated competing book; therefore NOT counted as Group B (the missing group is reported, not fabricated).

### Honest nulls & exclusions

- none — every requested field derived from records

### Honesty notes

- Every number above traces to a recorded field in a daily_state.json; nothing is extrapolated beyond the recorded series.
- Fields that cannot be derived are null with a *_null_reason / read_error — absence is reported, never filled.
- Group B (C3-bridged decisions) is deliberately absent; see ops_chain_state_observation and the B_c3_bridged caveat.
