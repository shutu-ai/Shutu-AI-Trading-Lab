# R10 ROUND-3 REAL_RUNTIME_WIRING evidence

- generated_at: 2026-12-08T14:07:16.546407+00:00
- directive: R10 真实业务启动与持续运行授权书 2026-12-08 (§2/§3/§5/§6/§7)

## §2 blocker → artifact → test → status

### 实际SDK运行循环及异步回调
- artifact: `apps/market_gateway/alpaca_real_factory.py (RealSdkBridge: daemon run-thread + coroutine handlers + queue handoff)`
- pinning tests: `tests/r10_stream/test_alpaca_real_factory.py`
- status: **DEV_READY** — offline-verified against installed alpaca-py 0.45.0 (construction + introspection); real connection operator-gated

### 真实订阅回执及迟到分钟Bar更新
- artifact: `_AckCapturingStockDataStream._dispatch capture; T=subscription cumulative ack → receipts; updatedBars (T=u) → kind=correction`
- pinning tests: `test_receipts_parse_from_server_ack / test_bridge_offline_happy_path`
- status: **DEV_READY** — receipts come from the SERVER ack (never the request); timeout → SUBSCRIPTION_MISMATCH fail-closed

### 授权valid_from、valid_until及撤销的持续校验
- artifact: `AdapterAuthorization.validate (+valid_from) + AuthorizationGuardTransport (cadence re-validation) + TERMINAL_TRANSPORT_REASONS`
- pinning tests: `tests/r10_stream/test_auth_guard_transport.py`
- status: **DEV_READY** — expiry/revocation MID-SESSION stops fail-closed; naive clocks refused

### 429计数在启动、重连及运行期间持续有效
- artifact: `_Four29Ledger (persisted, reload-before-read) + adapter poll re-derives the stop from the DAY count`
- pinning tests: `test_restart_restores_checkpoint_and_429_ledger`
- status: **DEV_READY** — day state survives restart/reconnect; ≥3/UTC-day → auto-disconnect

### REST与WebSocket各自遵守对应停止条件
- artifact: `apps/r10_runtime/runtime.py module isolation (stream terminal stop ≠ source stop; per-source auth expiry stops only that source)`
- pinning tests: `test_source_auth_expiry_stops_only_that_source / test_stream_blocked_env_keeps_sources_running`
- status: **DEV_READY** — module stops are independent and reported separately

### 真实信息源授权记录绑定
- artifact: `apps/info_gateway/source_authorization.py (SourceAuthorization: source/interface host+path/category/term/purpose/day cap) + executor per-fetch revalidation; bare-string path REMOVED`
- pinning tests: `tests/r10_sources/test_source_authorization.py / test_executor_refuses_bare_string_activation`
- status: **DEV_READY** — SOURCE_AUTH_INCOMPLETE / SOURCE_AUTH_INTERFACE_MISMATCH fail-closed

### 每个真实网络请求均经过主机、路径、频率及预算门
- artifact: `apps/info_gateway/real_http.py (HttpGate host+path allowlist, build-time interface binding) + executor rate gate + persisted day ledger (directive §4 caps: fed 400 / gdelt 100 / edgar 100)`
- pinning tests: `tests/r10_sources/test_real_http.py / test_directive_caps_pinned`
- status: **DEV_READY** — gates fire BEFORE any transport call (zero-wire refusal)

### 独立进程运行、退出及恢复
- artifact: `apps/r10_runtime/runtime.py (R10Runtime tick + heartbeat.json + STOP/STOP_ALL stopfiles + checkpoint/ledger recovery) + scripts/run_r10_runtime.py CLI`
- pinning tests: `tests/r10_runtime/test_runtime.py`
- status: **DEV_READY** — no agent-session dependency; STOP_ALL disables future instances

## §5 real DeepSeek (AUTH-B-R10)

- artifact: `src/trading_lab/intel/real_llm_adapter.py` + `configs/provider_activation_r10.yaml` (budget $20 / 1000 calls / monthly UNSET — the ONE shared global ledger `C:\shutu\state\llm\budget.sqlite3`)
- pinning tests: `tests/r10_intel/test_real_llm_adapter.py`
- status: **DEV_READY** — Fed-only scope gate before cache; real calls trigger only on significant events (low-frequency)

## §6 first real run (REALTIME_FIRST_CONNECTION_GATE)

- acceptance status from THIS machine's actual run: **BLOCKED_ENV**
  - BLOCKED: credentials: APCA_API_KEY_ID is not set in the environment (value-blind)
  - BLOCKED: credentials: APCA_API_SECRET_KEY is not set in the environment (value-blind)
  - BLOCKED: authorization_record: no signed record supplied

## operator-gated items (NOT claimable by code)

- Alpaca stream credentials (APCA_API_KEY_ID/SECRET): absent on this machine — operator/account-owner action (AUTH-A-RT application READY_FOR_SUBMISSION; §3 账户所有者确认 pending)
- Signed AUTH-A-RT stream authorization record on disk: not yet supplied — the acceptance harness refuses BLOCKED_ENV

## offline runtime tick (actual run)

- stream_state: `BLOCKED_ENV: no stream credentials (missing APCA_API_KEY_ID, APCA_API_SECRET_KEY)`
- heartbeat_written: True
- view_written: True

## honesty (directive §12)

- DEV_READY ≠ REAL_CONNECTION_VERIFIED — nothing here claims a real connection, real ingestion or proven research effectiveness.
- Every row above is pinned by a running test in this branch.