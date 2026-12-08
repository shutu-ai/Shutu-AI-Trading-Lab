# R10 Phase 3 — Real Runtime Wiring (真实运行最后接线)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline execution continues per rounds 1–3 precedent). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Close every §2 real-run blocker so R10 can actually run: real alpaca-py SDK factory + async→sync bridge (verified against the installed alpaca-py 0.45.0 surface, not only custom mocks), continuous authorization validation (valid_from/valid_until/revocation), structured source authorization records (source/interface/category/term/purpose — never a bare non-empty string), real HTTP executors behind host/path/rate/budget gates, the real DeepSeek synthesis path on the shared global budget, a unified R10 runtime process with stop/recovery, and the short-window real-connection acceptance harness — `DEV_READY` until operator credentials + signed activation land.

**Architecture:** The round-2 `AlpacaDataStreamAdapter` keeps its sync `StreamTransport` surface unchanged; a new real factory wraps `alpaca.data.live.stock.StockDataStream` in a bridge object implementing exactly the fake surface (per-symbol `subscribe_bars(handler, symbol, feed)`, `subscription_receipts()`, `next_frame()`, `close()`), bridging the SDK's asyncio callbacks onto a thread-safe queue. `ReconnectingStream` gains terminal-stop classification for authorization refusals. B-line executors bind a structured `SourceAuthorization` re-validated on every fetch and fetch through an `HttpGate` host/path allowlist. C-line synthesis gains a `RealLLMAnalyzer` adapting `CostedDeepSeekClient.complete()` to the `analyze()` protocol, Fed-only scope. The runtime composes A/B/C/D in one independent process with heartbeat + stopfile control under the R10 state root.

**Tech Stack:** alpaca-py==0.45.0 (locked; `verify_sdk_lock()`), stdlib urllib/threading/queue/asyncio, pydantic contracts, pytest — no network in any test; the real SDK is exercised offline by construction + introspection only, connection happens solely in the operator-run acceptance harness.

**Spec:** user directive 2026-12-08 (R10 真实业务启动与持续运行授权书, §1–§12) + master plan `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md`.

## Global Constraints

- `LIVE_TRADING=PROHIBITED`; `PAPER_WRITE=NOT_AUTHORIZED`; `Holdout=SEALED`; production `C:\shutu` zero-write; existing ShutuDailyRun production task untouched.
- alpaca-py stays locked at 0.45.0 (`verify_sdk_lock()` gates every real construction).
- No network in tests: the real SDK is verified by construction + signature introspection against the installed package; real HTTP fetch callables are tested with injected transports; real connection happens only when the operator runs the acceptance harness with credentials present.
- LLM: DeepSeek=ENABLED, `monthly_cap_usd=UNSET`, total budget `$20`, total calls `1000` — the ONE shared global ledger (`budget.sqlite3`); no second ledger. Fed-only transmission scope until per-source license verification lands; FRED/ALFRED stays paused.
- Rate/budget caps (directive §3/§4, superseding earlier drafts): stream = 1 WS connection, REST ≤120/min, ≤2000/UTC-day incl. failures; sources = fed_press 400/day, gdelt_doc 100/day, edgar 100/day, bls_bd 20/day, bea_api 20/day, alpaca_news 100/day (license pending → blocked).
- Credentials only from environment variables; key values are never logged, echoed, or committed.
- Code planes: `apps/market_gateway/` (A), `apps/info_gateway/` (B), `src/trading_lab/intel/` (C), `apps/r10_runtime/` + `cockpit/` (D). Nothing under `contracts/security/validation/backtest` changes. Cockpit keeps flat-import discipline (no new intra-cockpit imports).
- Evidence honesty: `DEV_READY` ≠ `REAL_CONNECTION_VERIFIED`; unrunnable checks are labeled `BLOCKED_ENV`, never claimed.

## Review Focus

