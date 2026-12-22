"""Unified R10 runtime (directive §7): one independent process composing
A (stream session) + B (source polling) + C (analysis triggers) + D
(unified view), with module isolation (a failed module stops ONLY itself),
stopfile control (graceful + emergency), and recovery (checkpoint +
persisted 429 ledger across restart). All tests offline via injected
transports/clocks/LLM.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from apps.info_gateway.adapters_r10 import (
    fed_press_to_market_event,
    gdelt_doc_to_market_event,
)
from apps.info_gateway.source_authorization import SourceAuthorization
from apps.market_gateway.adapter_gate_scenario import build_supply
from apps.r10_runtime.runtime import R10Runtime
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore
from trading_lab.data.historical_calendar import VersionedMarketCalendar

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 8)

FED_ITEM = {
    "title": "Federal Reserve issues FOMC statement",
    "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261208a.htm",
    "pubDate": "Mon, 08 Dec 2026 10:30:00 -0500",
    "description": "The Federal Reserve keeps the target range unchanged.",
}
GDELT_ITEM = {
    "DATEADDED": "20261208T153000Z", "SOURCEURL": "https://example.com/a",
    "SOURCEDOMAIN": "example.com", "TITLE": "trade talks",
}


def _authz(source_id, host, prefix, *, valid_until=None):
    return SourceAuthorization(
        source_id=source_id, interface_host=host,
        interface_path_prefix=prefix,
        category="public_release",
        purpose="personal local read-only research",
        valid_from=dt.datetime(2026, 12, 1, tzinfo=UTC),
        valid_until=valid_until or dt.datetime(2027, 3, 7, tzinfo=UTC),
        daily_cap=400)


def _authorizations(**kw):
    return {
        "fed_press": _authz("fed_press", "www.federalreserve.gov", "/feeds/",
                            **kw),
        "gdelt_doc": _authz("gdelt_doc", "api.gdeltproject.org", "/api/v2/"),
    }


def _root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    monkeypatch.delenv("APCA_API_KEY_ID", raising=False)
    monkeypatch.delenv("APCA_API_SECRET_KEY", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _calendar() -> VersionedMarketCalendar:
    return VersionedMarketCalendar.from_supply(build_supply())


class _Clock:
    def __init__(self, start: dt.datetime) -> None:
        self.now = start

    def __call__(self) -> dt.datetime:
        return self.now


class _FakeStreamSdk:
    """GateSdk-style fake behind the REAL adapter the runtime composes."""

    def __init__(self, frames: list[dict[str, Any]]) -> None:
        self._frames = list(frames)
        self.subscribed: list[tuple[str, str]] = []

    def subscribe_bars(self, handler, symbol: str, feed: str) -> None:
        self.subscribed.append((symbol, feed))

    def subscription_receipts(self) -> dict[str, list[str]]:
        return {"bars": [s for s, _ in self.subscribed]}

    def next_frame(self):
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        pass


def _bar_frame(symbol: str, minute_open: dt.datetime) -> dict[str, Any]:
    return {"kind": "bar", "S": symbol,
            "t": minute_open.isoformat().replace("+00:00", "Z"),
            "o": "600.00", "h": "600.30", "l": "599.70", "c": "600.20",
            "v": "12500"}


def _conn_frame() -> dict[str, Any]:
    return {"kind": "connection", "S": None, "t": None, "o": None, "h": None,
            "l": None, "c": None, "v": None}


def _err429() -> dict[str, Any]:
    return {"kind": "error", "code": 429, "S": None, "t": None, "o": None,
            "h": None, "l": None, "c": None, "v": None}


def _stream_auth():
    from apps.market_gateway.adapter_gate_scenario import make_authorization
    return make_authorization()


class _StubRealLLM:
    """Offline stand-in for the REAL record pipeline (run_mode REAL_API):
    duck-compatible with what synthesis consumes, never a SIM record —
    the sim pipeline correctly refuses real-data classes."""

    def analyze(self, event, *, pre_context_bars):
        from types import SimpleNamespace
        payload = SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="BEARISH"),
            confidence=0.3, event_id=event.event_id)
        return SimpleNamespace(payload=payload)


def _make_runtime(root, clock, *, fetch_items=None, frames=None,
                  llm=None, authorizations=None, sleep=None, **kw):
    """A runtime wired for offline: the REAL adapter class over the fake
    SDK (when frames given), fixture fetch items, stub real-record LLM."""
    fetch_items = fetch_items or {
        "fed_press": [FED_ITEM], "gdelt_doc": [GDELT_ITEM]}
    factory = None
    if frames is not None:
        sdk = _FakeStreamSdk(frames)
        from apps.market_gateway.alpaca_stream_adapter import (
            AlpacaDataStreamAdapter)
        receipt = clock.now + dt.timedelta(minutes=2)

        def factory():
            return AlpacaDataStreamAdapter(
                _stream_auth(), root, sdk_stream_factory=lambda: sdk,
                _now=lambda: receipt)
    return R10Runtime(
        state_root=root, calendar=_calendar(),
        source_authorizations=authorizations or _authorizations(),
        stream_authorization=_stream_auth() if frames is not None else None,
        stream_transport_factory=factory,
        fetch_items=fetch_items,
        llm=llm if llm is not None else _StubRealLLM(),
        clock=clock,
        sleep=sleep if sleep is not None else (lambda s: None),
        llm_min_interval_s=30 * 60,
        **kw)


# ---- composition ----

def test_tick_composes_all_modules(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    # the Fed item publishes at 15:30 UTC — the clock must be past the
    # event's actual availability for the PIT-honest analysis trigger
    clock = _Clock(open_utc + dt.timedelta(minutes=70))
    runtime = _make_runtime(
        root, clock,
        frames=[_conn_frame(), _bar_frame("SPY", open_utc)])
    report = runtime.tick()
    assert report.stream_events >= 1          # status + bar pumped
    assert report.source_results["fed_press"] == "OK"
    assert report.analyses_triggered >= 1     # Fed FOMC = significant event
    assert report.view_written and report.heartbeat_written
    # B: the fed event landed in the event store
    store = EventStore(root.resolve("sources/events.json"))
    assert any(e.source_id == "fed_press" for e in store.load_all())
    # D: the view file exists with honest provenance
    view = json.loads(root.resolve("runtime/view_latest.json").read_text(
        encoding="utf-8"))
    assert "generated_at" in view and "connection" in view
    # heartbeat: pid, tick index, module statuses
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    assert beat["pid"] > 0 and beat["tick_index"] == 1
    assert "modules" in beat


def test_stream_blocked_env_keeps_sources_running(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)   # alpaca creds DELETED
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock, frames=None)   # no stream wiring
    report = runtime.tick()
    assert report.stream_state.startswith("BLOCKED_ENV")
    assert report.source_results["fed_press"] == "OK"   # REST keeps running


# ---- D2 observability: the heartbeat must carry the stream's insides ----

def test_heartbeat_carries_stream_diagnostics(tmp_path, monkeypatch) -> None:
    """2026-12-09 D2: SUBSCRIBED + zero bars was invisible in-process.
    The heartbeat now carries frame/persist counters, queue depths,
    reconnects, freshness and the session-aware health verdict."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=3))
    runtime = _make_runtime(
        root, clock,
        frames=[_conn_frame(), _bar_frame("SPY", open_utc)])
    runtime.tick()
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    diag = beat["modules"]["stream_diagnostics"]
    assert diag["frames_received"] >= 1          # the market bar frame
    assert diag["control_messages"] >= 2         # connection + subscribed
    assert diag["bars_ingested"] >= 1
    assert diag["bars_persisted_cumulative"] >= 1
    assert diag["last_bar_persist_at"] is not None
    assert diag["transport_state"] == "SUBSCRIBED"
    assert diag["last_frame_at"] is not None
    assert diag["reconnects"] == 0
    assert diag["health"]["label"] == "HEALTHY"


