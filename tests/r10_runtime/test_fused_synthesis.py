"""One-shot fused synthesis (2026-12-09 ruling §6/§8): replays the
persisted bar jsonl into a real MinuteBarStore, batches the latest
licensed events, runs the unified synthesis, and lands the assessment
payload on disk in the SAME shape the runtime writes."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from apps.info_gateway.adapters_r10 import fed_press_to_market_event
from apps.r10_runtime.assessment_io import assessment_payload
from apps.r10_runtime.fused_synthesis import load_bar_store, run_fused_synthesis
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore

UTC = dt.timezone.utc
DAY1 = dt.date(2026, 12, 8)


def _root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _bar_row(symbol: str, minute: str, close: str,
             *, legacy: bool = False) -> str:
    # availability AFTER the minute closes (live-bar semantics) — a
    # premature row never enters a history view by contract
    avail = (dt.datetime.fromisoformat(minute.replace("Z", "+00:00"))
             + dt.timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    row = {
        "asset_id": symbol, "ts_event_utc": minute,
        "ts_available_utc": avail, "interval": "1Min",
        "open": "600.00", "high": "600.50", "low": "599.70",
        "close": close, "volume": "12500", "source": "alpaca_iex",
    }
    if not legacy:
        row["adjustment"] = "RAW"
        row["quality"] = "GOOD"
    return json.dumps(row, sort_keys=True)


class _StubLLM:
    def __init__(self) -> None:
        self.events: list[str] = []

    def analyze(self, event, *, pre_context_bars):
        self.events.append(event.event_id)
        return SimpleNamespace(payload=SimpleNamespace(
            facts=(), inferences=(), contradicting_evidence=(),
            unknowns=(), impact_targets=("SPY",),
            impact_direction=SimpleNamespace(value="BEARISH"),
            confidence=0.3, event_id=event.event_id))


def _seed_events(root: DevStateRoot) -> None:
    import datetime as _dt
    from apps.info_gateway.source_authorization import SourceAuthorization
    from apps.r10_runtime.runtime import _derive_store_activations
    auth = SourceAuthorization(
        source_id="fed_press", interface_host="www.federalreserve.gov",
        interface_path_prefix="/feeds/", category="public_release",
        purpose="personal local read-only research",
        valid_from=_dt.datetime(2026, 12, 1, tzinfo=UTC),
        valid_until=_dt.datetime(2027, 3, 7, tzinfo=UTC), daily_cap=400)
    store = EventStore(root.resolve("sources/events.json"),
                       activations=_derive_store_activations(
                           {"fed_press": auth}))
    observed = dt.datetime(2026, 12, 8, 15, 30, 30, tzinfo=UTC)
    store.append(fed_press_to_market_event({
        "title": "Federal Reserve issues FOMC statement",
        "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261208a.htm",
        "pubDate": "Mon, 08 Dec 2026 10:30:00 -0500",
        "description": "The Federal Reserve keeps the target range unchanged.",
    }, observed_at=observed))


def test_load_bar_store_replays_persisted_jsonl(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    bars_dir = root.resolve("stream/bars")
    bars_dir.mkdir(parents=True)
    (bars_dir / "2026-12-08.jsonl").write_text(
        _bar_row("SPY", "2026-12-08T15:00:00Z", "600.20") + "\n" +
        _bar_row("QQQ", "2026-12-08T15:01:00Z", "649.90") + "\n" +
        # a legacy 10-field row (pre-adjustment writer): audit-only,
        # counted — never silently dropped
        _bar_row("SPY", "2026-12-08T15:02:00Z", "600.30", legacy=True) + "\n",
        encoding="utf-8")
    store, skipped = load_bar_store(root)
    assert skipped == 1
    view = store.history_view(dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC))
    assert len(view) == 2
    assert {b.asset_id for b in view} == {"SPY", "QQQ"}
    assert view[0].close == Decimal("600.20")   # strict Decimal, not str


def test_run_fused_synthesis_writes_assessment_payload(
        tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    bars_dir = root.resolve("stream/bars")
    bars_dir.mkdir(parents=True)
    (bars_dir / "2026-12-08.jsonl").write_text(
        _bar_row("SPY", "2026-12-08T15:00:00Z", "600.20") + "\n",
        encoding="utf-8")
    _seed_events(root)
    llm = _StubLLM()
    now = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
    assessment = run_fused_synthesis(
        state_root=root, now=now, llm=llm)
    assert assessment is not None
    assert llm.events   # the licensed fed event reached the analyzer
    path = root.resolve("runtime/assessment_latest.json")
    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["market_read"]
    assert payload["assessment_id"] == assessment_payload(assessment)[
        "assessment_id"]
