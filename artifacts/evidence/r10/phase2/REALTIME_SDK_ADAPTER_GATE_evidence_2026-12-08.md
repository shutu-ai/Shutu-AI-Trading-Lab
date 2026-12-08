# REALTIME_SDK_ADAPTER_GATE evidence — 2026-12-08

- Generated: 2026-12-08T12:40:51.397086+00:00 (UTC), from an actual scenario run.
- **OFFLINE SIMULATION** — fake SDK; no network, no real connection,
  no authorization consumed. Never cite this as a live run.
- SDK lock: alpaca-py==0.45.0 (verify_sdk_lock passed).
- Dev state root (repo-relative): `artifacts/r10_state`.

## Adapter-in-loop session (real adapter class, fake SDK)

- Day 1 (2026-12-08): stream stats {'connects': 1, 'reconnects': 0, 'messages': 22}
- Monitor: bars_ingested=20, revisions=1, duplicates=0, premature=0, malformed=0
- Late correction (same minute-open t) became a slot REVISION — no phantom slots.
- Close sweep: expected=390, covered={'SPY': 390, 'QQQ': 390}, backfilled=760 (2 REST intents).
- Session end closed the SDK transport: True
- Checkpoint watermarks: {'QQQ': '2026-12-08T14:40:00+00:00', 'SPY': '2026-12-08T14:40:00+00:00'}

## Day 2 (2026-12-09) — process restart, cross-day recovery

- Restored from checkpoint: True ({'QQQ': '2026-12-08T14:40:00+00:00', 'SPY': '2026-12-08T14:40:00+00:00'})
- Bars ingested: 12; coverage {'SPY': 390, 'QQQ': 390} after sweep (backfilled 768).

## Authorization refusal matrix (each refuses BEFORE any SDK use)

| gate | reason |
|---|---|
| expired | AUTH_EXPIRED |
| revoked | AUTH_REVOKED |
| scope_widen | SCOPE_VIOLATION |
| receipt_mismatch | SUBSCRIPTION_MISMATCH |
| four29_daily | FOUR29_DAILY_STOP |

JSON run record: `adapter_gate_summary_2026-12-08.json` (same directory).
