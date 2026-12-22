"""Unified R10 runtime — one independent process composing the A/B/C/D
planes (directive §7 持续运行授权):

- **A stream module**: the REAL adapter chain — ``AlpacaDataStreamAdapter``
  → ``AuthorizationGuardTransport`` (continuous authorization validation)
  → ``ReconnectingStream`` → ``StreamCollector`` — inside a
  ``SessionRunner`` lifecycle. Without credentials + a valid stream
  authorization the module reports ``BLOCKED_ENV`` every tick and the REST
  of the system keeps running (module isolation).
- **B source module**: per-source executors (structured authorization
  records re-validated every fetch, host/path gates, persisted day
  budgets) polled on their own cadence — trade-session independent.
  REST stop conditions live HERE; WebSocket stop conditions live in the
  stream module; neither can stop the other.
- **C analysis module**: LOW-FREQUENCY event-driven triggers (directive
  §5: significant events + scheduled windows, never per-minute) through
  ``run_unified_synthesis`` — real DeepSeek when the activation document
  is supplied (shared global ledger), SimLLM otherwise (honest SIM
  provenance in the view).
- **D view module**: the unified ``MarketStateView`` written to
  ``runtime/view_latest.json`` plus a heartbeat at
  ``runtime/heartbeat.json`` every tick.
- **Control plane** (Windows-friendly, no daemon framework): the STOP
  stopfile halts gracefully after the current tick; the STOP_ALL
  stopfile is the emergency stop — honored by FUTURE runtime instances
  too (a persisted disabled flag until the operator removes the file).
"""

from __future__ import annotations

import datetime as dt
import inspect
import json
import os
import time
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Callable, Mapping

from apps.info_gateway.fed_executor import should_poll
from apps.info_gateway.real_http import HttpGate
from apps.info_gateway.transmission_scope import TRANSMISSION_SCOPES
from apps.r10_runtime.assessment_io import assessment_payload
from apps.r10_runtime.stream_diagnostics import collect_stream_diagnostics
from apps.info_gateway.source_executor import build_executors
from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AlpacaDataStreamAdapter,
)
from apps.market_gateway.auth_guard_transport import AuthorizationGuardTransport
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.stream_collector import StreamCollector
from apps.market_gateway.stream_health import classify_stream_health
from apps.market_gateway.stream_session_runner import SessionRunner
from apps.market_gateway.stream_transport import ReconnectingStream, StreamConfig
from src.trading_lab.intel.market_state_view import build_market_state_view
from src.trading_lab.intel.sim_llm import SimLLM
from src.trading_lab.intel.synthesis import run_unified_synthesis
from trading_lab.data.bars_r10 import MinuteBarStore, canonical_interval
from trading_lab.data.calendar import CalendarError
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore
from trading_lab.data.events_r10 import EventCategory, InfoSourceActivation

__all__ = ["R10Runtime", "RuntimeTickReport"]

#: symbol scope when NO stream authorization is bound (BLOCKED_ENV path);
#: with a signed record the runtime subscribes exactly the record's scope
_DEFAULT_SYMBOLS = ("SPY", "QQQ")
_ALL_CATEGORIES = tuple(c.value for c in EventCategory)
# directive §6 (2026-12-09 + operator ruling): LLM transmission scope is
# FIELD-LEVEL per source (apps/info_gateway/transmission_scope.py) —
# GDELT metadata (title/domain/url only, never article bodies) and SEC
# structured metrics join Fed; unscoped sources stay local-only.
# DERIVED from the scope manifest — one implementation, no drift.
_LLM_LICENSED_SOURCES = frozenset(TRANSMISSION_SCOPES)
# §4 批量综合: one synthesis trigger analyzes at most this many fresh
# events (the backlog is consumed in batches, never one mega-burst)
_MAX_EVENTS_PER_SYNTHESIS = 8
_MAX_REPLY_ATTEMPTS = 2  # one retry at a later eligible trigger
# per-source wire cadence in seconds (2026-12-09 §6 live finding #9): the
# day caps exist because a feed polled every tick burns them on unchanged
# content — the runtime honors these between WIRES
_POLL_CADENCE_S: dict[str, float] = {
    "fed_press": 15 * 60.0,
    # 2026-12-09 directive §2: 20 min (72/day ≤ 100 cap) — 10 min was
    # 144/day, over the authorization
    "gdelt_doc": 20 * 60.0,
    "edgar": 10 * 60.0,
    "edgar_xbrl": 24 * 3600.0,
    # 2026-12-09 batch §6: macro series poll at their release-cycle
    # cadence — BLS monthly/6-weekly releases, BEA monthly/quarterly;
    # sub-cadence polling is meaningless wire spend
    "bls_bd": 12 * 3600.0,
    "bea_api": 24 * 3600.0,
}
#: per-tick source results that carry no wire outcome (never merged into
#: the persisted last_results map — see _save_poll_state)
_NON_OUTCOME_RESULTS = frozenset({"CADENCE_WAIT", "SKIPPED"})
# §6 综合研判 windows (2026-12-09 operator ruling): a real fused analysis
# must not depend on a Fed monetary event happening to fire — licensed
# events (GDELT metadata, SEC metrics) reach the model at these fixed UTC
# windows when fresh ones exist, still bounded by the min-interval and
# the shared budget. 5 windows/day × ≤8 events stays far inside budget.
_SYNTHESIS_WINDOWS_UTC = ("13:35", "15:35", "17:35", "19:35", "21:35")
# stream stops a REBUILD can cure (directive §7 自动重连及恢复): a
# transient vendor outage at startup burned the reconnect budget once —
# the runtime rebuilds the stream module after a cooldown instead of
# staying dead until process restart. Authorization-honest stops
# (AUTH_*/FOUR29/SUBSCRIPTION_MISMATCH/SDK_LOCK) are NOT recoverable.
_RECOVERABLE_STREAM_STOPS = frozenset({"RECONNECT_BUDGET_EXHAUSTED"})
_STREAM_REBUILD_COOLDOWN = dt.timedelta(minutes=5)


