"""Real DeepSeek synthesis path (directive §5): Fed-only scope gate runs
BEFORE the client's licensed-event cache (an unlicensed event never
reaches the model OR the cache), the reply parses strictly into a REAL
record (run_mode=REAL_LLM_API — never the SIM record layer), spend is
booked by the client's shared global ledger, and the R10 activation
document pins the directive's §5 values exactly ($20 / 1000 calls /
monthly cap UNSET).

All client transports are injected — no network in tests.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from apps.info_gateway.adapters_r10 import fed_press_to_market_event
from apps.llm_gateway.deepseek_client import (
    CostedDeepSeekClient,
    DeepSeekActivation,
    load_activation,
)
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.intel.real_llm_adapter import (
    GLOBAL_LLM_STATE_DIR,
    REPO_ACTIVATION_PATH,
    RealLLMAnalyzer,
    RealLLMRefused,
)

BASE = dt.datetime(2026, 12, 8, 15, 0, tzinfo=dt.timezone.utc)

FED_ITEM = {
    "title": "Federal Reserve issues FOMC statement",
    "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261208a.htm",
    "pubDate": "Mon, 08 Dec 2026 14:30:00 -0500",
    "description": "The Federal Reserve keeps the target range unchanged.",
}


def _activation(tmp_path: Path, **overrides) -> DeepSeekActivation:
    doc = {
        "llm": {
            "kind": "LLM", "provider_id": "deepseek-real",
            "endpoint": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "cost_budget_usd": "20", "allow_external": True,
            "schema_version": "v1", "max_calls": 1000,
        },
        "authorization": {
            "authorization_ref": "R10-directive-2026-12-08 §5",
            "attested_by": "operator", "attested_at": "2026-12-08",
            "scope": "Fed-only licensed public information text",
        },
    }
    for key, value in overrides.items():
        doc["llm"][key] = value
    path = tmp_path / "activation.yaml"
    path.write_text(yaml.safe_dump(doc, allow_unicode=True),
                    encoding="utf-8")
    return load_activation(path)


def _client(tmp_path: Path, reply: str, transport_log: list | None = None,
            monkeypatch: pytest.MonkeyPatch | None = None):
    if monkeypatch is not None:
        monkeypatch.setenv("__TEST_DEEPSEEK_KEY__", "test-key-value")
    calls: list[dict] = []

    def transport(*, url, payload, headers):
        if transport_log is not None:
            transport_log.append({"url": url, "payload": payload})
        calls.append(payload)
        if reply == "__FAIL__":
            raise RuntimeError("transport down")
        # the real API response shape: content carries the model reply text
        return {"choices": [{"message": {"content": reply},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 60}}

    client = CostedDeepSeekClient(
        _activation(tmp_path), transport=transport,
        credential_env="__TEST_DEEPSEEK_KEY__",
        call_log_path=tmp_path / "calls.jsonl",
        budget_db_path=tmp_path / "budget.sqlite3")
    return client, calls


OBSERVED = dt.datetime(2026, 12, 8, 19, 35, tzinfo=dt.timezone.utc)


def _licensed_event():
    return fed_press_to_market_event(FED_ITEM, observed_at=OBSERVED)


def _unlicensed_event():
    return _licensed_event().model_copy(
        update={"llm_transmission_allowed": False})


def _bar(symbol: str, minute: int, close: str) -> MarketBar:
    ts = BASE.replace(minute=minute)
    return MarketBar(
        asset_id=symbol, ts_event_utc=ts, ts_available_utc=ts,
        interval="1Min", open=Decimal("600.00"), high=Decimal("600.50"),
        low=Decimal("599.70"), close=Decimal(close), volume=Decimal("12500"),
        source="alpaca_iex", adjustment=AdjustmentKind.RAW, quality="GOOD")


# ---- Review Focus 5: scope gate BEFORE cache/client ----

def test_scope_check_precedes_cache(tmp_path) -> None:
    reply = json.dumps({
        "analysis_id": "an-1", "event_id": "x", "rationale": "r",
        "facts": [], "inferences": [], "impact_direction": "UNCERTAIN",
        "impact_targets": ["SPY"], "impact_horizon": "INTRADAY",
        "confidence": 0.3, "contradicting_evidence": [], "unknowns": ["u"],
    })
    client, calls = _client(tmp_path, reply)
    analyzer = RealLLMAnalyzer(client)
    with pytest.raises(RealLLMRefused, match="LLM_SCOPE_REFUSED"):
        analyzer.analyze(_unlicensed_event(), pre_context_bars=())
    assert calls == []   # zero transport calls — nothing sent
    assert client.spent_usd == Decimal("0")   # nothing booked


# ---- 2026-12-09 ruling §6: the FIELD-LEVEL scope manifest can license a
# ---- source whose round-2 per-event flag is stale-False (GDELT metadata)

def _gdelt_item() -> dict:
    return {"DATEADDED": "20261208T193000Z",
            "SOURCEURL": "https://example.com/trade-talks",
            "SOURCEDOMAIN": "example.com", "TITLE": "trade talks widen"}


def _reply() -> str:
    return json.dumps({
        "analysis_id": "an-g1", "event_id": "x", "rationale": "r",
        "facts": [], "inferences": [], "impact_direction": "UNCERTAIN",
        "impact_targets": ["SPY"], "impact_horizon": "INTRADAY",
        "confidence": 0.3, "contradicting_evidence": [], "unknowns": ["u"],
    })


def test_licensed_sources_override_admits_gdelt_metadata(
        tmp_path, monkeypatch) -> None:
    from apps.info_gateway.adapters_r10 import gdelt_doc_to_market_event
    from apps.info_gateway.transmission_scope import transmittable_text

    client, calls = _client(tmp_path, _reply(), monkeypatch=monkeypatch)
    analyzer = RealLLMAnalyzer(
        client, licensed_sources=frozenset({"gdelt_doc"}))
    event = gdelt_doc_to_market_event(_gdelt_item(), observed_at=OBSERVED,
                                      source_id="gdelt_doc")
    assert event.llm_transmission_allowed is False   # the stale flag
    response = analyzer.analyze(
        event, pre_context_bars=(),
        licensed_text=transmittable_text("gdelt_doc", _gdelt_item()))
    assert len(calls) == 1                      # exactly one model call
    assert response.payload.event_id == event.event_id
    # the metadata text (title etc.) rode the prompt — bodies never exist
    assert "trade talks widen" in json.dumps(calls[0])


def test_default_gate_still_requires_per_event_flag(tmp_path) -> None:
    from apps.info_gateway.adapters_r10 import gdelt_doc_to_market_event

    client, calls = _client(tmp_path, _reply())
    analyzer = RealLLMAnalyzer(client)   # no licensed_sources override
    with pytest.raises(RealLLMRefused, match="LLM_SCOPE_REFUSED"):
        analyzer.analyze(
            gdelt_doc_to_market_event(_gdelt_item(), observed_at=OBSERVED,
                                      source_id="gdelt_doc"),
            pre_context_bars=())
    assert calls == []


# ---- prompt content: licensed Fed fields + numeric bar summary ----

def test_fed_only_prompt_content(tmp_path, monkeypatch) -> None:
    log: list[dict] = []
    reply = json.dumps({
        "analysis_id": "an-1", "rationale": "r",
        "facts": [{"statement": "s", "kind": "OBSERVED_EVENT",
                   "evidence_ref": "e"}],
        "inferences": ["i"], "impact_direction": "BEARISH",
        "impact_targets": ["SPY"], "impact_horizon": "INTRADAY",
        "confidence": 0.4, "contradicting_evidence": [], "unknowns": ["u"],
    })
    client, _ = _client(tmp_path, reply, transport_log=log,
                        monkeypatch=monkeypatch)
    analyzer = RealLLMAnalyzer(client)
    response = analyzer.analyze(
        _licensed_event(), pre_context_bars=(_bar("SPY", 30, "600.20"),),
        licensed_text="Federal Reserve issues FOMC statement — rate unchanged")
    assert len(log) == 1
    prompt_text = json.dumps(log[0]["payload"], ensure_ascii=False)
    # licensed Fed content IS present
    assert "federalreserve.gov" in prompt_text
    assert "rate unchanged" in prompt_text
    assert "PUBLIC_DOMAIN" in prompt_text
    # numeric bar summary present (never raw unlicensed text)
    assert "600.2" in prompt_text
    assert "MONETARY" in prompt_text
    # the reply parses into a REAL record — never the SIM record layer
    outcome = response.payload
    assert outcome.run_mode == "REAL_LLM_API"
    assert outcome.evidence_grade == "REAL_API_DOCUMENTED"
    assert outcome.model == "deepseek-chat"
    assert outcome.event_id == _licensed_event().event_id
    assert outcome.category == "MONETARY"
    assert not hasattr(outcome, "simulation_label")
    # real spend booked by the client's ledger
    assert client.spent_usd > Decimal("0")
    assert client.calls_made >= 1


# ---- reply contract failures are honest ----

def test_unparsable_reply_refused_but_spend_booked(tmp_path, monkeypatch) -> None:
    client, calls = _client(tmp_path, "this is not json", monkeypatch=monkeypatch)
    analyzer = RealLLMAnalyzer(client)
    with pytest.raises(RealLLMRefused, match="REPLY_UNPARSABLE"):
        analyzer.analyze(_licensed_event(), pre_context_bars=())
    # the call still went out — the conservative estimate stays booked
    assert len(calls) == 1
    assert client.spent_usd > Decimal("0")


def test_transport_failure_surfaces_and_books_estimate(tmp_path, monkeypatch) -> None:
    client, _ = _client(tmp_path, "__FAIL__", monkeypatch=monkeypatch)
    analyzer = RealLLMAnalyzer(client)
    with pytest.raises(RuntimeError):
        analyzer.analyze(_licensed_event(), pre_context_bars=())
    assert client.spent_usd > Decimal("0")   # FAILED_ESTIMATED bookkeeping


def test_reply_with_bad_direction_refused(tmp_path, monkeypatch) -> None:
    reply = json.dumps({
        "analysis_id": "an-1", "rationale": "r", "facts": [],
        "inferences": [], "impact_direction": "VERY_BULLISH",
        "impact_targets": ["SPY"], "impact_horizon": "INTRADAY",
        "confidence": 0.4, "contradicting_evidence": [], "unknowns": [],
    })
    client, calls = _client(tmp_path, reply, monkeypatch=monkeypatch)
    analyzer = RealLLMAnalyzer(client)
    with pytest.raises(RealLLMRefused, match="REPLY_UNPARSABLE"):
        analyzer.analyze(_licensed_event(), pre_context_bars=())
    assert len(calls) == 1


# ---- directive §5 pinning ----

def test_activation_doc_matches_directive() -> None:
    activation = load_activation(REPO_ACTIVATION_PATH)
    assert activation.endpoint == "https://api.deepseek.com/v1"
    assert activation.model == "deepseek-chat"
    assert activation.budget_usd == Decimal("20")   # 总预算 $20
    assert activation.max_calls == 1000             # 总调用次数 1000
    assert activation.monthly_cap_usd is None       # monthly_cap_usd=UNSET
    assert "R10-directive-2026-12-08" in activation.authorization_ref
    # DeepSeek=ENABLED — load_activation refuses unless allow_external is
    # literally true, so pin the flag in the committed document too
    import yaml as _yaml
    doc = _yaml.safe_load(REPO_ACTIVATION_PATH.read_text(encoding="utf-8"))
    assert doc["llm"]["allow_external"] is True


def test_shared_global_ledger_default() -> None:
    """One shared ledger (directive §5): the R10 real client books into
    the SAME global state dir as the R5-R7 cycles — never a second
    ledger. String assertion only; tests never write the global path."""
    assert GLOBAL_LLM_STATE_DIR == Path(r"C:\shutu\state\llm")


@pytest.mark.parametrize("invalid", [
    {"facts": None}, {"facts": [{"kind": "DERIVED", "statement": 1, "evidence_ref": "x"}]},
    {"inferences": "text"}, {"unknowns": [None]}, {"impact_targets": [1]},
    {"confidence": True}, {"confidence": "0.5"}, {"rationale": " "},
])
def test_bad_field_refused_once(tmp_path, monkeypatch, invalid):
    reply = json.dumps({**json.loads(_reply()), **invalid})
    client, calls = _client(tmp_path, reply, monkeypatch=monkeypatch)
    with pytest.raises(RealLLMRefused, match="REPLY_UNPARSABLE"):
        RealLLMAnalyzer(client).analyze(_licensed_event(), pre_context_bars=())
    assert len(calls) == client.calls_made == 1
