# AUTH-A / AUTH-C renewal — minimal materials (directive §11)

Prepared 2026-12-10, BEFORE the 2026-12-31 expiry. Nothing here extends
any authorization: operations continue under the existing terms until
expiry, and any post-31-12 run requires the operator's renewed
signature on these same scopes.

## What authorization covers today

| Authorization | Scope | Window | Usage to date (12-10) |
|---|---|---|---|
| AUTH-A (continuous, AUTH-A-CONTINUOUS-20261130) | SPY/QQQ daily bars, ≤6 GET/trading-day | through 2026-12-31 | 9 ledger rows, every day ≤6/2 spent (`C:\shutu\state\market_data\daily_requests.sqlite3`) |
| AUTH-A-RT batch-2 (stream) | IEX 1-min stream, 18-ETF watch scope (`existing`+`added`), feed iex | per signed record | production runtime from 12-10 |
| AUTH-C (unattended ops) | the nightly chain, scheduling, cockpit, state roots under `C:\shutu` | 2026-12-05 rider chain through 2026-12-31 | 4+ consecutive scheduler-fired production days (12-07..12-10 exit 0) |
| DeepSeek (AUTH-B) | ONE shared ledger, 1000 calls / $20 total, monthly cap UNSET | through the caps | 177 calls / $0.159001 actual (audit: SHARED_BUDGET_RECONCILIATION_2026-12-10.md) |
| AUTH-B-R7 (rider 12-10) | autonomous research under the shared budget | rides AUTH-B | 1 autonomous round (6 calls, $0.0142), registry 40 hypotheses / 20 experiments |

## What the renewal decision needs (smallest honest package)

1. **Scope unchanged?** — the same three scopes (SPY/QQQ daily + stream
   watch pool + unattended ops + shared DeepSeek budget) simply
   extended past 2026-12-31. Evidence of lawful use under the current
   terms: the four bullets above + the wave-2 gates report.
2. **Forward-session count** — at renewal time the fair-competition
   books will carry N real forward sessions (OBSERVING); no
   effectiveness claim is implied (≥20 sessions is only the first
   observation threshold).
3. **Incidents** — none (no security events, no budget breaches, no
   unauthorized writes; BLS 403 remains an honest external block; BEA
   rotation status tracked separately).
4. **Expiry discipline** — if renewal is NOT signed by 2026-12-31: the
   nightly chain and R10 runtime must stop collecting NEW authorized
   data at expiry (the wrapper's AUTH scope check already refuses
   dates outside the signed window — AUTH_SCOPE_NOT_COVERED is a
   fail-closed stop, verified in the wrapper tests).

Prepared as material only — no renewal is self-granted.