@dataclass(frozen=True)
class RuntimeTickReport:
    tick_index: int
    phase: str
    stream_state: str
    stream_events: int
    source_results: Mapping[str, str]
    analyses_triggered: int
    view_written: bool
    heartbeat_written: bool
    stops: tuple[str, ...]
    last_error: str | None = None


@dataclass(frozen=True)
class _NoWireFetchResult:
    """The empty fetch result the close sweep reads when no backfill is
    wired: zero rows, zero spend."""

    rows: tuple = ()
    requests_spent: int = 0


class _NoWireBackfill:
    """The runtime does not backfill on the wire this round — the
    stream's live minute bars are the record; missing slots stay
    honestly missing until an authorized REST window (the D4 one-shot
    script performs authorized repairs).

    FOUND LIVE 2026-12-09→10: this class used to implement only
    ``fetch_missing`` — a method the sweep never calls — so the 21:00Z
    close sweep died on ``AttributeError: requests_spent`` and the
    runtime's own daily coverage summary never existed. It now
    implements the exact ``MinuteBackfillClient`` surface
    ``backfill_session`` touches: ``requests_spent`` and
    ``fetch_minute_bars`` returning an EMPTY result — the sweep then
    writes the honest all-missing summary instead of crashing."""

    requests_spent = 0

    def fetch_minute_bars(self, *args: Any, **kwargs: Any) -> _NoWireFetchResult:
        return _NoWireFetchResult()