1. **Subscribe ack arrives late or partially** — the adapter cross-checks receipts immediately; a reasonable person expects a bounded wait for the vendor's server ack, then fail-closed `SUBSCRIPTION_MISMATCH` — never a silently running half-feed. → Task R1 `test_receipt_timeout_fails_closed`.
2. **The SDK run-thread dies silently** — polls would return `None` forever and the session would read a quiet stale feed as healthy. A reasonable person expects thread liveness to surface as a session-visible failure, triggering recovery, not an eternal quiet feed. → Task R1 `test_run_thread_death_surfaces`.
3. **Naive or drifted clock extends a grant** — authorization validated against a naive datetime or wrong zone silently stretches validity past `valid_until`. A reasonable person expects naive clocks refused and window math anchored in UTC. → Task R2 `test_naive_clock_refused_guard` (and the executor-side twin in R3).
4. **Structurally valid record bound to the wrong interface** — a Fed record whose `interface_host` is pointed at GDELT would pass any "non-empty" check. A reasonable person expects `SOURCE_AUTH_INTERFACE_MISMATCH` fail-closed at fetch time. → Task R4 `test_fetcher_refuses_interface_mismatch`.
5. **LLM scope creep through the cache** — an unlicensed event must never reach the model or the reply cache, including via a cached reply keyed by content hash. A reasonable person expects the scope check to run BEFORE any cache lookup. → Task R5 `test_scope_check_precedes_cache`.

---

### Task 1: (R1) Real alpaca-py SDK factory + async→sync bridge (offline-verified against the installed 0.45.0)

**Files:**
- Create: `apps/market_gateway/alpaca_real_factory.py`
- Test: `tests/r10_stream/test_alpaca_real_factory.py`