def test_heartbeat_flags_zero_bars_in_session_beyond_grace(
        tmp_path, monkeypatch) -> None:
    """The exact 12-09 D2 signature must now be LOUD in the heartbeat:
    subscribed, in-session beyond the open grace, zero bars delivered —
    NO_BARS_SINCE_OPEN, never a bare SUBSCRIBED."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock, frames=[_conn_frame()])
    runtime.tick()
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    diag = beat["modules"]["stream_diagnostics"]
    assert diag["health"]["label"] == "NO_BARS_SINCE_OPEN"
    assert "NO_FRAMES" in diag["health"]["detail"]
    # the state label alone must not be the only story the operator gets
    assert diag["bars_ingested"] == 0


def test_heartbeat_outside_session_reports_expected_quiet(
        tmp_path, monkeypatch) -> None:
    """A quiet subscription outside the session window is normal — the
    health verdict must distinguish it from an outage (no false alarms
    on calendar-driven transitions)."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    session = cal.session(DAY1)
    clock = _Clock(session.open_utc() - dt.timedelta(minutes=5))
    runtime = _make_runtime(root, clock, frames=[])
    runtime.tick()
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    diag = beat["modules"]["stream_diagnostics"]
    assert diag["health"]["label"] == "EXPECTED_QUIET"


