# MULTISOURCE_ADAPTER_GATE evidence — 2026-12-08

- Generated: 2026-12-08T12:49:21.317587+00:00 (UTC), from an actual scenario run.
- **OFFLINE SIMULATION** — recorded/synthetic fixtures; no network, no real
  fetch, zero real ingestion. Never cite this as a live run.
- Dev state root (repo-relative): `artifacts/r10_state`.

## Per-source coverage (executor matrix)

| source | status | converted | refused | REST intents |
|---|---|---|---|---|
| fed_press | OK | 2 | 0 | 1 |
| gdelt_doc | OK | 1 | 0 | 1 |
| edgar | OK | 1 | 0 | 1 |
| bls_bd | NOT_AUTHORIZED | 0 | 0 | 0 |
| bea_api | NOT_AUTHORIZED | 0 | 0 | 0 |
| alpaca_news | NOT_AUTHORIZED | 0 | 0 | 0 |

## Event store integration

- Stored events: 4 — sources: ['edgar', 'fed_press', 'gdelt_doc']
- LLM transmission by source: {'fed_press': True, 'gdelt_doc': False, 'edgar': True}
  (Fed-only LLM scope; gdelt metadata transmission-refused)
- Re-append dedup check: {'before': 4, 'after': 4}
- Identity separation: real GDELT events carry `gdelt_doc`; `gdelt_sim`
  never enters the real path (executor gate: SOURCE_IDENTITY_MISMATCH).
- BLS/BEA/Alpaca News: registered, honestly `NOT_AUTHORIZED`, zero wire.

JSON run record: `multisource_gate_summary_2026-12-08.json` (same directory).
