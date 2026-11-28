"""C线 real-loop tests (REAL-OPERATION-FIRST-RUN-20261128-R1).

Pinned contracts:

- Fed fetcher: canned RSS + statement-page HTML -> deterministic
  loader-schema JSONL records (exact key set, recomputed content hash,
  PIT ordering event<=published<=available<=received, real pubDate
  evidence) + a fetch report carrying the license basis (public-domain
  disclaimer quote + URL + retrieval date), the raw-page sha256s and
  the automation-frequency note. Garbage extraction refuses instead of
  shipping a junk event.
- DeepSeek client: pre-call CostLedger authorize (hard budget gate), a
  hard call cap, per-call cost booking from the response usage block,
  a call log that NEVER contains the API key, and fail-closed refusals
  (missing credential env, cap reached, budget exhausted).
- Activation loader: refuses allow_external=false, zero budget,
  missing model/endpoint, and missing operator attestation fields;
  accepts a fully attested activation.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from apps.info_gateway.fed_releases import (  # noqa: E402
    build_info_records,
    load_feed_document,
    parse_statement_page,
)
from apps.llm_gateway.deepseek_client import (  # noqa: E402
    ActivationRefused,
    CostedDeepSeekClient,
    load_activation,
)
from trading_lab.business.information import load_info_events  # noqa: E402

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# canned fixtures (shape mirrors the live endpoints, zero network)
# ---------------------------------------------------------------------------

_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Federal Reserve Board - Monetary Policy</title>
<item><title>Federal Reserve Board and Federal Open Market Committee release statement</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261118a.htm</link>
<description>For release at 2:00 p.m. EST</description>
<pubDate>Tue, 18 Nov 2026 14:00:18 EST</pubDate></item>
<item><title>Older item</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261118z.htm</link>
<description>older</description>
<pubDate>Tue, 18 Nov 2026 09:00:00 EST</pubDate></item>
</channel></rss>
"""

_STATEMENT_HTML = """<html><head><title>Press Release</title></head><body>
<nav><p>Board menu</p></nav>
<div id="article"><p>For release at 2:00 p.m. Eastern Standard Time.</p>
<p>The Federal Reserve reaffirmed its target range. Inflation remains elevated.</p>
<p>The Committee seeks to achieve maximum employment and inflation at the rate of 2 percent over the longer run.</p>
<p>Voting for the monetary policy action were Jerome H. Powell, Chair.</p></div>
<footer><p>Last Update: November 18, 2026</p></footer>
</body></html>
"""


# ---------------------------------------------------------------------------
# Fed fetcher
# ---------------------------------------------------------------------------


class TestFedFetcher:
    def test_feed_parses_newest_item(self) -> None:
        items = load_feed_document(_RSS)
        assert len(items) == 2
        newest = items[0]   # sorted by parsed pubDate, newest first
        assert newest.pub_date == dt.datetime(
            2026, 11, 18, 19, 0, 18, tzinfo=UTC)   # EST = UTC-5
        assert newest.link.endswith("monetary20261118a.htm")

    def test_statement_extraction_is_verbatim_and_bounded(self) -> None:
        text = parse_statement_page(_STATEMENT_HTML)
        assert "Inflation remains elevated." in text
        assert "Board menu" not in text            # nav dropped
        assert "Last Update" not in text           # footer dropped

    def test_records_are_loader_schema_valid(self, tmp_path) -> None:
        received = dt.datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
        items = load_feed_document(_RSS)
        records, report = build_info_records(
            items[:1], {items[0].link: _STATEMENT_HTML},
            received_at_utc=received)
        assert len(records) == 1
        event = records[0]
        assert event["event_id"] == "fed_monetary:20261118:monetary20261118a"
        assert event["asset"] == "SPY"
        assert event["source"] == "federalreserve.gov"
        for key in ("event_at_utc", "published_at_utc", "available_at_utc",
                    "received_at_utc"):
            dt.datetime.fromisoformat(event[key])   # all parseable
        # PIT ordering: published <= available <= received
        assert (event["published_at_utc"] <= event["available_at_utc"]
                <= event["received_at_utc"])
        # content hash recomputes per the documented recipe
        from trading_lab.business.information import content_hash_of
        assert event["content_hash"] == content_hash_of(event["content"])
        # the whole file loads through the strict offline loader
        out = tmp_path / "events.jsonl"
        out.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in records),
            encoding="utf-8")
        bundle = load_info_events([out])
        assert len(bundle.events) == 1
        assert bundle.rejected == ()
        assert "Inflation remains elevated." in bundle.events[0].content
        # report carries the license basis + provenance
        assert "public domain" in report["license_basis"]["quote"]
        assert report["license_basis"]["source_url"] == (
            "https://www.federalreserve.gov/disclaimer.htm")
        assert report["pages"][items[0].link]["sha256"]
        assert report["automation_note"]

    def test_garbage_extraction_refuses(self) -> None:
        items = load_feed_document(_RSS)
        with pytest.raises(ValueError, match="EXTRACTION_INSUFFICIENT"):
            build_info_records(
                items[:1],
                {items[0].link: "<html><body><p>hi</p></body></html>"},
                received_at_utc=dt.datetime(2026, 11, 28, tzinfo=UTC))