**Interfaces:**
- Consumes: the adapter's fake-SDK surface (`apps/market_gateway/alpaca_stream_adapter.py` — per-symbol `subscribe_bars(handler, symbol, feed)`, `subscription_receipts() -> dict[str, list[str]]` keyed `"bars"`, `next_frame() -> dict | None`, `close()`); installed `alpaca.data.live.stock.StockDataStream` (verified surface: `__init__(api_key, secret_key, raw_data, feed, websocket_params, url_override, data_timeout)`; `subscribe_bars(handler: Callable[[Bar|Dict], Awaitable[None]], *symbols: str)`; `subscribe_updated_bars(...)` same shape; `run()/stop()/close()`); `verify_sdk_lock()`.
- Produces:
  - `real_sdk_stream_factory(*, api_key_env="APCA_API_KEY_ID", secret_key_env="APCA_API_SECRET_KEY", feed="iex", receipt_timeout_s: float = 15.0, sdk_constructor: Callable[..., Any] | None = None) -> Callable[[], RealSdkBridge]` — missing env var → `AdapterRefused("CREDENTIALS_MISSING", ...)` at factory-call time (value-blind). Default `sdk_constructor` builds `_AckCapturingStockDataStream(api_key, secret, raw_data=True, feed=feed)`; tests inject a fake constructor.
  - `RealSdkBridge` (implements the adapter surface): adds `"kind"` to raw vendor dicts (`"bar"` for minute bars, `"correction"` for the updated-bars channel, `"error"` for vendor errors); `subscribe_bars(handler, symbol, feed)` validates `feed == "iex"` then registers coroutine handlers (the real SDK's `_ensure_coroutine` requires coroutine functions) and starts `run()` in a daemon thread on first subscribe; `subscription_receipts()` returns symbols from SERVER ack frames captured by the `_AckCapturingStockDataStream` hook, bounded-waiting up to `receipt_timeout_s` for the ack to arrive (never echoes the request as the receipt); `next_frame()` pops the thread-safe queue (None when empty); thread liveness checked on every `next_frame()` — a dead run-thread yields `{"kind": "error", "code": "RUN_THREAD_DEAD"}` once, then keeps raising via the queue-drain path so the session recovers, never a silent `None` forever; `close()` stops thread + `client.stop()`/`client.close()`, idempotent.
- Introspection pin (SDK drift fails loudly offline): a test asserts the installed `StockDataStream` exposes exactly the members the bridge uses (`subscribe_bars`, `subscribe_updated_bars`, `run`, `stop`, `close`, and the ack-capture hook selected at implementation from the 0.45.0 `DataStream` internals — recorded in the ledger as a Ruling with the hook's name).

- [ ] **Step 1: Write the failing tests** (`tests/r10_stream/test_alpaca_real_factory.py`): (a) `test_factory_requires_credentials_env` — absent env → `AdapterRefused` `CREDENTIALS_MISSING`, no key value in the message; (b) `test_installed_sdk_surface_pin` — introspection asserts the members above on the REAL installed class; (c) `test_bridge_offline_happy_path` — fake constructor's client delivers 2 raw bar dicts + 1 updated-bar dict → `next_frame()` yields kind `bar`, `bar`, `correction` with vendor keys preserved; (d) `test_bridge_handlers_are_coroutine_functions` — the handler object registered on the client is a coroutine function (`inspect.iscoroutinefunction`); (e) `test_receipts_come_from_server_ack` — synthetic ack naming bars `["SPY","QQQ"]` → receipts; (f) `test_receipt_timeout_fails_closed` — no ack within timeout (clock-injected short timeout) → `subscription_receipts()` returns no `"bars"` symbols → driving the round-2 adapter through it raises `AdapterRefused("SUBSCRIPTION_MISMATCH")` and the adapter closed the bridge; (g) `test_run_thread_death_surfaces` — fake client's `run()` returns immediately → `next_frame()` yields the `RUN_THREAD_DEAD` error frame instead of `None`; (h) `test_close_idempotent_and_stops_thread`; (i) `test_feed_other_than_iex_refused` at the bridge; (j) `test_adapter_end_to_end_with_bridge` — the round-2 `AlpacaDataStreamAdapter` driven by the bridge over the fake client: bars flow, correction maps to revision in the collector.
- [ ] **Step 2: Run to verify FAIL** — `.venv/Scripts/python.exe -m pytest tests/r10_stream/test_alpaca_real_factory.py` (module absent). Expected: FAIL (collection error).
- [ ] **Step 3: Implement** `alpaca_real_factory.py` — introspect 0.45.0 `DataStream` internals for the ack-capture hook, ledger the choice. Approach: `queue.Queue` handoff from coroutine handlers; `threading.Thread(daemon=True)` running `client.run()`; ack capture by subclassing with the discovered hook.
- [ ] **Step 4: Run to verify PASS** (10/10) + regression `tests/r10_stream` all green.
- [ ] **Step 5: Commit** — `feat(r10): real alpaca-py SDK factory + async-to-sync bridge, offline-verified against installed 0.45.0`

### Task 2: (R2) Continuous authorization validation — valid_from + guard transport + terminal stop

**Files:**
- Modify: `apps/market_gateway/alpaca_stream_adapter.py` (`AdapterAuthorization.validate` gains the `valid_from` check)
- Create: `apps/market_gateway/auth_guard_transport.py`
- Modify: `apps/market_gateway/stream_transport.py` (`ReconnectingStream._handle_transport_failure` classifies terminal authorization reasons)
- Test: `tests/r10_stream/test_auth_guard_transport.py` (new) + extend `tests/r10_stream/test_alpaca_stream_adapter.py`

**Interfaces:**
- Consumes: `AdapterAuthorization.validate(now)` (round-2); `StreamTransport` protocol; `ReconnectingStream`.
- Produces:
  - `validate` raises `AdapterRefused("AUTH_NOT_YET_VALID", ...)` when `now < valid_from` (UTC-aware comparison; naive `now` refused).
  - `AuthorizationGuardTransport(inner: StreamTransport, authorization: AdapterAuthorization, *, revalidate_every: dt.timedelta = dt.timedelta(seconds=30), clock: Callable[[], dt.datetime] | None = None)` implementing `StreamTransport`: `poll()` re-validates when the injected clock says the interval elapsed; `subscribe()` validates first; refusals propagate. Naive clock → `AdapterRefused("NAIVE_CLOCK", ...)`.
  - `ReconnectingStream`: an exception from `poll()`/`subscribe()` whose `reason` is in `TERMINAL_AUTH_REASONS = {"AUTH_NOT_YET_VALID", "AUTH_EXPIRED", "AUTH_REVOKED", "SCOPE_VIOLATION", "FOUR29_DAILY_STOP", "SUBSCRIPTION_MISMATCH", "SDK_LOCK_VIOLATION"}` becomes a TERMINAL stop (`_stop(reason)` — no reconnect attempts); other transport failures keep round-1 recovery behavior.
- [ ] **Step 1: Write the failing tests**: `test_valid_from_refused` (now before window → `AUTH_NOT_YET_VALID`, constructor + validate paths); `test_naive_clock_refused_guard`; `test_guard_revalidates_on_cadence` (injected clock crosses `valid_until` mid-session → next due poll raises `AUTH_EXPIRED`); `test_guard_passes_messages_through`; `test_terminal_auth_reason_stops_not_reconnects` (stream wired to a transport raising `AUTH_EXPIRED` → state is the terminal stop with reason surfaced, exactly one attempt, no reconnect loop); `test_non_terminal_failure_still_recovers` (generic transport exception → round-1 reconnect behavior unchanged — regression pin).
- [ ] **Step 2: Run to verify FAIL. Step 3: Implement. Step 4: PASS + `tests/r10_stream` regression green. Step 5: Commit** — `feat(r10): continuous authorization validation — valid_from, guard transport, terminal stop classification`

### Task 3: (R3) Structured source authorization records + directive caps alignment

**Files:**
- Create: `apps/info_gateway/source_authorization.py`
- Modify: `apps/info_gateway/source_executor.py` (`SourceExecutor` binds `SourceAuthorization`; string `activation_identity` path removed per directive §2)
- Test: `tests/r10_sources/test_source_authorization.py` (new) + update `tests/r10_sources/test_source_executor.py` (migrate fixtures to structured records)

**Interfaces:**
- Consumes: `SourceFetchLedger`; round-2 `build_executors` matrix.
- Produces:
  - `SourceAuthorization` frozen dataclass: `source_id: str, interface_host: str, interface_path_prefix: str, category: str, purpose: str, valid_from: dt.datetime, valid_until: dt.datetime, daily_cap: int, revoked: bool = False`; `validate(now) -> None` raising `ExecutorRefused("SOURCE_AUTH_NOT_YET_VALID" | "SOURCE_AUTH_EXPIRED" | "SOURCE_AUTH_REVOKED")`; naive `now` → `"NAIVE_CLOCK"`.
  - `parse_source_authorization(payload: Mapping[str, Any]) -> SourceAuthorization` — strict: any missing/empty binding (source/interface host+path/category/purpose/window/cap) → `ExecutorRefused("SOURCE_AUTH_INCOMPLETE", <which>)`; wrong types refused; non-UTC ISO strings with offset accepted and normalized to UTC.
  - `SourceExecutor.__init__(..., authorization: SourceAuthorization | None, ...)` — replaces `activation_identity`; `authorized` property = authorization present; `fetch_page` order: (1) authorization present else `SOURCE_NOT_AUTHORIZED`, (2) `authorization.validate(now)` + `authorization.source_id == self.source_id` else `SOURCE_IDENTITY_MISMATCH`, (3) day cap, (4) min interval, (5) bump ledger, (6) fetch.
  - `build_executors(state_root, *, authorizations: Mapping[str, SourceAuthorization]) -> dict[str, SourceExecutor | BlockedSource]` — directive §4 caps: `fed_press` (60s, 400/day), `gdelt_doc` (5s, 100/day), `edgar` (0.2s, 100/day); blocked: `bls_bd`, `bea_api`, `alpaca_news`.
- [ ] **Step 1: Write the failing tests**: `test_parse_refuses_missing_binding` (each field in turn → `SOURCE_AUTH_INCOMPLETE` naming it); `test_parse_normalizes_offset_to_utc`; `test_validate_window_and_revocation` (not-yet/expired/revoked); `test_executor_refuses_bare_string_activation` (constructing with the OLD `activation_identity` kwarg is now a TypeError — the bare-string path is gone); `test_executor_revalidates_every_fetch` (clock crosses `valid_until` between fetches → second fetch `SOURCE_AUTH_EXPIRED`); `test_executor_identity_mismatch_uses_record_source`; `test_directive_caps_pinned` (built matrix caps == directive values incl. gdelt 100 — the round-2 draft's 2000 is superseded); blocked sources still refuse.
- [ ] **Step 2: FAIL. Step 3: Implement (migrate round-2 fixtures to structured records). Step 4: PASS + `tests/r10_sources` regression green. Step 5: Commit** — `feat(r10): structured source authorization records (source/interface/category/term/purpose) + directive §4 caps`

### Task 4: (R4) Real HTTP executors behind the host/path gate

**Files:**
- Create: `apps/info_gateway/real_http.py`
- Test: `tests/r10_sources/test_real_http.py`

**Interfaces:**
- Consumes: `SourceAuthorization` (R3 — the fetcher BINDS the record at build time and refuses a record whose interface doesn't match the source's canonical host/path); round-2 converters (`fed_press_to_market_event`, `gdelt_doc_to_market_event`, `edgar_filing_to_market_event` — parse outputs are their item dicts); `ExecutorRefused`.
- Produces:
  - `HttpGate(allowed: Mapping[str, tuple[str, ...]])` — host → allowed path prefixes; `check(url: str) -> None` raising `ExecutorRefused("URL_NOT_HTTPS" | "HOST_NOT_AUTHORIZED" | "PATH_NOT_AUTHORIZED")`.
  - `make_fed_press_fetcher(gate, *, authorization: SourceAuthorization, transport=None) -> Callable[[Mapping], list[Mapping]]` — canonical host `www.federalreserve.gov`, path prefix `/feeds/`; a record bound elsewhere refuses at BUILD time with `ExecutorRefused("SOURCE_AUTH_INTERFACE_MISMATCH", ...)`; real URL `https://www.federalreserve.gov/feeds/press_all.xml`. `make_gdelt_doc_fetcher(gate, *, authorization, transport=None)` — canonical `api.gdeltproject.org`, `/api/v2/doc/doc` JSON. `make_edgar_submissions_fetcher(gate, *, authorization, cik: str, transport=None)` — canonical `data.sec.gov`, `/submissions/`, SEC fair-access User-Agent. Default transport = stdlib urllib GET (runtime-only); tests inject fixture-text transports. Each fetcher: gate-check → fetch → `parse_*` → item dicts.
  - Parse functions (network-free, feed the round-2 converters): `parse_fed_rss(xml_text: str) -> list[dict]`, `parse_gdelt_doc(json_text: str) -> list[dict]`, `parse_edgar_submissions(json_text: str) -> list[dict]` (metadata + structured facts only; no filing bodies).
- [ ] **Step 1: Write the failing tests**: `test_gate_refusals` (http URL, unknown host, path outside prefix); `test_fed_url_and_parse` (exact real URL asserted; recorded-shape RSS fixture → ≥1 item with guid/title/pubDate mapped as the converter expects); `test_gdelt_url_and_parse` (JSON fixture → article dicts, `llm_transmission_allowed` stays False downstream via converter); `test_edgar_url_and_parse` (submissions-shape fixture → recent filings with `acceptanceDateTime`); `test_fetcher_gates_before_transport` (transport records calls; a gated-off URL → refused with ZERO transport calls); `test_fetcher_refuses_interface_mismatch` (Review Focus 4: a Fed-canonical fetcher built with a record whose `interface_host` is `api.gdeltproject.org` refuses at build with `SOURCE_AUTH_INTERFACE_MISMATCH`, zero transport calls).
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS + `tests/r10_sources` green. Step 5: Commit** — `feat(r10): real HTTP executors — Fed RSS / GDELT doc / EDGAR submissions behind host+path gates`

### Task 5: (R5) Real DeepSeek synthesis path on the shared global budget

**Files:**
- Create: `src/trading_lab/intel/real_llm_adapter.py`
- Modify: the R10 DeepSeek activation document (values pinned to directive §5 — exact path confirmed at implementation from the existing R7-era activation doc)
- Test: `tests/r10_intel/test_real_llm_adapter.py`

**Interfaces:**
- Consumes: `CostedDeepSeekClient` (`apps/llm_gateway/deepseek_client.py` — `complete(prompt: Mapping) -> str`; shared `budget.sqlite3` ledger; licensed-event cache keyed content_hash+model); synthesis's `llm.analyze(event, *, pre_context_bars)` protocol (`src/trading_lab/intel/synthesis.py:85`); `AnalysisOutcome` contract (`intel/schema.py`).
- Produces:
  - `RealLLMRefused(RuntimeError)` with `reason`: `"LLM_SCOPE_REFUSED"`, `"REPLY_UNPARSABLE"`.
  - `RealLLMAnalyzer(client, *, max_reply_tokens: int = 512)` with `analyze(event, *, pre_context_bars) -> SimLLMResponse-shaped result`: scope gate FIRST (event `llm_transmission_allowed` must be True → else `LLM_SCOPE_REFUSED`) BEFORE the client's cache lookup (client called only after); builds a Fed-only prompt: event licensed fields (source, category, published instant, title, official summary text — Fed press only) + pre-context numeric summary per symbol (last close, 5-bar mean/close ratio) — never raw unlicensed text, never other sources' content; `client.complete(prompt)`; strict JSON parse into `AnalysisOutcome` (real model name, `dataset_class`/`run_mode` from the event honestly, `budget_row_id` stamped post-confirmation); unparsable reply → `REPLY_UNPARSABLE` (runtime records the refusal honestly — no fabricated outcome).
  - Activation document pinned to directive §5: `kind: LLM`, `allow_external: true`, `monthly_cap_usd` UNSET (absent), `cost_budget_usd: 20`, `max_calls: 1000`, `authorization_ref` naming this directive — one ledger, no R10-specific budget file.
- [ ] **Step 1: Write the failing tests**: `test_scope_check_precedes_cache` (unlicensed event + a planted cache entry for its content hash → `LLM_SCOPE_REFUSED` with ZERO `complete()` calls and no cache read — transport counter zero); `test_fed_only_prompt_content` (prompt contains the Fed event's licensed fields and numeric bar summary, contains no other-source strings); `test_reply_parses_to_outcome` (scripted DeepSeek JSON reply via injected transport → `AnalysisOutcome` fields populated, real model id, honest `run_mode`); `test_unparsable_reply_refused` (reply "not json" → `REPLY_UNPARSABLE`, call still booked in the client's ledger — spend honesty); `test_activation_doc_matches_directive` (parse the activation doc: budget 20, calls 1000, monthly cap absent); `test_shared_ledger` (client's `budget_db_path` resolves to the single unified `budget.sqlite3`).
- [ ] **Step 2: FAIL. Step 3: Implement + pin the activation doc. Step 4: PASS + `tests/r10_intel` regression green. Step 5: Commit** — `feat(r10): real DeepSeek synthesis path — Fed-only scope gate before cache, shared global budget ledger`

### Task 6: (R6) Unified R10 runtime process (independent run / exit / recovery)

**Files:**
- Create: `apps/r10_runtime/__init__.py`, `apps/r10_runtime/runtime.py`
- Create: `scripts/run_r10_runtime.py` (CLI entry)
- Test: `tests/r10_runtime/test_runtime.py`

**Interfaces:**
- Consumes: `SessionRunner` (`calendar, stream_factory, collector, backfill_client, state_root, *, clock, symbols`), `StreamCollector.restore_checkpoint()`, `ReconnectingStream`, `AlpacaDataStreamAdapter` + `AuthorizationGuardTransport` + `real_sdk_stream_factory` (R1/R2), `build_executors` + `SourceAuthorization` (R3/R4), `should_poll(source_id, now, calendar)` (`apps/info_gateway/fed_executor.py:48`), `EventStore.append/load_all/effective_view` (`src/trading_lab/data/event_store.py`), `run_unified_synthesis` + `score_aftermath` (C), `build_market_state_view` (D), `SimLLM` / `RealLLMAnalyzer` (R5).
- Produces (`apps/r10_runtime/runtime.py`):
  - `RuntimeTickReport` frozen dataclass: `tick_index, stream_state, stream_events, source_results: Mapping[str, str] (OK | RATE_LIMIT_EXCEEDED | DAILY_BUDGET_EXHAUSTED | NOT_AUTHORIZED | SKIPPED), analyses_triggered, view_written, heartbeat_written, stops: tuple[str, ...]`.
  - `R10Runtime(*, state_root, calendar, source_authorizations, stream_authorization: AdapterAuthorization | None, deepseek_activation_path: Path | None, credentials_env=("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"), clock=None, sleep=None)` — composes honestly: real stream only when credentials present AND `stream_authorization` valid (else the stream module registers `BLOCKED_ENV` in every tick report and the REST of the system still runs); real LLM only when the activation doc parses (else SimLLM with SIM provenance flags — derived from data, per D-line rules).
  - `tick() -> RuntimeTickReport` — one cycle: (1) stream session tick (A); (2) for each authorized source: `should_poll` → `fetch_page` → events into the `EventStore` (B); (3) analysis triggers: scheduled windows (pre/intra/post-market) and significant-event trigger (MONETARY + OFFICIAL_PRIMARY), with a minimum interval between real LLM calls (default 30 min — directive §5 低频事件驱动, never per-minute); (4) unified view JSON written to `state_root.resolve("runtime/view_latest.json")` (D); (5) heartbeat `runtime/heartbeat.json` (pid, tick_index, phase, last_tick_utc, last_error, module statuses).
  - Module isolation (directive §7 自动停对应模块): a failed/expired/budget-exhausted module stops ONLY itself — stream terminal stop → `stops=("stream:AUTH_EXPIRED",)` while sources keep polling; a source's auth expiry stops only that source. REST (sources) and WebSocket (stream) stop conditions are enforced independently and reported separately.
  - Control files (Windows-friendly, no daemon framework): `runtime/STOP` → graceful stop after the tick; `runtime/STOP_ALL` → immediate stop + all modules disabled on next start (emergency); `run_forever()` loop with injected `sleep` cadence (default 60s) checking both files each cycle; resume: stream checkpoint restore + persisted 429/source day ledgers survive restart (integration test asserts the 429 count carries across a runtime restart).
  - `scripts/run_r10_runtime.py` CLI: `--state-root`, `--auth-dir` (structured source-authorization JSON records, default `docs/auth/sources/`), `--stream-auth-record` (signed AUTH-A-RT record path), `--deepseek-activation` path, `--once` (single tick, offline verification), `--interval-s` (default 60) — loads records from disk so the process runs without any agent session.
- [ ] **Step 1: Write the failing tests** (all offline, injected clocks/transports): `test_tick_composes_all_modules` (scripted fixtures — stream events land in collector, source events in store, view + heartbeat written, report fields populated); `test_stream_blocked_env_keeps_sources_running` (no credentials → stream BLOCKED_ENV in report, source fetch still executes); `test_source_auth_expiry_stops_only_that_source`; `test_llm_low_frequency_trigger` (two significant events 5 min apart → exactly one analysis; scheduled window honored); `test_stopfile_graceful` / `test_stopfile_all_emergency` (STOP_ALL persists a disabled flag honored on a NEW runtime instance); `test_restart_restores_checkpoint_and_429_ledger` (2×429 in session one, new runtime instance, 1×429 → stream terminal FOUR29_DAILY_STOP); `test_view_latest_schema` (view JSON carries sim/real provenance + honest connection status).
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS + full `tests/r10_stream tests/r10_sources tests/r10_intel tests/r10_runtime` green. Step 5: Commit** — `feat(r10): unified R10 runtime — A/B/C/D composition, module isolation, stopfile control, recovery`

### Task 7: (R7) Short-window real-connection acceptance harness (REALTIME_FIRST_CONNECTION_GATE, DEV_READY)

**Files:**
- Create: `scripts/run_r10_realtime_acceptance.py`
- Create: `artifacts/evidence/r10/phase3/REALTIME_FIRST_CONNECTION_GATE_evidence_<date>.md` (generated, honest labels)
- Test: `tests/r10_runtime/test_acceptance_harness.py`

**Interfaces:**
- Consumes: R1/R2 (real factory + adapter + guard), `parse_authorization_record` + `AdapterAuthorization`, `verify_sdk_lock`, directive §6 checklist.
- Produces: `run_acceptance(*, minutes: int, state_root, credentials_env, authorization_record_path, force_offhours: bool = False) -> AcceptanceReport` — precondition chain BEFORE any connection: credentials env present (value-blind), signed authorization record parses, `AdapterAuthorization.validate(now)` passes, SDK lock verified, market-hours check (15–30 min window inside US equity trading hours; offhours refused unless `force_offhours` with an honest `OFFHOURS_WINDOW` label). Any missing precondition → structured `BLOCKED_ENV` report (per-missing-item reasons; NO connection attempted; exit code non-zero). Real window: records connect/auth/receipt events, real minute bars per symbol (vendor `t` vs local `received_at` latency), missing/late-bar counts, persistence rows written, clean close; evidence md generated from the actual run carrying `REAL_CONNECTION_VERIFIED` ONLY when bars were actually received and verified against the §6 checklist — otherwise `DEV_READY`/`BLOCKED_ENV`. `--minutes` clamped to [15, 30] per directive §6.
- [ ] **Step 1: Write the failing tests** (offline: precondition chain with each item missing → BLOCKED_ENV itemizing exactly that item; `--minutes` clamping; offhours refusal + forced-label honesty; report/evidence generation from a scripted offline "wiring walk" labeled DEV_READY — never REAL_CONNECTION_VERIFIED without real bars).
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS. Step 5: Commit** — `feat(r10): short-window real-connection acceptance harness (DEV_READY, BLOCKED_ENV-honest)`

### Task 8: (R8) GUARD cleanup sweep + round-3 gate evidence + full regression

**Files:**
- Modify: superseded GUARD-only placeholders located by the sweep (candidate search: `grep -rn "GUARD" apps/ scripts/` — remove only implementations ROUND-3 code replaces; keep historical evidence files untouched)
- Create: `artifacts/evidence/r10/phase3/R10_ROUND3_REAL_RUNTIME_WIRING_evidence_<date>.md` (generated by a demo walk)
- Test: extend `tests/r10_runtime/test_runtime.py` with a wiring-walk test generating the evidence from the actual run

**Interfaces:** Consumes everything above. Produces: evidence md mapping each §2 blocker (SDK loop+callbacks / receipts+late bars / continuous authz / 429 across restart / REST+WS stop conditions / structured source authorizations / host-path-frequency-budget gates / independent process lifecycle) → implementing artifact + pinning test + honest status (`DEV_READY` everywhere real connection is operator-gated; `BLOCKED_ENV` for missing credentials/activation).

- [ ] **Step 1: Sweep + failing wiring-walk test. Step 2: FAIL. Step 3: Cleanup + demo script `scripts/run_r10_phase3_wiring_demo.py` writing evidence. Step 4: PASS + FULL suite green (all tests). Step 5: Commit** — `feat(r10): round-3 real-runtime wiring complete — §2 blocker evidence, GUARD cleanup`

## Explicit non-goals this round

- No real network connection from tests or CI; the acceptance harness runs only when the operator supplies credentials and the signed AUTH-A-RT record (§3 前置条件 — account-owner confirmations are the operator's).
- No SIP purchase, no new paid subscriptions, no LLM scope beyond Fed-only, no FRED/ALFRED activation, no production deployment, no research-candidate promotion, no study of `Holdout`.