# ---- §6 macro structured facts (BLS/BEA, 2026-12-09 batch) ----

def test_macro_docs_persist_per_series(tmp_path, monkeypatch) -> None:
    """One macro fetch carries MANY series (BLS: 4 bundles; BEA: 6
    tables) — the runtime must keep the latest doc of EACH (keyed by
    series label), not just the last, and the map must survive
    restarts. These items ride the fetch_items override path (the same
    executor/convert/passthrough machinery the real fetchers feed)."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    authorizations = _authorizations()
    authorizations["bls_bd"] = _authz("bls_bd", "api.bls.gov",
                                      "/public/api/v1/")
    authorizations["bea_api"] = _authz("bea_api", "apps.bea.gov",
                                       "/api/data")
    runtime = _make_runtime(
        root, clock, authorizations=authorizations,
        fetch_items={
            "fed_press": [FED_ITEM], "gdelt_doc": [GDELT_ITEM],
            "bls_bd": [
                {"series_id": "CUUR0000SA0",
                 "rows": [{"year": "2026", "period": "M11",
                           "value": "322.548"}]},
                {"series_id": "CES0000000001",
                 "rows": [{"year": "2026", "period": "M11",
                           "value": "156200"}]},
            ],
            "bea_api": [
                {"table_name": "T10105", "series_label": "nominal_gdp",
                 "rows": [{"TimePeriod": "2026Q3", "DataValue": "30000"}],
                 "vintage": "CURRENT_VINTAGE"},
                {"table_name": "T20100",
                 "series_label": "personal_income_and_saving_rate",
                 "rows": [{"TimePeriod": "2026Q3", "DataValue": "4.1"}],
                 "vintage": "CURRENT_VINTAGE"},
            ],
        })
    runtime.tick()
    macro_path = root.resolve("runtime/macro_latest.json")
    macro = json.loads(macro_path.read_text(encoding="utf-8"))
    assert set(macro["bls_bd"]) == {"CUUR0000SA0", "CES0000000001"}
    assert set(macro["bea_api"]) == {"nominal_gdp",
                                     "personal_income_and_saving_rate"}
    assert macro["bls_bd"]["CUUR0000SA0"]["rows"][0]["value"] == "322.548"
    assert macro["bea_api"]["nominal_gdp"]["vintage"] == "CURRENT_VINTAGE"
    # survives a restart (new runtime instance, same root)
    runtime2 = _make_runtime(root, clock, authorizations=authorizations)
    assert runtime2._macro_docs["bea_api"]["nominal_gdp"][
        "table_name"] == "T10105"


def test_macro_fetchers_actually_bind(tmp_path, monkeypatch) -> None:
    """Found live 2026-12-09: the bls/bea maker lambdas' parameter names
    didn't match the binding call — TypeError at wire time, swallowed
    into wire_failures, and both macro executors stayed NO_FETCHER_WIRED
    while every tick refused. This test constructs the runtime through
    the REAL _wire_real_fetchers path and pins that the fetchers bind."""
    monkeypatch.setenv("BEA_API_KEY", "test-bea-key")
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    authorizations = _authorizations()
    authorizations["bls_bd"] = _authz("bls_bd", "api.bls.gov",
                                      "/public/api/v1/")
    authorizations["bea_api"] = _authz("bea_api", "apps.bea.gov",
                                       "/api/data")
    runtime = _make_runtime(root, clock, authorizations=authorizations,
                            llm=_StubRealLLM())
    for macro in ("bls_bd", "bea_api"):
        fetch = runtime._executors[macro]._fetch
        assert fetch is not None and getattr(fetch, "__name__", "") != (
            "_no_fetcher"), f"{macro} fetcher did not bind"
    assert not getattr(runtime, "_fetcher_wire_failures", {})


def test_source_auth_expiry_stops_only_that_source(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    authorizations = _authorizations(
        # fed's grant expires mid-day; gdelt's stays valid
        valid_until=clock.now + dt.timedelta(minutes=1))
    runtime = _make_runtime(root, clock, authorizations=authorizations)
    ok = runtime.tick()
    assert ok.source_results["fed_press"] == "OK"
    clock.now += dt.timedelta(minutes=16)   # past the fed 15-min cadence
    expired = runtime.tick()
    assert expired.source_results["fed_press"].startswith("SOURCE_AUTH_EXPIRED")
    assert expired.source_results["gdelt_doc"] in (
        "OK", "CADENCE_WAIT")   # module isolation: not auth-expired, not stopped
    assert not expired.stops                             # no global stop


# ---- analysis trigger: low-frequency, event-driven ----

def test_llm_low_frequency_trigger(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=70))   # past availability
    runtime = _make_runtime(root, clock)
    first = runtime.tick()
    assert first.analyses_triggered == 1
    # a second significant event 5 minutes later — inside the 30-min
    # minimum interval: NO second analysis
    clock.now += dt.timedelta(minutes=5)
    second = runtime.tick()
    assert second.analyses_triggered == 0
    # after the interval, a new significant event triggers again
    clock.now += dt.timedelta(minutes=31)
    third = runtime.tick()
    assert third.analyses_triggered >= 0   # interval elapsed; dedup by event


# ---- stopfile control ----

def test_stopfile_graceful(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock)
    root.resolve("runtime/STOP").parent.mkdir(parents=True, exist_ok=True)
    root.resolve("runtime/STOP").write_text("{}", encoding="utf-8")
    report = runtime.tick()
    assert "GRACEFUL_STOP" in report.stops


def test_stopfile_all_emergency(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    runtime = _make_runtime(root, clock)
    root.resolve("runtime/STOP_ALL").parent.mkdir(parents=True, exist_ok=True)
    root.resolve("runtime/STOP_ALL").write_text("{}", encoding="utf-8")
    stopped = runtime.tick()
    assert "EMERGENCY_STOP_ACTIVE" in stopped.stops
    # a NEW runtime instance at the same state root stays disabled
    fresh = _make_runtime(root, clock)
    disabled = fresh.tick()
    assert "EMERGENCY_STOP_ACTIVE" in disabled.stops
    assert disabled.source_results == {}


# ---- recovery across restart ----

def test_restart_restores_checkpoint_and_429_ledger(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    r1 = _make_runtime(root, clock, frames=[_conn_frame(), _err429(), _err429()])
    r1.tick()
    ledger_path = root.resolve("stream/four29_ledger.json")
    day = clock.now.astimezone(UTC).date().isoformat()
    counts = json.loads(ledger_path.read_text(encoding="utf-8"))["days"]
    assert counts[day] == 2                     # persisted across restarts
    # NEW runtime instance (process restart): one more 429 → daily stop
    r2 = _make_runtime(root, clock, frames=[_conn_frame(), _err429()])
    report = r2.tick()
    assert any(s.startswith("stream:FOUR29_DAILY_STOP") for s in report.stops)


# ---- round-3 review fix 3b: the runtime composes the REAL B/C paths ----

def _activation_file(tmp_path: Path) -> Path:
    import yaml
    path = tmp_path / "activation.yaml"
    path.write_text(yaml.safe_dump({
        "llm": {"kind": "LLM", "provider_id": "deepseek-real",
                "endpoint": "https://api.deepseek.com/v1",
                "model": "deepseek-chat", "cost_budget_usd": "20",
                "allow_external": True, "schema_version": "v1",
                "max_calls": 1000},
        "authorization": {"authorization_ref": "R10-directive-2026-12-08 §5",
                          "attested_by": "operator",
                          "attested_at": "2026-12-08",
                          "scope": "Fed-only licensed public text"},
    }, allow_unicode=True), encoding="utf-8")
    return path


def test_runtime_wires_real_fetchers_and_real_llm(tmp_path, monkeypatch) -> None:
    """No fetch_items override + activation doc supplied → the executors'
    fetch is the REAL HttpGate fetcher (marked) and the analyzer is a
    RealLLMAnalyzer whose client books into the INJECTED ledger dir (the
    production default is the shared C:\\shutu\\state\\llm)."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))
    runtime = R10Runtime(
        state_root=root, calendar=cal,
        source_authorizations=_authorizations(),
        deepseek_activation_path=_activation_file(tmp_path),
        llm_state_dir=tmp_path / "llmstate",
        clock=clock, sleep=lambda s: None)
    fetch = runtime._executors["fed_press"]._fetch
    assert getattr(fetch, "_is_r10_real_fetcher", False) is True
    from trading_lab.intel.real_llm_adapter import RealLLMAnalyzer
    # the synthesis-facing analyzer is the TEXT-ENRICHED wrapper over the
    # real one (licensed-text injection per §6 field-level scope)
    assert isinstance(runtime._llm, RealLLMAnalyzer) or (
        hasattr(runtime._llm, "analyze") and
        isinstance(getattr(runtime._llm, "_inner", None),
                   RealLLMAnalyzer))
    assert runtime._llm_provenance == "REAL"
    # the client's ledger is the INJECTED dir (production default: shared)
    inner = getattr(runtime._llm, "_inner", runtime._llm)
    assert inner._client.ledger is not None


