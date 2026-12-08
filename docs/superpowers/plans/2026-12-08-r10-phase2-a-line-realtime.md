# R10 Phase 2 — A-line Realtime Stream (offline-gated) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete A2 (stream collector over a transport seam, alpaca-py 0.45.0 locked), A4 (calendar-driven session lifecycle + gap detection + budget-capped REST backfill), and A3 integration verification — delivering `REALTIME_STREAM_OFFLINE_GATE` and the submission-ready `AUTH-A-RT Batch 1` package. No real network in tests; no live connection in this phase.

**Architecture:** All real-vendor contact sits behind a transport seam: `ReconnectingStream` drives a `StreamTransport` protocol (offline: scripted `FakeTransport`; live: `AlpacaStreamTransport` bridging alpaca-py 0.45.0). Collector output enters the existing `MinuteBarStore` admission layer (A1, frozen). Session windows come from the existing `MarketCalendar`/`SessionInfo`; backfill reuses the `HistoricalBarsClient` discipline (budget-before-wire, symbol/symbol-window guards, page-token loop guard) as a NEW minute-timeframe client (the daily client's M3.5 authorization is untouched). All state persists only through `DevStateRoot` (production `C:\shutu` zero-write, fail-closed).

**Tech Stack:** Python 3.11+, alpaca-py==0.45.0 (the phase's only new runtime dependency, T0-approved), pydantic contracts, pytest.

**Spec:** `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` (A1–A5 definitions §line 162–166, authorization §line 210) + user directive 2026-12-08 §3/§4/§11. Existing A1 code: `apps/market_gateway/sim_stream.py`, `src/trading_lab/data/bars_r10.py`, `apps/market_gateway/aggregate.py`.

## Global Constraints

- alpaca-py locked at exactly `0.45.0`; `verify_sdk_lock()` must fail closed on any other version (`SDK_LOCK_VIOLATION`).
- First batch symbols ONLY: `SPY`, `QQQ`, IEX feed. No SIP, no paid plan, no additional symbols.
- REST self-limit ≤120 requests/min; daily REST cap is a self-imposed constant declared in the AUTH-A-RT draft (budget-before-wire accounting: refused/failed wire intents consume budget exactly like successes — same rule as `HistoricalBarsClient`).
- Stop condition (AUTH-A-RT §stop-1): ≥3 **consecutive** `401/403/406/407` → auto-disconnect (`AUTO_DISCONNECT_AUTH`), never hammer.
- All R10 state writes go through `DevStateRoot`; official dev state root is the dev-tree-internal `artifacts/r10_state` (gitignored). `C:\shutu\state_r10_dev` is REFUSED by the gate (`PRODUCTION_ROOT_FORBIDDEN`) — docs are unified to the gate-enforced root, the gate is never relaxed (directive §3).
- New production code lives in `apps/market_gateway/` (gateway plane); nothing under `contracts/security/validation/backtest` may change (identity scope).
- Every timestamp handling rule from A1 holds: bars complete at minute close (`ts_available_utc >= close`), premature bars never enter history views, naive datetimes refuse. Backfilled bars carry `ts_available_utc = backfill receipt time` and `quality="BACKFILLED_REST"` (PIT-honest: recovered later, never backdated).
- Tests never touch the network, never read real credentials, never write outside pytest tmp/DevStateRoot-isolated fixtures.

## Review Focus

1. **DST-crossing session grid** — a session grid built in UTC naive hours silently breaks across a DST boundary; a reasonable person expects the 1-minute grid derived in ET (390 slots full day, 210 half day) regardless of offset. → Task 5 test `test_grid_dst_crossing_and_half_day`.
2. **Spurious revision from precision** — the same bar re-delivered as `Decimal("12500.0")` vs `"12500"` must fingerprint identically (economic equality), or duplicate suppression silently becomes revision churn. → Task 3 test `test_duplicate_with_different_decimal_precision_is_duplicate`.
3. **Corrupt checkpoint** — a torn/corrupt `checkpoint.json` must fail closed (`CHECKPOINT_CORRUPT`), never resume from a guessed watermark. → Task 3 test `test_corrupt_checkpoint_refuses`.
4. **Backfill overlapping live bars + failed-wire budget** — backfill over already-live minutes must be idempotent (DUPLICATE, not REVISED, for identical content) and a transport-failed backfill request must consume budget like a success. → Task 4 tests `test_backfill_overlap_is_duplicate_not_revision`, `test_failed_wire_consumes_budget`.
5. **Future-timestamped vendor bar** — a bar whose close is ahead of receipt (clock skew) must be recorded in audit, refused from visibility, counted in monitor refusals — never crash, never backdate availability. → Task 3 test `test_future_timestamped_bar_refused_but_audited`.

---

### Task 1: SDK lock — add alpaca-py 0.45.0 and fail-closed lock check

**Files:**
- Modify: `pyproject.toml` (dependencies)
- Create: `apps/market_gateway/stream_sdk_lock.py`
- Test: `tests/r10_stream/test_sdk_lock.py`

**Interfaces:**
- Produces: `SDK_LOCK_VERSION = "0.45.0"`; `verify_sdk_lock() -> str` (returns the version; raises `SDKLockError` with reason `SDK_LOCK_VIOLATION` when the installed `alpaca-py` distribution version differs or is absent). Later tasks and the gate script call `verify_sdk_lock()` at construction time.

- [ ] **Step 1: Write the failing test** — `verify_sdk_lock()` returns `"0.45.0"`; with `importlib.metadata.version` monkeypatched to `"0.46.0"` it raises `SDKLockError`; monkeypatched to raise `PackageNotFoundError` it raises `SDKLockError` (absent SDK refused, not assumed).

- [ ] **Step 2: Run test to verify it fails** — `python -m pytest tests/r10_stream/test_sdk_lock.py -v`. Expected: FAIL (`ModuleNotFoundError: apps.market_gateway.stream_sdk_lock`).

- [ ] **Step 3: Implement** the module: `importlib.metadata.version("alpaca-py")` compared against the constant; no alpaca import at module scope (lock check must work before/without importing the SDK). Add `alpaca-py==0.45.0` to `pyproject.toml` dependencies and `pip install "alpaca-py==0.45.0"` in the venv.

- [ ] **Step 4: Run test to verify it passes** — same command. Expected: PASS (3/3).

- [ ] **Step 5: Commit** — `feat(r10): lock alpaca-py 0.45.0 with fail-closed SDK lock check`

### Task 2: Transport seam + reconnect/backoff/auth-timeout state machine (A2 core)

**Files:**
- Create: `apps/market_gateway/stream_transport.py`
- Test: `tests/r10_stream/test_stream_transport.py`

**Interfaces:**
- Produces:
  - `StreamState` (StrEnum): `DISCONNECTED, CONNECTING, AUTHENTICATING, AUTHENTICATED, SUBSCRIBED, RECONNECTING, STOPPED`.
  - `StreamMessage(frozen dataclass)`: `kind` (`"status" | "bar" | "correction" | "error"`), `payload: Mapping[str, Any]`, `received_at: datetime` (aware UTC), `code: int | None` (vendor error code when kind=="error").
  - `StreamConfig(frozen dataclass)`: `symbols: tuple[str, ...]` (default `("SPY","QQQ")`), `feed="iex"`, `auth_timeout_s=10.0`, `staleness_timeout_s=90.0`, `backoff_base_s=1.0`, `backoff_max_s=60.0`, `max_reconnects=8`, `auth_like_codes=frozenset({401,403,405,406,407})` (stop counter tracks only `{401,403,406,407}` per the stop condition).
  - `StreamTransport(Protocol)`: `def messages(self) -> Iterator[StreamMessage]`; `def close(self) -> None`. `StreamTransportFactory = Callable[[], StreamTransport]`.
  - `ReconnectingStream(config, factory, *, clock: Callable[[], datetime], rng_backoff: Callable[[], float] | None = None)`; methods `run(pump: Callable[[StreamMessage], None], *, until: Callable[[], bool] | None = None)`; properties `state`, `stats` (frozen snapshot dataclass `StreamStats`: `connects, reconnects, auth_timeouts, errors, messages, consecutive_auth_like_failures, last_message_at, stop_reason: str | None`); `is_stale(now) -> bool`.
  - `AlpacaStreamTransport` (constructed lazily, only when a live run is authorized): raises `BLOCKED_ENV` unless an explicit `AuthorizationRecord` (collection_session machinery) is supplied — its implementation body is a thin alpaca-py `TradingStream`/`DataStream` bridge and is NOT exercised by tests (no network in CI); its guard logic is.

- [ ] **Step 1: Write the failing tests** (FakeTransport scripted): (a) happy path: status AUTHENTICATED → SUBSCRIBED → 2 bar messages reach the pump, state==SUBSCRIBED, stats.messages==2; (b) auth timeout: no status within `auth_timeout_s` (clock injected) → AUTH_TIMEOUT, reconnect scheduled, `stats.auth_timeouts==1`; (c) backoff sequence: on repeated transport raises, sleep durations follow base→2×base→4×base capped at `backoff_max_s` (inject a recorder for sleeps); (d) resubscribe: after reconnect, a `subscribe` intent message is emitted to the new transport (FakeTransport records what it was asked); (e) stop condition: 3 consecutive error codes 407 → state STOPPED, `stop_reason=="AUTO_DISCONNECT_AUTH"`, factory no longer called; (f) a success between auth-like errors RESETS the consecutive counter (2×407, one bar, one more 407 → still running); (g) `max_reconnects` exhausted → STOPPED with `RECONNECT_BUDGET_EXHAUSTED`; (h) `is_stale` true when `clock()` advances past `staleness_timeout_s` after last message while connected.

- [ ] **Step 2: Run to verify FAIL** — `python -m pytest tests/r10_stream/test_stream_transport.py -v`. Expected: collection error (module absent).

- [ ] **Step 3: Implement** `stream_transport.py`: sync pump loop; injected `clock`/`sleep`/`rng_backoff` for determinism; subscribe intent = `StreamMessage(kind="subscribe", payload={"symbols":..., "feed":...})` pushed through `factory`-created transport's messages by convention of the FakeTransport; alpaca bridge guards: constructor refuses without `AuthorizationRecord` (reuse `BlockedEnv` from `collection_session.py`), redacts credentials from every repr/log.

- [ ] **Step 4: Run to verify PASS** — expected 8/8.

- [ ] **Step 5: Commit** — `feat(r10): transport seam with reconnect/backoff/auth-timeout state machine (A2)`

### Task 3: Stream collector — bars into MinuteBarStore + checkpoint + monitor (A2)

**Files:**
- Create: `apps/market_gateway/stream_collector.py`
- Test: `tests/r10_stream/test_stream_collector.py`

**Interfaces:**
- Consumes: `ReconnectingStream`/`StreamMessage` (Task 2); `MinuteBarStore`, `admit`, `BarIngestStatus` (`src/trading_lab/data/bars_r10.py`); `DevStateRoot` (`src/trading_lab/data/dev_root.py`); `MarketBar` contract.
- Produces:
  - `StreamCollector(store: MinuteBarStore, state_root: DevStateRoot, *, symbols=("SPY","QQQ"), source="alpaca_iex")`; method `handle(message: StreamMessage) -> None` (pump target); properties `monitor: StreamMonitor`, `checkpoint_loaded: bool`.
  - `StreamMonitor(frozen snapshot via .snapshot())`: `messages, bars_ingested, duplicates, revisions, refusals_premature, last_bar_close: dict[str, datetime], max_close_latency_s: float | None, avg_close_latency_s: float | None` (latency = `received_at - bar_close`).
  - `save_checkpoint()` / `restore_checkpoint()`: JSON at `state_root.resolve("stream/checkpoint.json")` — per-symbol watermark = latest COMPLETE minute (`bar_close_utc`) admitted per symbol, `schema="r10_stream_checkpoint_v1"`, `updated_at`. Corrupt/missing-schema file → `CheckpointError("CHECKPOINT_CORRUPT")` (fail closed); absent file → clean start (`checkpoint_loaded` False, no error).
  - Bar conversion: `ts_event_utc` = vendor bar timestamp (minute open), `ts_available_utc` = `received_at` (honest receipt), `interval="1m"`, `adjustment=RAW`, `quality="OK"`; corrections arrive as a full replacement bar for the same slot (revision path of the store). Decimal canonicalization for volume (strip trailing zeros) before fingerprint-affecting construction so economic-equal re-delivery stays DUPLICATE.

- [ ] **Step 1: Write the failing tests**: (a) scripted bar stream ingests into store, `history_view(asof)` exposes completed minutes, monitor counters correct; (b) duplicate re-delivery (same payload twice) → `duplicates==1`, store audit retains one; (c) Review Focus 2: same economics with `volume="12500.0"` vs `"12500"` → DUPLICATE; (d) late revision (different close, later received_at) → `revisions==1`, history view shows reviser after its availability; (e) premature (received_at before minute close) → recorded in `store.load_all()`, refused from `history_view`, `refusals_premature==1`; (f) Review Focus 5: future-timestamped bar (close after received_at by 3 min) → same refusal semantics, no crash, monitor.refusals_premature incremented; (g) checkpoint round-trip: save → new collector → restore → `last_bar_close` watermarks match; (h) Review Focus 3: corrupt JSON bytes at the checkpoint path → `CheckpointError CHECKPOINT_CORRUPT` on restore; absent file → clean start.

- [ ] **Step 2: Run to verify FAIL** — expected: module absent.

- [ ] **Step 3: Implement** `stream_collector.py` (state root via `DevStateRoot._bind_isolation_fixture(dev_tree=tmp)` in tests — the established isolation pattern from `tests/r10_events/test_dev_root_isolation.py`).

- [ ] **Step 4: Run to verify PASS** — expected 8/8.

- [ ] **Step 5: Commit** — `feat(r10): stream collector with admission, monitor, fail-closed checkpoint (A2)`

### Task 4: Minute backfill — session grid, gap detection, budget-capped REST client (A4)

**Files:**
- Create: `apps/market_gateway/minute_backfill.py`
- Test: `tests/r10_stream/test_minute_backfill.py`

**Interfaces:**
- Consumes: `SessionInfo`/`MarketCalendar` (`src/trading_lab/data/calendar.py`); `MinuteBarStore.history_view`; `DevStateRoot`; guard discipline of `HistoricalBarsClient`.
- Produces:
  - `expected_minute_slots(session: SessionInfo) -> tuple[datetime, ...]`: minute-open stamps `[open_utc, close_utc)` in ET-derived UTC (DST-correct), 390 regular / 210 half-day.
  - `detect_gaps(store: MinuteBarStore, session: SessionInfo, symbols, *, asof_utc: datetime) -> GapReport(frozen)`: `missing: dict[str, tuple[datetime, ...]]` (expected minute-opens with no admissible bar at asof), `covered_minutes: dict[str, int]`, `expected_total: int`.
  - `BackfillBudget(frozen)`: `max_per_minute=120`, `daily_cap` (constant `AUTH_A_RT_DAILY_REST_CAP` declared in the AUTH-A-RT draft — draft §4 value, pinned here verbatim).
  - `MinuteBackfillClient(transport: BackfillTransport, budget: BackfillBudget, state_root: DevStateRoot)`; `BackfillTransport(Protocol)`: `def get_json(self, *, host, path, params) -> Mapping[str, Any]` (offline fake only; real one is the blocked-env alpaca REST bridge like Task 2's). Client guards: symbols ∈ {SPY, QQQ}, path `/v2/stocks/{symbol}/bars`, `feed=iex`, `timeframe=1Min`, window restricted to the one session being repaired; rate limiter ≤120/min on injected clock; persisted day-ledger at `state_root.resolve("stream/backfill_ledger.json")` (schema `r10_backfill_ledger_v1`: per-UTC-day counts) — daily cap exhausted → `BackfillRefused("DAILY_BUDGET_EXHAUSTED")` BEFORE any wire intent; per-run budget counting increments BEFORE the send (failed wire consumes budget).
  - `backfill_session(store, client, session, symbols, *, received_at_utc) -> BackfillReport`: fetch missing minutes, convert to MarketBar with `quality="BACKFILLED_REST"`, `ts_available_utc=received_at_utc`, append to store; returns `BackfillReport(requests_spent, bars_backfilled, duplicates, still_missing)`.

- [ ] **Step 1: Write the failing tests**: (a) grid counts: regular day 390, half-day 210, DST-crossing November Sunday→Monday offsets correct (Review Focus 1); (b) gap detection finds the 2 removed minutes among a full scripted session and reports covered=588 for 2 symbols; (c) client happy path: fake transport returns 1 page → bars appended with `BACKFILLED_REST`, report counts match; (d) Review Focus 4a: overlap — backfill a session already fully live-ingested with identical content → all DUPLICATE, `bars_backfilled==0`, store audit size unchanged; (e) budget: transport that raises `OSError` on first call → the failed wire intent consumed 1 request (ledger delta), second attempt proceeds; (f) daily cap: ledger pre-seeded at cap → `BackfillRefused DAILY_BUDGET_EXHAUSTED`, transport never called; (g) rate limit: 121 requests against a zero-rate injection → 120 sent, 121st deferred `RATE_LIMIT_DEFERRED`; (h) guard: symbol `AAPL` refused at business entry.

- [ ] **Step 2: Run to verify FAIL** — module absent.

- [ ] **Step 3: Implement** `minute_backfill.py`.

- [ ] **Step 4: Run to verify PASS** — expected 8/8.

- [ ] **Step 5: Commit** — `feat(r10): session minute grid, gap detection, budget-capped REST backfill (A4)`

### Task 5: Session runner — calendar-driven start/stop + close sweep (A4)

**Files:**
- Create: `apps/market_gateway/stream_session_runner.py`
- Test: `tests/r10_stream/test_session_runner.py`

**Interfaces:**
- Consumes: `VersionedMarketCalendar`/`MarketCalendar`+`SessionInfo` (calendar), `ReconnectingStream` factory (Task 2), `StreamCollector` (Task 3), `backfill_session`/`detect_gaps` (Task 4).
- Produces: `SessionRunner(calendar, stream_factory, collector, backfill_client, state_root, *, clock)` with `tick() -> RunnerEvent` — a pure step function over an injected clock (no threads), returning one of `RunnerEvent(kind=...)`: `SESSION_START` (starts the reconnecting stream), `SESSION_END` (stops stream; runs completeness sweep: `detect_gaps` → `backfill_session` within budget → persists `state_root.resolve("stream/coverage/<date>.json")`, schema `r10_coverage_summary_v1`), `PRE_OPEN` (trading day, before open — stream not yet started), `NO_SESSION` (weekend/holiday), `OUTSIDE_COVERAGE` (calendar supply refuses the date — surfaced, never assumed).

- [ ] **Step 1: Write the failing tests**: (a) injected clock walks a trading day: tick before open → `NO_SESSION`-adjacent `PRE_OPEN`; at open → `SESSION_START`; inside session ticks are idempotent (no double start); at close → `SESSION_END` with coverage summary written; (b) close sweep backfills a scripted 2-minute gap (fake transport) and the coverage JSON shows `covered==expected` with `backfilled==2`; (c) half-day session: grid/coverage uses 13:00 close; (d) Review Focus 1: runner over a DST-crossing pair of days produces correct session windows both days; (e) holiday → `NO_SESSION`; (f) date outside calendar supply → `OUTSIDE_COVERAGE` (no fabricated session).

- [ ] **Step 2: Run to verify FAIL**. **Step 3: Implement.** **Step 4: Run to verify PASS** (6/6). **Step 5: Commit** — `feat(r10): calendar-driven session runner with close-sweep backfill (A4)`

### Task 6: REALTIME_STREAM_OFFLINE_GATE — two-session integration + evidence + demo HTML

**Files:**
- Create: `tests/r10_stream/test_realtime_stream_offline_gate.py`
- Create: `scripts/run_r10_phase2_stream_demo.py`
- Create: `artifacts/evidence/r10/phase2/REALTIME_STREAM_OFFLINE_GATE_evidence_2026-12-08.md` (generated by the gate run, committed)

**Interfaces:**
- Consumes: everything above + `aggregate`/`completeness` (`apps/market_gateway/aggregate.py`), `ScriptedEventStream` patterns.
- Produces: the gate demonstration: across TWO scripted sessions (cross-day recovery), with reconnect, duplicate, late revision, premature bar, one gap repaired by backfill: `aggregate()` produces 5/15/30/60m bars traceable to source minutes and `completeness()` reports per-window coverage; monitoring summary and coverage summaries serialized as gate evidence. Demo script writes `artifacts/evidence/r10/phase2/realtime_stream_demo_2026-12-08.html` — honest OFFLINE labels, embedded scenario metrics (no network, no real vendor claims).

- [ ] **Step 1: Write the failing gate test** (scenario isolation: each test builds its own tmp dev tree/state root; the two sessions are Dec 7 and Dec 8 2026, no holidays in the supplied table): day 1 full session via scripted transport with one transport failure→reconnect→resubscribe, one duplicate, one late revision; day 1 close sweep repairs a scripted 2-minute gap via fake backfill transport; day 2 starts with `restore_checkpoint()` and continues seamlessly (watermark continuity asserted); after day 2 close: aggregate 5m bars exist for both days, completeness() coverage == expected for both days, monitor/coverage JSONs exist under the state root.
- [ ] **Step 2: Run to verify FAIL.** **Step 3: Implement the demo script** (reuses the same scenario builder as the test, writes the HTML + evidence md with every number taken from the actual run output — zero hand-written metrics). **Step 4: Run gate test + demo to verify PASS** and artifacts exist. **Step 5: Commit** — `feat(r10): REALTIME_STREAM_OFFLINE_GATE two-session integration + demo evidence`

### Task 7: AUTH-A-RT Batch 1 package + state-root unification in auth drafts

**Files:**
- Modify: `docs/auth/AUTH-A-RT_application_draft_2026-12-07.md`
- Modify: `docs/auth/AUTH-INFO-SOURCES_batch1_draft_2026-12-07.md` (state-root line only)
- Test: `tests/r10_stream/test_auth_a_rt_package.py`

**Interfaces:**
- Consumes: `DevStateRoot.bind()` actual resolved root; gate evidence paths from Task 6; `stream_sdk_lock.SDK_LOCK_VERSION`.
- Produces: the Batch 1 package marked `READY_FOR_SUBMISSION` with fields honestly split: `API_VERIFIED` (offline, this machine), `DOCUMENTED` (vendor docs w/ URL + retrieval date), `NEEDS_ACCOUNT_OWNER` (console-visible entitlements — IEX plan confirmation, key pair creation, per-key single-connection plan; Alpaca keys are absent on this machine per `machine-egress-and-key-presence`).

- [ ] **Step 1: Write the failing test**: the AUTH-A-RT draft (a) contains the ACTUAL dev state root — the `DevStateRoot.bind()` default `artifacts/r10_state` under the dev tree, with the explicit note that `C:\shutu\state_r10_dev` is refused by the gate (§3 unification, gate not relaxed); (b) references `REALTIME_STREAM_OFFLINE_GATE_evidence_2026-12-08.md` and A1–A4 acceptance; (c) pins `SDK_LOCK_VERSION == "0.45.0"`; (d) declares the REST daily cap constant equal to `AUTH_A_RT_DAILY_REST_CAP`; (e) marks console-visible fields with `NEEDS_ACCOUNT_OWNER`; (f) scope: SPY/QQQ IEX 1m only, no SIP, 90-day validity, stop conditions preserved verbatim.
- [ ] **Step 2: Run to verify FAIL.** **Step 3: Update the drafts** (minimal edits: actual root, evidence links, NEEDS_ACCOUNT_OWNER markers; no scope drift). **Step 4: Run to verify PASS.** **Step 5: Commit** — `docs(r10): AUTH-A-RT Batch 1 submission-ready — actual dev state root unified (gate-enforced)`

## Explicit non-goals this round (honest status)

- **B-line** Fed real adapter, **C-line** unified analysis extension, **D-line** dashboard page: next round; no misrepresenting Phase-1 offline slices as real-source runs.
- No live WebSocket connection, no real REST fetch, no credentials — `AUTH-A-RT` is applied FOR, not granted; `BLOCKED_ENV` stays the honest label for any live probe.
