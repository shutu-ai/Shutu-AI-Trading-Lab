# REALTIME_STREAM_OFFLINE_GATE evidence — 2026-12-08

- Generated: 2026-12-08T10:55:53.293695+00:00 (UTC), from an actual scenario run.
- **OFFLINE SIMULATION** — scripted transports; no network, no vendor
  contact, no authorization consumed. Never cite this as a live run.
- SDK lock: alpaca-py==0.45.0 (verify_sdk_lock passed).
- Dev state root (DevStateRoot-enforced, repo-relative): `artifacts/r10_state`.
- Calendar supply: gate-scenario-v1 (2026-12-01..2026-12-31).

## Day 1 (2026-12-07) — reconnect + duplicate + late revision + premature + future frame + sweep repair

- Session: 2026-12-07T14:30:00+00:00..2026-12-07T21:00:00+00:00
- Stream stats: connects=2, reconnects=1, auth_timeouts=0, messages=410
- Monitor: bars_ingested=400, duplicates=2, revisions=2, premature/future refused=2, malformed refused=0
- Coverage after close sweep: expected=390, covered={'SPY': 390, 'QQQ': 390}, backfilled=380 (2 REST intents), still_missing={'SPY': 0, 'QQQ': 0}
- Checkpoint watermarks: {'QQQ': '2026-12-07T17:50:00+00:00', 'SPY': '2026-12-07T17:50:00+00:00'}

## Day 2 (2026-12-08) — cross-day recovery from checkpoint

- Restored from checkpoint: True
- Coverage after close sweep: expected=390, covered={'SPY': 390, 'QQQ': 390}, backfilled=200, still_missing={'SPY': 0, 'QQQ': 0}

## A3 integration — aggregation and completeness over both days

- SPY aggregated bucket counts: {'5m': 156, '15m': 52, '30m': 26, '60m': 12} (60m buckets align to clock hours; each day's incomplete open-hour bucket is dropped — incompleteness is reported, never fabricated).
- Completeness (per symbol per day):

| symbol | day | expected | present | missing |
|--------|-----|----------|---------|---------|
| SPY | day1 | 390 | 390 | 0 |
| SPY | day2 | 390 | 390 | 0 |
| QQQ | day1 | 390 | 390 | 0 |
| QQQ | day2 | 390 | 390 | 0 |

JSON run record: `gate_summary_2026-12-08.json` (same directory).
