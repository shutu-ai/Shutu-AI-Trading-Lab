# AUTH-B-R7 rider — R7 autonomous research scope granted by the Wave-2
# directive (2026-12-10)

> Sanitized in-repo record. The ops-side original is
> `C:\shutu\state\AUTH-B-R7_rider_2026-12-10_wave2_directive.md`.
> Signing instrument: the account owner's R11 Wave-2 directive
> ("Production Activation & Autonomous Business Loop", delivered
> 2026-12-10), §1: "如 AUTH-C 明确要求新的操作员签署，本指令替代该签署"
> (where an authorization requires a fresh operator signature, this
> directive substitutes it). The 12-07 audit left R7 real-LLM research
> PAUSED pending exactly such a rider
> (`2026-12-07_defect_closure/AUTH_B_R7_scope_audit.md`); the 12-07
> adjudication's Option B (history-only, scope stays Fed-only, pause
> maintained) is hereby superseded by the directive's §3 mandate.

## What is granted (forward, from 2026-12-10)

1. R7 autonomous research cycles (`scripts/run_r7_ai_cycle.py`,
   `scripts/run_r7_research_cycle.py`) may make REAL DeepSeek calls for
   research hypothesis generation and validation — the Fed-press-only
   scope restriction on R7 RESEARCH prompts is lifted.
2. Normal Fed press-release information analysis (the daily chain's
   licensed info path) is unchanged and remains authorized.
3. Everything else in the LLM envelope is UNCHANGED:
   - ≤ 1000 calls, hard cap $20.00 total (ledger-enforced, shared with
     the daily chain — `C:\shutu\state\llm\budget.sqlite3`);
   - monthly cost cap stays DISABLED (as per AUTH-C 回执);
   - value-blind key handling, DATA-FENCE prompt sanitation, strict
     fail-closed output parsing (the gateway's four defense lines);
   - AI outputs are confined to the research DSL (closed vocabulary,
     bounded parameters). NO AI-generated code is executed anywhere;
     NO order/risk authority; NO holdout access; NO paper-write
     expansion.
4. Research cadence discipline (directive §3): event/schedule driven
   only — NOT_DUE / NO_NEW_EVIDENCE / INCONCLUSIVE are legal outcomes;
   no forced daily hypothesis generation; no unbounded re-triggering of
   the same research event; failed research is recorded honestly;
   validated candidates enter the shadow competition queue and NEVER
   replace production strategies directly.

## What this rider does NOT change

- LIVE_TRADING=PROHIBITED; LIVE_CAPITAL_EXPOSURE=0; HOLDOUT=SEALED.
- AUTH-A market-data authorization (≤6 GET/trading-day, SPY/QQQ, to
  2026-12-31) and its per-day ledger.
- AUTH-C stop conditions and the 2026-12-31 authorization horizon
  (renewal remains a separate operator decision before expiry).
- The M2 audit ledger and the registry's hash chain (append-only).
- `C:\shutu\secrets\provider_activation.yaml` stays BYTE-UNTOUCHED
  (original-document discipline, same pattern as the 2026-12-06 PS7
  rider: the signed original is never edited; a rider supplement
  carries the change). Its Fed-only scope line therefore remains as
  written history; THIS rider supplements it forward for R7 research
  prompts only. A future operator may consolidate the two documents
  into the activation file at their discretion.

## Ledger state at grant time (2026-12-10, read-only audit)

- 14 recorded calls, $0.016905 spent of $20.00 (migrated rows carry
  per-row provenance; see the 12-07 audit's three-way reconciliation).
- Remaining envelope at grant: 986 calls / ~$19.98.

## Provenance

- Superseded adjudication: `artifacts/evidence/ops/2026-12-07_defect_closure/`
  (CLOSURE_REPORT.md §5 裁决项 3 → Option B) — superseded by this rider.
- Granting instrument: R11 Wave-2 directive §1 (authorization list),
  §3 (R7 autonomous research), §11 (engineering discipline).
- Recorded by: Claude Code (operator delegate) executing the directive,
  2026-12-10. The directive text is retained verbatim in the session
  record; this file is its authorization fingerprint for audit.