class R10Runtime:
    """The R10 always-on composition. Everything is injectable for
    offline verification; the real wiring activates only with operator
    credentials + signed authorizations on disk."""

    def __init__(
        self,
        *,
        state_root: DevStateRoot,
        calendar: Any,
        source_authorizations: Mapping[str, Any],
        stream_authorization: AdapterAuthorization | None = None,
        deepseek_activation_path: Any = None,
        credentials_env: tuple[str, str] = ("APCA_API_KEY_ID",
                                            "APCA_API_SECRET_KEY"),
        clock: Callable[[], dt.datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
        stream_transport_factory: Callable[[], Any] | None = None,
        fetch_items: Mapping[str, list] | None = None,
        llm: Any = "sim",
        llm_min_interval_s: float = 30 * 60.0,
        max_stream_steps: int = 50,
        llm_state_dir: Path | None = None,
        edgar_cik: str | None = None,
    ) -> None:
        self._state_root = state_root
        self._calendar = calendar
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._sleep = sleep or time.sleep
        self._llm_min_interval_s = llm_min_interval_s
        self._max_stream_steps = max_stream_steps
        self._tick_index = 0
        self._last_analysis_at: dt.datetime | None = None
        self._analyzed_events: set[str] = set()
        self._reply_failures: dict[str, int] = {}
        self._stream_stop: str | None = None
        self._stream: ReconnectingStream | None = None
        self._runner: SessionRunner | None = None
        self._collector: StreamCollector | None = None
        self._stream_authorization: AdapterAuthorization | None = None
        self._stream_inner_factory: Callable[[], Any] | None = None
        self._stream_rebuild_after: dt.datetime | None = None
        self._persisted_bar_keys: set[tuple[str, str]] = set()
        # D2 observability state (2026-12-09): market frames delivered to
        # the pump, cumulative bar persistence, and the last health verdict
        self._market_frames = 0
        self._bars_persisted_cumulative = 0
        self._last_bar_persist_at: dt.datetime | None = None
        self._last_health: Any = None
        self._last_source_poll: dict[str, str] = {}
        # per-source LAST poll results, persisted — a refusal recorded at
        # tick N must still be readable at tick N+1000 (found live
        # 2026-12-09 batch: a first-poll failure reason was overwritten by
        # later ticks and the diagnosability was lost)
        self._last_source_results: dict[str, str] = {}
        # §6 macro structured facts (BLS/BEA, 2026-12-09 batch): keyed by
        # series label per source — one fetch carries MANY series and the
        # view needs the latest value of EACH, not just the last doc
        self._macro_docs: dict[str, dict[str, Any]] = {}
        self._latest_fundamentals: Any = None
        self._assessment: Any = None
        self._fired_windows: set[str] = set()
        self._last_error: str | None = None
        self._load_analysis_state()
        self._load_assessment()
        self._load_fundamentals()
        self._load_macro_docs()
        self._load_poll_state()

        # emergency stop is durable: STOP_ALL disables FUTURE instances
        self._emergency_active = \
            state_root.resolve("runtime/STOP_ALL").exists()

        # ---- B: sources (structured authorizations, directive caps) ----
        self._executors = build_executors(
            state_root, authorizations=dict(source_authorizations),
            clock=self._clock, sleep=self._sleep)
        self._source_items: dict[str, Any] = {}
        self._licensed_texts: dict[tuple[str, str], str] = {}
        self._load_licensed_texts()
        overrides = dict(fetch_items or {})
        for source_id, items in overrides.items():
            executor = self._executors.get(source_id)
            if executor is not None and hasattr(executor, "_fetch"):
                executor._fetch = self._capturing_fetch(
                    source_id,
                    lambda params, _items=list(items): list(_items))
        # real HttpGate fetchers for every authorized source without an
        # offline override — the runtime NEVER reports OK for a stub
        self._wire_real_fetchers(dict(source_authorizations), overrides,
                                 edgar_cik)
        self._store = EventStore(
            state_root.resolve("sources/events.json"),
            activations=_derive_store_activations(source_authorizations))

        # ---- A: stream module (real chain or BLOCKED_ENV) ----
        # symbol scope: exactly the signed record's scope (Batch-2
        # activation, 2026-12-09: the runtime subscribes what the
        # operator signed — never a code-side symbol list)
        self._symbols = tuple(stream_authorization.symbols) \
            if stream_authorization is not None else _DEFAULT_SYMBOLS
        self._stream_blocked: str | None = None
        creds_ok = all(os.environ.get(name) for name in credentials_env)
        if stream_transport_factory is not None and \
                stream_authorization is not None:
            self._build_stream_module(stream_authorization,
                                      stream_transport_factory)
        elif creds_ok and stream_authorization is not None:
            # real chain — layer order MATTERS (found via the heartbeat
            # diagnosability, 2026-12-08 §6: the guard/session need the
            # TRANSPORT (the adapter); the bridge sits one layer below):
            # ReconnectingStream → guard → AlpacaDataStreamAdapter →
            # RealSdkBridge → real StockDataStream
            from apps.market_gateway.alpaca_real_factory import (
                real_sdk_stream_factory)

            sdk_factory = real_sdk_stream_factory()

            def factory() -> Any:
                return AlpacaDataStreamAdapter(
                    stream_authorization, self._state_root,
                    sdk_stream_factory=sdk_factory,
                    symbols=self._symbols,
                    feed=str(stream_authorization.feed))

            self._build_stream_module(stream_authorization, factory)
        else:
            missing = [name for name in credentials_env
                       if not os.environ.get(name)]
            self._stream_blocked = (
                "BLOCKED_ENV: no stream credentials (missing "
                f"{', '.join(missing)})"
                if missing else
                "BLOCKED_ENV: no stream authorization record")

        # ---- C: analysis module ----
        inner_llm = None
        if llm == "sim" and deepseek_activation_path is not None:
            try:
                self._llm, self._llm_provenance = self._build_real_llm(
                    Path(deepseek_activation_path), llm_state_dir)
            except Exception as exc:
                # fail honest: the OTHER modules keep running; the
                # analysis module records why it is not real
                self._llm = SimLLM()
                self._llm_provenance = "SIM"
                self._last_error = f"REAL_LLM_UNAVAILABLE: {exc}"
        elif llm == "sim":
            self._llm: Any = SimLLM()
            self._llm_provenance = "SIM"
        else:
            self._llm = llm
            self._llm_provenance = "REAL"
        # §6: synthesis analyze() calls carry the event's FIELD-LEVEL
        # licensed text (transmission_scope-computed) — analyzers that
        # don't accept it still work (fallback without the kwarg)
        inner = self._llm
        texts = self._licensed_texts

        class _TextEnriched:
            def __init__(self, inner_analyzer, text_map):
                self._inner = inner_analyzer
                self._texts = text_map

            def analyze(self, event, *, pre_context_bars,
                        market_context=None):
                licensed = self._texts.get(
                    (event.source_id, event.source_url))
                # Check compatibility before invoking a potentially paid call.
                # A TypeError inside the analyzer must never cause a replay.
                kwargs = dict(pre_context_bars=pre_context_bars,
                              licensed_text=licensed, market_context=market_context)
                try:
                    inspect.signature(self._inner.analyze).bind(event, **kwargs)
                except TypeError:
                    return self._inner.analyze(event, pre_context_bars=pre_context_bars)
                return self._inner.analyze(event, **kwargs)

        self._llm = _TextEnriched(inner, texts)

    # -- module construction ---------------------------------------------------

    def _capturing_fetch(self, source_id: str, inner: Callable[..., Any]):
        """Wrap a fetch so every item is kept (bounded) and its FIELD-
        LEVEL licensed text is pre-computed (transmission_scope governs
        which fields may ever reach the analyzer)."""
        from collections import deque

        from apps.info_gateway.transmission_scope import transmittable_text

        keep: deque = self._source_items.setdefault(
            source_id, deque(maxlen=200))

        def fetch(params: Mapping[str, Any]):
            items = inner(params)
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                keep.append(item)
                url = str(item.get("link") or item.get("SOURCEURL") or "")
                if url:
                    self._licensed_texts[(source_id, url)] = \
                        transmittable_text(source_id, item)
                    self._save_licensed_texts()
            return items

        if getattr(inner, "_is_r10_real_fetcher", False):
            fetch._is_r10_real_fetcher = True   # composition honesty marker
        return fetch

    _LICENSED_TEXTS_LIMIT = 500

    def _save_licensed_texts(self) -> None:
        """The licensed text map lands on disk at capture time — the
        event store carries no prose, so without this a restart (or a
        standalone synthesis) loses every headline (2026-12-09 §6)."""
        path = self._state_root.resolve("runtime/licensed_texts.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        bounded = dict(list(self._licensed_texts.items())[
            -self._LICENSED_TEXTS_LIMIT:])
        payload = {"texts": {f"{sid}|{url}": text
                             for (sid, url), text in bounded.items()}}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, path)

    def _load_licensed_texts(self) -> None:
        path = self._state_root.resolve("runtime/licensed_texts.json")
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            for key, text in (payload.get("texts") or {}).items():
                sid, _, url = str(key).partition("|")
                if sid and url:
                    self._licensed_texts[(sid, url)] = str(text)
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    def _wire_real_fetchers(self, authorizations: dict[str, Any],
                            overrides: dict[str, list],
                            edgar_cik: str | None) -> None:
        """Bind the REAL HttpGate fetchers to every authorized source
        without an offline override (review fix 3: the runtime never
        reports OK for a stub fetch). Construction failures (e.g. the
        BEA key absent in unattended environments) leave the executor
        NO_FETCHER_WIRED — a refusal that spends no budget — instead of
        killing the runtime."""
        gate = HttpGate({
            auth.interface_host: (auth.interface_path_prefix,)
            for auth in authorizations.values()})
        from apps.info_gateway.real_http import (
            make_edgar_submissions_fetcher,
            make_fed_press_fetcher,
            make_gdelt_doc_fetcher,
        )
        from apps.info_gateway.bls_fetcher import make_bls_fetcher
        from apps.info_gateway.bea_fetcher import (
            make_bea_composite_fetcher)

        _BLS_SERIES = ("CUUR0000SA0", "CES0000000001", "LNS14000000",
                       "CES0500000003")   # CPI, payrolls, unemployment,
        # hourly earnings — the pool pinned by the BLS authorization record
        makers: dict[str, Callable[..., Any]] = {
            "fed_press": make_fed_press_fetcher,
            "gdelt_doc": make_gdelt_doc_fetcher,
            # lambda signatures MUST match the binding call
            # make(gate, authorization=auth) — found live 2026-12-09: a
            # parameter-name mismatch raised TypeError at wire time and
            # the macro fetchers silently never bound
            "bls_bd": lambda gate, authorization: make_bls_fetcher(
                gate, authorization=authorization, series_ids=_BLS_SERIES),
            "bea_api": lambda gate, authorization: (
                make_bea_composite_fetcher(gate, authorization=authorization)),
        }
        if edgar_cik:
            makers["edgar"] = lambda gate_, auth_: (
                make_edgar_submissions_fetcher(gate_, authorization=auth_,
                                               cik=edgar_cik))
        wire_failures: dict[str, str] = {}
        for source_id, make in makers.items():
            if source_id in overrides:
                continue
            auth = authorizations.get(source_id)
            executor = self._executors.get(source_id)
            if auth is None or executor is None or \
                    not hasattr(executor, "_fetch"):
                continue
            try:
                fetcher = make(gate, authorization=auth)
            except Exception as exc:
                # construction-time refusal (missing key, interface
                # mismatch): the executor stays _no_fetcher and refuses
                # BEFORE any budget consumption
                wire_failures[source_id] = str(exc)
                continue
            executor._fetch = self._capturing_fetch(source_id, fetcher)
        if wire_failures:
            self._last_error = "FETCHER_WIRE_DECLINED: " + "; ".join(
                f"{sid}: {detail}" for sid, detail in wire_failures.items())
            self._fetcher_wire_failures = wire_failures

    def _build_real_llm(self, activation_path: Path,
                        state_dir: Path | None) -> tuple[Any, str]:
        from apps.llm_gateway.deepseek_client import (
            CostedDeepSeekClient,
            load_activation,
        )
        from trading_lab.intel.real_llm_adapter import (
            GLOBAL_LLM_STATE_DIR,
            RealLLMAnalyzer,
        )
        activation = load_activation(activation_path)
        ledger_dir = Path(state_dir) if state_dir is not None \
            else GLOBAL_LLM_STATE_DIR
        client = CostedDeepSeekClient(
            activation,
            call_log_path=ledger_dir / "llm_calls.jsonl",
            budget_db_path=ledger_dir / "budget.sqlite3",
            # the structured-analysis reply contract needs more than the
            # 512 default — a truncated reply is unparsable and still
            # billed (found on a real call, 2026-12-08 §6)
            max_output_tokens=1024)
        return RealLLMAnalyzer(
            client, licensed_sources=_LLM_LICENSED_SOURCES), "REAL"

    def _build_stream_module(self, authorization: AdapterAuthorization,
                             transport_factory: Callable[[], Any]) -> None:
        self._stream_authorization = authorization
        self._stream_inner_factory = transport_factory
        store = MinuteBarStore()
        collector = StreamCollector(store, self._state_root,
                                    symbols=self._symbols)
        collector.restore_checkpoint()

        def _pump_with_count(message: Any) -> None:
            # D2 observability: market frames (bar/correction only — the
            # session machine never pumps control frames) counted at the
            # boundary where the collector admits them
            self._market_frames += 1
            collector.handle(message)

        guard_factory = lambda: AuthorizationGuardTransport(   # noqa: E731
            transport_factory(), authorization)

        def _new_stream() -> ReconnectingStream:
            return ReconnectingStream(
                StreamConfig(symbols=self._symbols), guard_factory,
                clock=self._clock, sleep=self._sleep, pump=_pump_with_count)

        backfill = _NoWireBackfill()
        runtime_self = self   # closure for the lifecycle handle below

        class _Handle:
            def start(self) -> None:
                # a lifecycle-stopped stream can never resume (step()
                # returns a terminal False) — every SESSION_START binds
                # a FRESH stream over the same collector
                runtime_self._stream = _new_stream()

            def stop(self) -> None:
                # the PUBLIC lifecycle stop — a raw transport close would
                # be lazily reconnected by the next pump (found live
                # 12-09→10: bars flowed 46min past close because
                # _Handle.stop closed ReconnectingStream._transport
                # behind its back)
                runtime_self._stream.stop(reason="SESSION_CLOSE")

        self._collector = collector
        self._stream = _new_stream()
        self._runner = SessionRunner(
            self._calendar, lambda: _Handle(), collector, backfill,
            self._state_root, clock=self._clock, symbols=self._symbols)

    # -- the tick --------------------------------------------------------------

    def tick(self) -> RuntimeTickReport:
        self._tick_index += 1
        now = self._clock()
        stops: list[str] = []
        phase = "IDLE"
        stream_state = "OFF"
        stream_events = 0
        analyses = 0
        view_written = False

        # STOP_ALL is re-checked EVERY tick — an operator writing it
        # mid-run stops the RUNNING process, and its persistence stops
        # future instances too (directive §7 紧急停用)
        if self._state_root.resolve("runtime/STOP_ALL").exists():
            self._emergency_active = True
        if self._emergency_active:
            stops.append("EMERGENCY_STOP_ACTIVE")
            report = RuntimeTickReport(
                tick_index=self._tick_index, phase="EMERGENCY_STOP",
                stream_state="OFF", stream_events=0,
                source_results={}, analyses_triggered=0,
                view_written=False, heartbeat_written=True,
                stops=tuple(stops))
            self._write_heartbeat(report.phase, {}, report.stops)
            return report

        # ---- A: stream session lifecycle + pump ----
        if self._runner is not None and self._stream is not None:
            if self._stream.state.value == "STOPPED" and \
                    self._stream.stats.stop_reason in _RECOVERABLE_STREAM_STOPS:
                if self._stream_rebuild_after is None or \
                        now >= self._stream_rebuild_after:
                    # §7 recovery: rebuild the whole stream module (fresh
                    # collector + checkpoint restore) after the cooldown
                    self._build_stream_module(self._stream_authorization,
                                              self._stream_inner_factory)
                    self._stream_stop = None
                    self._stream_rebuild_after = now + _STREAM_REBUILD_COOLDOWN
                    phase = "STREAM_REBUILD"
            try:
                event = self._runner.tick()
                phase = event.kind
            except Exception as exc:   # session lifecycle errors are honest
                phase = f"RUNNER_ERROR:{type(exc).__name__}"
                self._last_error = f"runner: {exc}"
            session_phase = phase   # health/analysis judge the SESSION phase
            if self._runner.session_active:
                try:
                    stream_events = self._pump_stream()
                    stream_state = self._stream_state_label()
                except Exception as exc:
                    # a stream-side crash stops the STREAM module only —
                    # never the process (review fix 7)
                    stream_events = 0
                    stream_state = f"ERROR:{type(exc).__name__}"
                    self._last_error = f"stream: {exc}"
            else:
                # read-only label while the session is closed — pumping
                # here would lazily reconnect the swept-close stop
                stream_state = self._stream_state_label()
            try:
                recovery = self._runner.sweep_missed_close(now)
            except Exception as exc:
                self._last_error = f"recovery_sweep: {exc}"
            else:
                if recovery is not None:
                    # report the sweep as the phase only while the
                    # session is quiet — a SESSION_START/IN_SESSION tick
                    # keeps its session phase (the sweep's evidence is
                    # the coverage file, not the heartbeat phase)
                    if session_phase not in ("SESSION_START", "IN_SESSION",
                                             "SESSION_END"):
                        phase = "RECOVERY_SWEEP"
                    self._mark_day_persisted(recovery.session_date)
            try:
                self._classify_health(phase, now)
            except Exception as exc:
                self._last_error = f"stream_health: {exc}"
            try:
                self._persist_new_bars()
            except Exception as exc:
                self._last_error = f"bar_persist: {exc}"
        else:
            stream_state = self._stream_blocked or "OFF"

        # ---- B: source polling (REST gates independent of the stream) ----
        source_results: dict[str, str] = {}
        if not stops:
            source_results = self._poll_sources(now)
            self._save_poll_state(now, source_results)

        # ---- C: low-frequency event-driven analysis ----
        if not stops:
            analyses = self._maybe_analyze(now)

        # ---- D: unified view ----
        view_written = self._write_view(now, stream_state, source_results)

        if root_stop := self._root_stopfile():
            stops.append(root_stop)
        if self._stream_stop:
            stops.append(f"stream:{self._stream_stop}")
        report = RuntimeTickReport(
            tick_index=self._tick_index, phase=phase,
            stream_state=stream_state, stream_events=stream_events,
            source_results=source_results, analyses_triggered=analyses,
            view_written=view_written, heartbeat_written=True,
            stops=tuple(stops), last_error=self._last_error)
        self._write_heartbeat(phase, source_results, report.stops)
        return report

    def run_forever(self, *, interval_s: float = 60.0) -> None:
        """The independent loop (directive §7: the runner never depends on
        an agent session). Stops on the graceful stopfile; the emergency
        stopfile disables future instances too. A crashing tick is
        recorded and survived — one module's crash never kills the
        process."""
        while True:
            try:
                report = self.tick()
            except Exception as exc:
                self._last_error = f"tick_crash: {type(exc).__name__}: {exc}"
                self._write_heartbeat("TICK_CRASH", (), ())
                if self._state_root.resolve("runtime/STOP_ALL").exists() or \
                        self._state_root.resolve("runtime/STOP").exists():
                    return
                self._sleep(interval_s)
                continue
            if "GRACEFUL_STOP" in report.stops or \
                    "EMERGENCY_STOP_ACTIVE" in report.stops:
                return
            self._sleep(interval_s)

    # -- internals ---------------------------------------------------------------

    def _pump_stream(self) -> int:
        assert self._stream is not None
        before = self._stream.stats.messages
        for _ in range(self._max_stream_steps):
            if self._stream.state.value == "STOPPED":
                break
            if not self._stream.step():
                break
        if self._stream.stats.stop_reason:
            self._stream_stop = self._stream.stats.stop_reason
        return self._stream.stats.messages - before

    def _stream_state_label(self) -> str:
        assert self._stream is not None
        failure = self._stream.stats.last_transport_failure
        if self._stream.state.value == "STOPPED":
            label = f"STOPPED:{self._stream.stats.stop_reason or 'UNKNOWN'}"
            if failure:
                label += f" (last failure: {failure[:140]})"
            return label
        if failure and self._stream.stats.errors:
            return f"{self._stream.state.value} (last failure: {failure[:140]})"
        return str(self._stream.state.value)

    # -- D2 data-health classification (2026-12-09) ----------------------------

    def _session_open_utc(self, now: dt.datetime) -> dt.datetime | None:
        try:
            session = self._calendar.session(
                now.astimezone(dt.timezone.utc).date())
            return session.open_utc()
        except (CalendarError, AttributeError):
            return None

    def _classify_health(self, phase: str, now: dt.datetime) -> None:
        if self._stream is None:
            self._last_health = None
            return
        bars = self._collector.monitor.bars_ingested \
            if self._collector is not None else 0
        self._last_health = classify_stream_health(
            transport_state=self._stream.state.value,
            session_phase=phase,
            session_open_utc=self._session_open_utc(now),
            now=now,
            last_frame_at=self._stream.stats.last_message_at,
            frames_received=self._market_frames,
            bars_ingested=bars)

    def _load_poll_state(self) -> None:
        path = self._state_root.resolve("runtime/poll_state.json")
        if not path.exists():
            return
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            self._last_source_poll = dict(state.get("last_poll") or {})
            self._last_source_results = dict(
                state.get("last_results") or {})
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    def _save_poll_state(self, now: dt.datetime,
                         results: Mapping[str, str]) -> None:
        """Persist last-wire instants + last REAL results so cadence
        survives restarts and refusal reasons stay readable after the
        tick. CADENCE_WAIT/SKIPPED are non-outcomes: merging only real
        results keeps a source's last refusal (or OK) readable no matter
        how many idle ticks follow (found live 2026-12-09: a tick-2
        CADENCE_WAIT overwrote the tick-1 refusal reason)."""
        for source_id, result in results.items():
            if source_id in _NON_OUTCOME_RESULTS:
                continue
            self._last_source_results[source_id] = str(result)
        path = self._state_root.resolve("runtime/poll_state.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({
            "last_poll": dict(self._last_source_poll),
            "last_results": dict(self._last_source_results),
            "updated_utc": now.isoformat(),
        }, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def _persist_new_bars(self) -> int:
        """Append newly-collected REAL OHLCV bars to
        ``stream/bars/<date>.jsonl`` (2026-12-09 directive §2: checkpoint
        watermarks are not persistence — the bars themselves must land on
        disk every tick). Dedup by (asset, minute-open); rows carry the
        full contract-ready OHLCV plus honest receipt instants."""
        if self._collector is None:
            return 0
        try:
            bars = self._collector.store.load_all()
        except Exception:
            return 0
        fresh = [b for b in bars
                 if (b.asset_id, b.ts_event_utc.isoformat())
                 not in self._persisted_bar_keys]
        if not fresh:
            return 0
        written = 0
        by_day: dict[str, list[Any]] = {}
        for bar in fresh:
            key = (bar.asset_id, bar.ts_event_utc.isoformat())
            self._persisted_bar_keys.add(key)
            day = bar.ts_event_utc.astimezone(dt.timezone.utc) \
                .date().isoformat()
            by_day.setdefault(day, []).append(bar)
        for day, day_bars in by_day.items():
            path = self._state_root.resolve(f"stream/bars/{day}.jsonl")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                for bar in day_bars:
                    fh.write(json.dumps({
                        "asset_id": bar.asset_id,
                        "ts_event_utc": bar.ts_event_utc.isoformat(),
                        "ts_available_utc": bar.ts_available_utc.isoformat(),
                        "interval": canonical_interval(
                        str(getattr(bar, "interval", "1m"))),
                        "open": str(bar.open), "high": str(bar.high),
                        "low": str(bar.low), "close": str(bar.close),
                        "volume": str(bar.volume),
                        "source": str(bar.source),
                        "adjustment": str(getattr(bar, "adjustment", "RAW")),
                        "quality": str(getattr(bar, "quality", "GOOD")),
                    }, sort_keys=True) + "\n")
                    written += 1
        if written:
            self._bars_persisted_cumulative += written
            self._last_bar_persist_at = self._clock()
        return written

    def _mark_day_persisted(self, day: dt.date | None) -> None:
        """After a recovery sweep hydrated a day's persisted bars into
        the in-memory store, seed the persistence dedup set from the
        SAME file — otherwise the next ``_persist_new_bars`` would
        append every hydrated row straight back (duplicate lines in the
        daily jsonl)."""
        if day is None:
            return
        path = self._state_root.resolve(
            f"stream/bars/{day.isoformat()}.jsonl")
        if not path.exists():
            return
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            self._last_error = f"persist_seed: {exc}"
            return
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                ts = dt.datetime.fromisoformat(
                    str(row["ts_event_utc"]).replace("Z", "+00:00"))
                self._persisted_bar_keys.add((
                    row["asset_id"],
                    ts.astimezone(dt.timezone.utc).isoformat()))
            except (ValueError, KeyError):
                continue

    def _load_analysis_state(self) -> None:
        """§4: analyzed events + cooldown survive process restarts —
        a restart must never re-analyze the store or reset the cadence."""
        path = self._state_root.resolve("runtime/analysis_state.json")
        if not path.exists():
            return
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            self._analyzed_events = set(state.get("analyzed_events", []))
            self._reply_failures = state.get("reply_failures", {})
            self._fired_windows = set(state.get("fired_windows", []))
            last = state.get("last_analysis_at")
            self._last_analysis_at = (
                dt.datetime.fromisoformat(last) if last else None)
        except (OSError, ValueError, json.JSONDecodeError):
            pass   # corrupt state = cold start (honest; never crashes)

    def _save_analysis_state(self) -> None:
        path = self._state_root.resolve("runtime/analysis_state.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({
            "reply_failures": self._reply_failures,
            "analyzed_events": sorted(self._analyzed_events),
            "fired_windows": sorted(self._fired_windows),
            "last_analysis_at": self._last_analysis_at.isoformat()
            if self._last_analysis_at else None,
        }, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def _save_assessment(self) -> None:
        """The fused assessment lands on disk the moment it exists —
        a restart (or the dashboard renderer) must never find the view
        MISSING while a real synthesis has already happened today."""
        if self._assessment is None:
            return
        path = self._state_root.resolve("runtime/assessment_latest.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = assessment_payload(self._assessment)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True, default=str),
                       encoding="utf-8")
        os.replace(tmp, path)

    def _load_assessment(self) -> None:
        path = self._state_root.resolve("runtime/assessment_latest.json")
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            self._assessment = SimpleNamespace(**payload)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass   # corrupt file = no restored assessment (honest)

    def _save_fundamentals(self, doc: Any) -> None:
        """The latest structured-facts document (edgar_xbrl) persists so
        the fundamentals view survives restarts."""
        if not isinstance(doc, Mapping):
            return
        path = self._state_root.resolve("runtime/fundamentals_latest.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dict(doc), sort_keys=True, default=str),
                       encoding="utf-8")
        os.replace(tmp, path)

    def _load_fundamentals(self) -> None:
        path = self._state_root.resolve("runtime/fundamentals_latest.json")
        if not path.exists():
            return
        try:
            self._latest_fundamentals = json.loads(
                path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    # -- §6 macro structured facts (BLS/BEA) ------------------------------------

    def _save_macro_docs(self) -> None:
        """The latest macro-facts doc per (source, series label) persists
        so the dashboard's BLS/BEA block survives restarts."""
        path = self._state_root.resolve("runtime/macro_latest.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._macro_docs, sort_keys=True,
                                  default=str), encoding="utf-8")
        os.replace(tmp, path)

    def _load_macro_docs(self) -> None:
        path = self._state_root.resolve("runtime/macro_latest.json")
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                self._macro_docs = payload
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    def _poll_sources(self, now: dt.datetime) -> dict[str, str]:
        results: dict[str, str] = {}
        for source_id, executor in self._executors.items():
            try:
                if not should_poll(source_id, now, self._calendar):
                    results[source_id] = "SKIPPED"
                    continue
                # per-source cadence (2026-12-09 §6 live finding #9): a
                # feed polled every tick burns its day cap on unchanged
                # content (fed 400 = 6.7 h at 60 s ticks) — honor the
                # declared cadence between WIRES
                last = self._last_source_poll.get(source_id)
                cadence_s = _POLL_CADENCE_S.get(source_id)
                if last is not None and cadence_s is not None:
                    try:
                        elapsed = (now - dt.datetime.fromisoformat(last)
                                   ).total_seconds()
                        if elapsed < cadence_s:
                            results[source_id] = "CADENCE_WAIT"
                            continue
                    except ValueError:
                        pass
                result = executor.fetch_page({})
            except Exception as exc:
                # ExecutorRefused carries .reason; the authorization
                # validator raises ValueError with a REASON: detail message
                message = str(exc)
                reason = getattr(exc, "reason", None) or (
                    message.split(":", 1)[0] if ":" in message
                    else f"ERROR:{type(exc).__name__}")
                results[source_id] = reason
                self._last_error = f"{source_id}: {message}"
                # FAILED requests are cadence-gated too (2026-12-09
                # directive §2): a failing source must not retry every
                # tick — record the wire instant on failure as well
                # (failures consume the wire intent, so the honest
                # cadence is the same as success)
                self._last_source_poll[source_id] = now.isoformat()
                continue
            ingested = 0
            fundamentals_docs = 0
            for event in result.events:
                if not hasattr(event, "event_id"):
                    # a structured-facts document (edgar_xbrl / BLS / BEA)
                    # is not a MarketEvent — kept for the fundamentals
                    # analysis layer, never forced into the event store
                    label = str(getattr(event, "series_label", "") or
                                getattr(event, "series_id", "") or
                                getattr(event, "table_name", "") or "")
                    if getattr(event, "source_id", "") in ("bls_bd",
                                                           "bea_api") \
                            and label:
                        per_source = self._macro_docs.setdefault(
                            str(event.source_id), {})
                        per_source[label] = dict(event)
                        self._save_macro_docs()
                    else:
                        self._latest_fundamentals = event
                        self._save_fundamentals(event)
                    fundamentals_docs += 1
                    continue
                ingest = self._store.append(event)
                if str(ingest.status) == "INGESTED" or \
                        getattr(ingest.status, "name", "") == "INGESTED":
                    ingested += 1
            results[source_id] = "OK"
            self._last_source_poll[source_id] = now.isoformat()
        return results

    def _scheduled_window_due(self, now: dt.datetime) -> str | None:
        """The earliest unfired §6 window at/before now (UTC), or None."""
        now_utc = now.astimezone(dt.timezone.utc)
        today = now_utc.date().isoformat()
        hhmm = now_utc.strftime("%H:%M")
        for window in _SYNTHESIS_WINDOWS_UTC:
            key = f"{today}T{window}"
            if window <= hhmm and key not in self._fired_windows:
                return key
        return None

    def _maybe_analyze(self, now: dt.datetime) -> int:
        events = self._store.effective_view(now)
        # directive §6 (2026-12-09): FIELD-LEVEL transmission scope —
        # only scoped sources' events reach the analyzer; unscoped
        # sources stay local-only whatever their per-event flags claim
        licensed = [e for e in events
                    if e.source_id in _LLM_LICENSED_SOURCES
                    and hasattr(e, "event_id")]
        fresh = [e for e in licensed
                 if e.event_id not in self._analyzed_events
                 and self._reply_failures.get(e.event_id, 0) < _MAX_REPLY_ATTEMPTS]
        significant = any(
            str(getattr(e.category, "value", e.category)) == "MONETARY"
            and e.credibility == "OFFICIAL_PRIMARY" for e in fresh)
        # §6 综合研判 (2026-12-09 operator ruling): a scheduled window
        # carries fresh licensed events to the model even with no Fed
        # trigger — a significant monetary event still fires immediately
        window_key = self._scheduled_window_due(now)
        if not significant and not (window_key is not None and fresh):
            return 0
        # only events not yet analyzed go to the model (§5 低频事件驱动:
        # the ledger showed whole-store re-analysis each trigger — 91
        # calls/day; found on the live ledger, 2026-12-08 §6)
        if self._last_analysis_at is not None and \
                (now - self._last_analysis_at).total_seconds() < \
                self._llm_min_interval_s:
            return 0
        # §4 批量综合: consume the backlog in bounded batches — never one
        # mega-burst of per-event calls
        fresh = fresh[:_MAX_EVENTS_PER_SYNTHESIS]
        refused: list[str] = []

        def record_failure(event_id: str) -> None:
            refused.append(event_id)
            self._reply_failures[event_id] = self._reply_failures.get(event_id, 0) + 1

        try:
            # C4 (2026-12-10): the runtime's own persisted macro
            # (BLS/BEA) + fundamentals facts join the synthesis context —
            # bounded, provenance-tagged; lazy import breaks the
            # fused_synthesis ↔ runtime module cycle
            from apps.r10_runtime.fused_synthesis import load_market_context
            market_context = load_market_context(self._state_root)
            extra = ({"market_context": market_context}
                     if market_context is not None else {})
            assessment = run_unified_synthesis(
                events=fresh, on_bad_reply=record_failure,
                bar_store=self._collector.store
                if self._collector is not None else MinuteBarStore(),
                llm=self._llm, asof_utc=now, symbols=self._symbols,
                llm_licensed_sources=_LLM_LICENSED_SOURCES, **extra)
        except Exception as exc:
            # honest refusal (e.g. REPLY_UNPARSABLE) + refusal COOLDOWN
            # (review fix 6): the next attempt waits for the interval —
            # never a per-minute retry against a poisoned reply
            self._last_error = f"ANALYSIS_REFUSED:{exc}"
            self._last_analysis_at = now
            self._save_analysis_state()
            return 0
        self._assessment = assessment
        self._save_assessment()
        if window_key is not None and not significant:
            # the window caused this synthesis: mark it consumed — the
            # fired-window state persists across restarts
            self._fired_windows.add(window_key)
        self._last_analysis_at = now
        for outcome in assessment.outcomes:
            self._analyzed_events.add(outcome.event_id)
            self._reply_failures.pop(outcome.event_id, None)
        if refused:
            self._last_error = f"ANALYSIS_PARTIAL:REPLY_UNPARSABLE:{len(refused)}"
        elif (self._last_error or "").startswith(("ANALYSIS_PARTIAL:", "ANALYSIS_REFUSED:")):
            self._last_error = None
        self._save_analysis_state()
        return 1

    def _root_stopfile(self) -> str | None:
        if self._state_root.resolve("runtime/STOP").exists():
            return "GRACEFUL_STOP"
        return None

    def _write_view(self, now: dt.datetime, stream_state: str,
                    source_results: Mapping[str, str]) -> bool:
        snapshot: dict[str, Any] = {}
        last_close: dict[str, Any] = {}
        if self._collector is not None:
            snapshot = self._collector.monitor.snapshot()
            seen: dict[str, Any] = {}
            try:
                for bar in self._collector.store.load_all():
                    prev = seen.get(bar.asset_id)
                    if prev is None or bar.ts_event_utc > prev:
                        seen[bar.asset_id] = bar.ts_event_utc
            except Exception:
                seen = {}
            last_close = dict(seen)
        provenance = {source_id: ("SIM" if source_id.endswith("_sim")
                                  else "REAL")
                      for source_id in self._executors}
        view = build_market_state_view(
            stream_snapshot=snapshot,
            coverage_by_source={k: {"status": v}
                                for k, v in source_results.items()},
            coverage_days=(now.astimezone(dt.timezone.utc).date()
                           .isoformat(),),
            assessment_status="PRESENT" if self._assessment is not None
            else "MISSING",
            provenance_by_source=provenance,
            generated_at=now,
            last_bar_close=last_close,
            market_read=(getattr(self._assessment, "market_read", "")
                         if self._assessment is not None else ""),
            aftermath="",
        )
        path = self._state_root.resolve("runtime/view_latest.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(view), sort_keys=True, indent=2,
                                  default=str), encoding="utf-8")
        os.replace(tmp, path)
        return True

    def _write_heartbeat(self, phase: str,
                         source_results: Mapping[str, str],
                         stops: tuple[str, ...]) -> None:
        path = self._state_root.resolve("runtime/heartbeat.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        beat = {
            "pid": os.getpid(),
            "tick_index": self._tick_index,
            "phase": phase,
            "last_tick_utc": self._clock().isoformat(),
            "last_error": self._last_error,
            "stops": list(stops),
            "modules": {
                "stream": self._stream_state_label()
                if self._stream is not None else
                (self._stream_blocked or "OFF"),
                "sources": dict(source_results),
                "analysis": {
                    "provenance": self._llm_provenance,
                    "last_analysis_at": self._last_analysis_at.isoformat()
                    if self._last_analysis_at else None,
                },
            },
        }
        # D2 observability (2026-12-09): the stream's insides on disk —
        # frame/persist counters, queue depths, freshness and the
        # session-aware health verdict, so SUBSCRIBED-but-starving can
        # never again be invisible in-process
        if self._stream is not None and self._collector is not None \
                and self._last_health is not None:
            try:
                beat["modules"]["stream_diagnostics"] = \
                    collect_stream_diagnostics(
                        stream=self._stream, collector=self._collector,
                        now=self._clock(),
                        market_frames_received=self._market_frames,
                        bars_persisted_cumulative=self._bars_persisted_cumulative,
                        last_bar_persist_at=self._last_bar_persist_at,
                        health=self._last_health)
            except Exception as exc:
                beat["modules"]["stream_diagnostics"] = {
                    "error": f"diagnostics_unavailable: {exc}"}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(beat, sort_keys=True, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)


def _derive_store_activations(
    authorizations: Mapping[str, Any],
) -> dict[str, InfoSourceActivation]:
    """Storage activations derived from the structured source
    authorizations: an authorized source may store; the wire gates
    (interface/rate/budget) remain the executor's responsibility."""
    activations: dict[str, InfoSourceActivation] = {}
    for source_id, auth in authorizations.items():
        activations[source_id] = InfoSourceActivation(
            source_id=source_id,
            allowed=True,
            data_categories=_ALL_CATEGORIES,
            min_interval_seconds=0,
            storage_allowed=True,
            research_use_allowed=True,
            llm_transmission_allowed=(
                str(getattr(auth, "category", "")) == "public_press"
                or source_id == "fed_press"),
            retention_days=90,
            authorization_ref=(
                f"{source_id}:{getattr(auth, 'interface_host', 'record')}"),
            attested_by="operator (structured source authorization record)",
            attested_at=getattr(auth, "valid_from",
                                dt.datetime.now(dt.timezone.utc))
            .date().isoformat(),
        )
    return activations