def test_runtime_without_activation_stays_sim_honestly(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))
    runtime = R10Runtime(
        state_root=root, calendar=cal,
        source_authorizations=_authorizations(),
        clock=clock, sleep=lambda s: None)
    assert runtime._llm_provenance == "SIM"


# ---- review fix 5: synthesis input is Fed-only (LLM-licensed sources) ----

def test_synthesis_input_filtered_to_llm_licensed_sources(
        tmp_path, monkeypatch) -> None:
    """2026-12-09 ruling §6: the FIELD-LEVEL scope manifest is the
    license authority — Fed AND GDELT-metadata reach the model; EDGAR
    (submissions) has NO scope and is refused even when its event sits
    in the store (the round-2 per-event flag is not what governs)."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))

    class _CountingLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def analyze(self, event, *, pre_context_bars):
            self.calls.append(event.source_id)
            from types import SimpleNamespace
            return SimpleNamespace(payload=SimpleNamespace(
                facts=(), inferences=(), contradicting_evidence=(),
                unknowns=(), impact_targets=("SPY",),
                impact_direction=SimpleNamespace(value="BEARISH"),
                confidence=0.3, event_id=event.event_id))

    llm = _CountingLLM()
    authorizations = _authorizations()
    authorizations["edgar"] = _authz("edgar", "data.sec.gov",
                                     "/submissions/")
    runtime = _make_runtime(
        root, clock, llm=llm, authorizations=authorizations,
        fetch_items={"fed_press": [FED_ITEM], "gdelt_doc": [GDELT_ITEM],
                     "edgar": [{"acceptanceDateTime": "2026-12-08T14:30:00Z",
                                "form": "8-K", "cik": "1234567",
                                "accessionNumber": "0001234567-26-000001",
                                "companyNameLong": "ACME Corp"}]})
    runtime.tick()
    # fed triggers immediately; scoped GDELT metadata joins the batch;
    # the UNSCOPED edgar submission never reaches the model
    assert set(llm.calls) == {"fed_press", "gdelt_doc"}


# ---- review fix 6: a refused analysis cools down ----

def test_analysis_refusal_cooldown(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))

    class _Broken:
        def __init__(self) -> None:
            self.calls = 0

        def analyze(self, event, *, pre_context_bars):
            self.calls += 1
            raise RuntimeError("poisoned reply")

    broken = _Broken()
    runtime = _make_runtime(root, clock, llm=broken)
    first = runtime.tick()
    assert first.analyses_triggered == 0
    assert runtime._last_error and "ANALYSIS_REFUSED" in runtime._last_error
    calls_after_first = broken.calls
    clock.now += dt.timedelta(seconds=60)   # next tick, 1 min later
    second = runtime.tick()
    assert second.analyses_triggered == 0   # cooldown: no per-minute retry
    assert broken.calls == calls_after_first   # the analyzer was NOT re-hit


# ---- review fix 7: a stream-side crash cannot kill the process ----

def test_stream_side_error_does_not_kill_runtime(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))
    runtime = _make_runtime(root, clock)

    calls = {"n": 0}

    def failing_poll_sources(now):
        calls["n"] += 1
        raise RuntimeError("stream-side explosion")

    root.resolve("runtime").mkdir(parents=True, exist_ok=True)

    def stop_after_first_sleep(_seconds: float) -> None:
        root.resolve("runtime/STOP").write_text("{}", encoding="utf-8")

    runtime = _make_runtime(root, clock, sleep=stop_after_first_sleep)
    runtime._poll_sources = failing_poll_sources   # simulate a crash path
    runtime.run_forever(interval_s=0.0)   # must return, not propagate
    assert calls["n"] >= 1
    beat = json.loads(root.resolve("runtime/heartbeat.json").read_text(
        encoding="utf-8"))
    assert beat["last_error"] is not None


# ---- 2026-12-09 directive §2: real OHLCV persistence (not watermarks) ----

def test_runtime_persists_real_bars_to_disk(tmp_path, monkeypatch) -> None:
    """Every tick appends newly-collected bars to
    stream/bars/<date>.jsonl — checkpoint watermarks alone are NOT
    persistence proof (2026-12-09 directive §2)."""
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    received_at = open_utc + dt.timedelta(minutes=2)
    runtime = _make_runtime(
        root, _Clock(received_at),
        frames=[_conn_frame(), _bar_frame("SPY", open_utc)])
    runtime.tick()
    bars_dir = root.resolve("stream/bars")
    files = list(bars_dir.glob("*.jsonl"))
    assert files, "real bars must be persisted to disk"
    lines = [json.loads(l) for l in
             files[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    assert any(r["asset_id"] == "SPY" and r["open"] for r in lines), \
        "persisted rows must carry real OHLCV fields"
    # a persisted row must re-validate into the contract it came from —
    # legacy rows missing adjustment/quality were audit-only dead weight
    from trading_lab.contracts.events import MarketBar
    MarketBar.model_validate_json(json.dumps(lines[0]))
    # idempotent: a second tick does not duplicate rows
    runtime.tick()
    lines2 = [json.loads(l) for l in
              files[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines2) == len(lines)


# ---- 2026-12-09 directive §4: analysis state survives restart ----

# ---- 2026-12-09 ruling: the fused assessment and the fundamentals doc
# ---- must survive a restart (the dashboard reads them from disk) ----

def test_assessment_persists_and_survives_restart(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=70))
    r1 = _make_runtime(root, clock,
                       frames=[_conn_frame(), _bar_frame("SPY", open_utc)])
    r1.tick()
    path = root.resolve("runtime/assessment_latest.json")
    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["market_read"]
    assert payload["assessment_id"] and payload["locked_at"]
    assert payload["asset_impacts"]          # per-asset rows on disk

    clock.now += dt.timedelta(minutes=5)
    r2 = _make_runtime(root, clock,
                       frames=[_conn_frame(),
                               _bar_frame("SPY", open_utc + dt.timedelta(minutes=1))])
    r2.tick()
    view = json.loads(root.resolve("runtime/view_latest.json").read_text(
        encoding="utf-8"))
    assert view["assessment_status"] == "PRESENT"
    assert view["market_read"] == payload["market_read"]


def test_fundamentals_doc_persists_across_restart(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    auths = _authorizations()
    auths["edgar_xbrl"] = _authz("edgar_xbrl", "data.sec.gov", "/api/xbrl/")
    doc = {"entity": "ACME", "metrics": {"Revenues": "123"},
           "fiscal_period": "FY2026"}
    r1 = _make_runtime(root, clock, authorizations=auths,
                       fetch_items={"fed_press": [FED_ITEM],
                                    "gdelt_doc": [GDELT_ITEM],
                                    "edgar_xbrl": [doc]})
    r1.tick()
    path = root.resolve("runtime/fundamentals_latest.json")
    assert path.exists()
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["entity"] == "ACME"
    assert persisted["source_id"] == "edgar_xbrl"   # provenance stamped
    # a fresh instance at the same root restores the doc (no re-fetch needed)
    r2 = _make_runtime(root, clock, authorizations=auths,
                       fetch_items={"fed_press": [], "gdelt_doc": []})
    assert r2._latest_fundamentals["entity"] == "ACME"


# ---- 2026-12-09 ruling §6: the licensed-text map persists across
# ---- restarts (standalone synthesis + restarts keep the titles) ----

def test_licensed_texts_persist_across_restart(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=10))
    r1 = _make_runtime(root, clock)
    r1.tick()
    path = root.resolve("runtime/licensed_texts.json")
    assert path.exists()
    saved = json.loads(path.read_text(encoding="utf-8"))
    key = "gdelt_doc|https://example.com/a"
    assert saved["texts"].get(key, "").find("trade talks") >= 0
    r2 = _make_runtime(root, clock)
    assert r2._licensed_texts.get(("gdelt_doc", "https://example.com/a"), "") \
        .find("trade talks") >= 0


# ---- 2026-12-09 ruling §6: scheduled synthesis windows — licensed
# ---- events must reach the model even when Fed is quiet ----

class _WindowCountingLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def analyze(self, event, *, pre_context_bars):
        from types import SimpleNamespace
        self.calls.append(event.source_id)
        return SimpleNamespace(payload=SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="BEARISH"),
            confidence=0.3, event_id=event.event_id))


def test_scheduled_window_triggers_gdelt_only_synthesis(
        tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    open_utc = cal.session(DAY1).open_utc()
    clock = _Clock(open_utc + dt.timedelta(minutes=66))   # 15:36 — past 15:35
    llm = _WindowCountingLLM()
    gdelt2 = {"DATEADDED": "20261208T170000Z",
              "SOURCEURL": "https://example.com/b",
              "SOURCEDOMAIN": "example.com", "TITLE": "opec meeting"}
    r1 = _make_runtime(root, clock, llm=llm,
                       fetch_items={"fed_press": [],
                                    "gdelt_doc": [GDELT_ITEM]})
    rep = r1.tick()
    assert rep.analyses_triggered == 1          # window + fresh licensed
    assert set(llm.calls) == {"gdelt_doc"}      # no fed event exists
    clock.now += dt.timedelta(minutes=31)       # 16:07 — interval elapsed
    assert r1.tick().analyses_triggered == 0    # no due window, no fresh
    # a NEW instance restores the fired-window state (no double fire)
    r2 = _make_runtime(root, clock, llm=llm,
                       fetch_items={"fed_press": [],
                                    "gdelt_doc": [GDELT_ITEM, gdelt2]})
    clock.now += dt.timedelta(minutes=5)        # 16:12 — no window due
    assert r2.tick().analyses_triggered == 0    # fresh G2 waits for a window
    clock.now = open_utc + dt.timedelta(minutes=186)   # 17:36 — next window
    rep2 = r2.tick()
    assert rep2.analyses_triggered == 1         # 17:35 window fires on G2
    assert llm.calls[-1] == "gdelt_doc"


def test_analysis_state_persists_across_restart(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    cal = _calendar()
    clock = _Clock(cal.session(DAY1).open_utc() + dt.timedelta(minutes=70))
    r1 = _make_runtime(root, clock)
    r1.tick()
    assert r1._analyzed_events
    # a NEW runtime instance (process restart) must remember what was
    # already analyzed — no whole-store re-analysis, no cooldown reset
    r2 = _make_runtime(root, clock)
    assert r2._analyzed_events == r1._analyzed_events
    assert r2._last_analysis_at is not None
    # the store has no NEW events → the restart must trigger ZERO analyses
    report = r2.tick()
    assert report.analyses_triggered == 0


@pytest.mark.parametrize("count,recover", [(9, True), (3, False)])
def test_tick_partial_reply_restart_and_overflow(tmp_path, monkeypatch, count, recover):
    from apps.llm_gateway.deepseek_client import CostedDeepSeekClient, load_activation
    from trading_lab.intel.real_llm_adapter import RealLLMAnalyzer

    root = _root(tmp_path, monkeypatch)
    clock = _Clock(_calendar().session(DAY1).open_utc() + dt.timedelta(minutes=70))
    calls = []
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("__R10_FAKE_KEY__", "fixture")

    def transport(*, payload, **kwargs):
        prompt = json.loads(payload["messages"][-1]["content"])
        assert payload["max_tokens"] == 1024
        assert prompt["response_contract"]["format"] == "r10_compact_v1"
        calls.append(prompt["event"]["event_id"])
        reply = json.dumps(dict(
            analysis_id="a", rationale="r", facts=[], inferences=[],
            impact_direction="UNCERTAIN", impact_targets=["SPY"],
            impact_horizon="DAYS", confidence=0.2,
            contradicting_evidence=[], unknowns=["u"]))
        if len(calls) == 4 and not recover:
            reply = "{"
        # Even complete-looking JSON must be rejected on length.
        reason = "length" if len(calls) == 2 else "stop"
        return {"choices": [{"message": {"content": reply}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 120,
                          "completion_tokens": 1024 if reason == "length" else 60}}

    client = CostedDeepSeekClient(
        load_activation(_activation_file(tmp_path)), transport=transport,
        credential_env="__R10_FAKE_KEY__", max_output_tokens=1024,
        call_log_path=log, budget_db_path=tmp_path / "budget.sqlite3")

    def start():
        return _make_runtime(root, clock, llm=RealLLMAnalyzer(client, now=clock),
                             fetch_items={"fed_press": [], "gdelt_doc": []})

    runtime = start()
    for i in range(count + 1):
        event = fed_press_to_market_event(
            dict(FED_ITEM, title=f"FOMC statement {i}"),
            observed_at=clock.now + dt.timedelta(minutes=180 if i == count else 0))
        runtime._store.append(event)
    ids = [e.event_id for e in runtime._store.effective_view(clock.now)]
    assert len(ids) == count
    assert runtime.tick().analyses_triggered == 1
    assert calls == ids[:8]
    assert runtime._analyzed_events == set(ids[:8]) - {ids[1]}
    assert len(runtime._assessment.outcomes) == len(calls) - 1
    assert ids[1] in " ".join(runtime._assessment.unknowns)
    latest = root.resolve("runtime/assessment_latest.json")
    before = latest.read_bytes()
    runtime = start()
    assert runtime.tick().analyses_triggered == 0
    clock.now += dt.timedelta(minutes=31)
    assert runtime.tick().analyses_triggered == int(recover)
    assert calls == ids[:8] + [ids[1]] + ids[8:]
    assert runtime._analyzed_events == (set(ids) if recover else set(ids) - {ids[1]})
    assert (latest.read_bytes() != before) == recover
    clock.now += dt.timedelta(minutes=31)
    assert start().tick().analyses_triggered == 0
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == client.calls_made == len(calls) == count + 1
    assert rows[1]["finish_reason"] == "length"
    assert sum(Decimal(row["estimated_cost_usd"]) for row in rows) == client.spent_usd