# ---------------------------------------------------------------------------
# DeepSeek activation + client
# ---------------------------------------------------------------------------


def _activation_doc(**overrides: object) -> dict:
    doc = {
        "llm": {
            "kind": "LLM",
            "provider_id": "deepseek-real",
            "endpoint": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "cost_budget_usd": "0.20",
            "allow_external": True,
            "schema_version": "v1",
            "max_calls": 5,
        },
        "authorization": {
            "authorization_ref": "REAL-OPERATION-FIRST-RUN-20261128-R1-C-LLM",
            "attested_by": "operator",
            "attested_at": "2026-11-28T10:00:00Z",
            "scope": "public-domain Fed press-release text only; no "
                     "credentials, balances, or non-licensed data",
        },
    }
    for key, value in overrides.items():
        if key == "llm_fields":
            doc["llm"].update(value)
        elif key == "authorization_fields":
            doc["authorization"].update(value)
        else:
            doc[key] = value
    return doc


def _write_activation(tmp_path: Path, doc: dict) -> Path:
    path = tmp_path / "provider_activation.yaml"
    lines: list[str] = []
    for section in ("llm", "authorization"):
        lines.append(f"{section}:")
        for key, value in doc[section].items():
            lines.append(f"  {key}: {json.dumps(value, ensure_ascii=False)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class TestActivationLoader:
    def test_valid_activation_loads(self, tmp_path) -> None:
        activation = load_activation(_write_activation(tmp_path,
                                                       _activation_doc()))
        assert activation.model == "deepseek-chat"
        assert activation.budget_usd == Decimal("0.20")
        assert activation.max_calls == 5
        assert activation.authorization_ref.startswith(
            "REAL-OPERATION-FIRST-RUN")

    @pytest.mark.parametrize("overrides, reason", [
        ({"llm_fields": {"allow_external": False}}, "EXTERNAL_NOT_ENABLED"),
        ({"llm_fields": {"cost_budget_usd": "0"}}, "BUDGET_ZERO"),
        ({"llm_fields": {"model": ""}}, "MODEL_MISSING"),
        ({"llm_fields": {"endpoint": "http://api.deepseek.com/v1"}},
         "ENDPOINT_NOT_TLS"),
        ({"authorization_fields": {"attested_by": ""}}, "ATTESTATION_MISSING"),
        ({"authorization_fields": {"authorization_ref": ""}},
         "ATTESTATION_MISSING"),
    ])
    def test_refusals(self, tmp_path, overrides, reason) -> None:
        with pytest.raises(ActivationRefused) as exc:
            load_activation(_write_activation(
                tmp_path, _activation_doc(**overrides)))
        assert reason in str(exc.value)


class _FakeTransport:
    """Records requests, returns a canned completion with a usage block."""

    def __init__(self, usage: dict | None = None) -> None:
        self.requests: list[dict] = []
        self._usage = usage or {
            "prompt_tokens": 500, "completion_tokens": 100}

    def __call__(self, *, url: str, payload: dict, headers: dict) -> dict:
        self.requests.append({"url": url, "payload": payload,
                              "headers": dict(headers)})
        return {
            "choices": [{"message": {"content":
                '{"direction": "NEUTRAL", "uncertainty": "LOW", '
                '"horizon": "SHORT", "category": "MACRO", '
                '"confidence": 0.5, "evidence_quote": '
                '"Inflation remains elevated."}'}}],
            "usage": self._usage,
        }


class TestCostedDeepSeekClient:
    def _client(self, tmp_path, transport, *, budget="0.20", max_calls=5):
        activation = load_activation(_write_activation(
            tmp_path, _activation_doc(
                **{"llm_fields": {"cost_budget_usd": budget,
                                  "max_calls": max_calls}})))
        return CostedDeepSeekClient(
            activation, transport=transport,
            credential_env="SHUTU_TEST_FAKE_KEY",
            call_log_path=tmp_path / "calls.jsonl")

    def test_complete_books_cost_and_logs(self, tmp_path,
                                          monkeypatch) -> None:
        monkeypatch.setenv("SHUTU_TEST_FAKE_KEY", "sk-fake-value")
        transport = _FakeTransport()
        client = self._client(tmp_path, transport)
        reply = client.complete({"task": "classify", "event": {"a": 1}})
        assert "NEUTRAL" in reply
        assert len(transport.requests) == 1
        req = transport.requests[0]
        assert req["url"].endswith("/chat/completions")
        assert req["headers"]["Authorization"] == "Bearer sk-fake-value"
        entry = client.ledger.entries[-1]
        # 500 in @ 0.27/1M + 100 out @ 1.10/1M = 0.000245
        assert entry.estimated_cost_usd == Decimal("0.000245")
        assert client.calls_made == 1
        log_lines = (tmp_path / "calls.jsonl").read_text(
            encoding="utf-8").splitlines()
        logged = json.loads(log_lines[0])
        assert "sk-fake-value" not in (tmp_path / "calls.jsonl").read_text(
            encoding="utf-8")
        assert logged["model"] == "deepseek-chat"
        assert logged["input_tokens"] == 500
        assert logged["estimated_cost_usd"] == "0.000245"
        assert "prompt_sha256" in logged

    def test_missing_credential_refuses(self, tmp_path, monkeypatch) -> None:
        monkeypatch.delenv("SHUTU_TEST_FAKE_KEY", raising=False)
        client = self._client(tmp_path, _FakeTransport())
        with pytest.raises(RuntimeError, match="CREDENTIAL_MISSING"):
            client.complete({"task": "x"})

    def test_call_cap_is_hard(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("SHUTU_TEST_FAKE_KEY", "sk-fake-value")
        transport = _FakeTransport()
        client = self._client(tmp_path, transport, max_calls=2)
        client.complete({"task": "x"})
        client.complete({"task": "x"})
        with pytest.raises(RuntimeError, match="CALL_CAP_REACHED"):
            client.complete({"task": "x"})
        assert len(transport.requests) == 2   # the third call never went out

    def test_budget_gate_refuses_before_sending(self, tmp_path,
                                                monkeypatch) -> None:
        monkeypatch.setenv("SHUTU_TEST_FAKE_KEY", "sk-fake-value")
        transport = _FakeTransport()
        client = self._client(tmp_path, transport, budget="0.05")
        # a prompt whose pre-call estimate (~250k input tokens) exceeds
        # the budget: the gate refuses BEFORE any request is sent
        huge_prompt = {"task": "classify", "event": {"content": "x" * 1_000_000}}
        with pytest.raises(RuntimeError, match="BUDGET_EXCEEDED"):
            client.complete(huge_prompt)
        assert transport.requests == []       # nothing was sent

    # -- R2 B3: cross-process budget + event cache --------------------------

    def test_existing_call_log_replays_across_processes(
            self, tmp_path, monkeypatch) -> None:
        """A fresh process must inherit spend + call count from the log —
        restarting can never reset the authorized budget."""
        monkeypatch.setenv("SHUTU_TEST_FAKE_KEY", "sk-fake-value")
        log = tmp_path / "calls.jsonl"
        log.write_text(
            json.dumps({"input_tokens": 491, "output_tokens": 76,
                        "estimated_cost_usd": "0.000217",
                        "model": "deepseek-chat"}) + "\n"
            + json.dumps({"input_tokens": 100, "output_tokens": 10,
                          "estimated_cost_usd": "0.000038",
                          "model": "deepseek-chat"}) + "\n",
            encoding="utf-8")
        transport = _FakeTransport()
        activation = load_activation(_write_activation(
            tmp_path, _activation_doc(**{"llm_fields": {"max_calls": 3}})))
        client = CostedDeepSeekClient(
            activation, transport=transport,
            credential_env="SHUTU_TEST_FAKE_KEY", call_log_path=log)
        assert client.calls_made == 2                    # replayed
        assert client.ledger.spent_usd == Decimal("0.000255")
        client.complete({"task": "x"})                   # 3rd call allowed
        with pytest.raises(RuntimeError, match="CALL_CAP_REACHED"):
            client.complete({"task": "x"})               # cap counts replays
        assert len(transport.requests) == 1

    def test_cache_hit_never_resends_analyzed_event(
            self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("SHUTU_TEST_FAKE_KEY", "sk-fake-value")
        transport = _FakeTransport()
        activation = load_activation(_write_activation(
            tmp_path, _activation_doc(**{"llm_fields": {"max_calls": 5}})))
        cache = tmp_path / "cache.jsonl"
        client = CostedDeepSeekClient(
            activation, transport=transport,
            credential_env="SHUTU_TEST_FAKE_KEY",
            call_log_path=tmp_path / "calls.jsonl", cache_path=cache)
        event = {"event_id": "e1", "content_hash": "a" * 64,
                 "content": "Fed statement text"}
        first = client.complete({"task": "classify", "event": event})
        again = client.complete({"task": "classify", "event": event})
        assert first == again
        assert len(transport.requests) == 1              # second was a hit
        assert client.calls_made == 1                    # hit is not a call
        assert client.ledger.spent_usd == Decimal("0.000245")  # no double book
