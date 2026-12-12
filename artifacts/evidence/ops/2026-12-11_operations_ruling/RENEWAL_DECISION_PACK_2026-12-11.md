# AUTH-A / AUTH-C renewal — minimal decision pack (2026-12-11 refresh)

Status: **materials only — nothing is self-granted**. Operations continue
under the existing terms through 2026-12-31. This pack is the minimal
decision material promised by the 2026-12-11 supplementary authorization §5:
renewal verification completed centrally, submitted before 2026-12-20.

## 1. Decision requested (one line)

Renew the unchanged scopes (below) past 2026-12-31 for a chosen window:
**3 months (→2027-03-31) / 6 months (→2027-06-30) / 12 months (→2027-12-31)**,
by operator signature on the same scope record. No scope change is proposed.

## 2. Scopes today (verbatim from RENEWAL_MIN_MATERIALS_2026-12-10.md + updates)

| Authorization | Scope | Window | Usage to date (12-11 evening) |
|---|---|---|---|
| AUTH-A (continuous, AUTH-A-CONTINUOUS-20261130) | SPY/QQQ daily bars, ≤6 GET/trading-day | through 2026-12-31 | ledger 10 rows; 12-11: 0/6 spent (`C:\shutu\state\market_data\daily_requests.sqlite3`); every day ≤6 |
| AUTH-A-RT batch-2 (stream) | IEX 1-min stream, 18-ETF watch pool | per signed record | production runtime since 12-10; today 0 transport errors / 0 reconnects; healthy at close |
| AUTH-C (unattended ops) | nightly chain, scheduling, cockpit, state roots under `C:\shutu` | rider chain through 2026-12-31 | scheduler-fired production days 12-07…12-11; **12-11 D-0 first NORMAL COMPLETED (all 12 stages exit 0)** |
| DeepSeek (AUTH-B) | ONE shared ledger, 1000 calls / $20 total, monthly cap UNSET | through the caps | 168 calls / $0.144668 — 1.7% / 16.8% of caps |
| AUTH-B-R7 (rider 12-10) | autonomous research under the shared budget | rides AUTH-B | registry 40 hypotheses / 20 experiments |

## 3. Forward-session count (§5 evaluation threshold honesty)

**1 real on-time forward session** (2026-12-11 D-0 NORMAL COMPLETED, 21:30Z).
The 12-07…12-11 morning runs are honestly labeled CATCHUP and do not count.
The ≥20-session evaluation threshold is 19 sessions away; **no effectiveness
claim is implied or possible at N=1**.

## 4. Incidents since last materials (12-10)

- 12-11 06:30 morning run PARTIAL(7) — root cause (pre-fix books missing
  `exec.broker_event_seq`) repaired on disk ~10:53 (2171256), replayed exit 0;
  tonight's D-0 ran COMPLETED. Resolved.
- 12-11 ShutuR10Runtime pin-gap (task pinned be31a1f vs frozen 93e889b) —
  found by midday recon, closed 23:48 by the pre-authorized controlled
  switchover; all three formal tasks now consistent with the frozen tree.
  Resolved.
- BLS 403 vendor-side egress denial — external, honest BLOCKED_ACCESS, not
  a system defect. BEA key rotation remains an operator item per the A4
  runbook. No security events, no budget breaches, no unauthorized writes.

## 5. Expiry discipline (unchanged)

If renewal is NOT signed by 2026-12-31: the nightly chain and R10 runtime
stop collecting NEW authorized data at expiry — the wrapper's AUTH scope
check refuses dates outside the signed window (AUTH_SCOPE_NOT_COVERED,
fail-closed, verified in wrapper tests). Nothing runs past expiry silently.

## 6. What the operator needs to do

One decision (window choice) + one signature on the scope record. The
verifier (`ShutuOpsVerifier`, registered 12-11) reminds automatically:
WARN at ≤14 days, ANOMALY when expired — this pack is the decision material
that reminder points to.
