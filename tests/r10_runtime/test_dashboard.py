"""The §8 real-state dashboard (2026-12-09 ruling): business content
first — quotes, the fused AI assessment, ten-company fundamentals,
international events — with honest absence labels (never fabricated
rows) and a small runtime-status strip."""

from __future__ import annotations

import json
from pathlib import Path

from apps.r10_runtime.dashboard import build_dashboard, collect_dashboard_data
from trading_lab.data.dev_root import DevStateRoot


def _root(tmp_path, monkeypatch) -> DevStateRoot:
    monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
    dev_tree = tmp_path / "devtree"
    (dev_tree / "artifacts").mkdir(parents=True)
    (dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)


def _write(root: DevStateRoot, rel: str, payload) -> None:
    path = root.resolve(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


ASSESSMENT = {
    "assessment_id": "a1", "locked_at": "2026-12-09T13:41:41+00:00",
    "sources_cited": ["fed_press", "gdelt_doc"],
    "market_read": "Synthesis over 8 licensed outcome(s).",
    "asset_impacts": [
        {"asset": "SPY", "direction": "UNCERTAIN", "confidence": 0.16,
         "rationale": "mixed metadata-only votes",
         "source_ids": ["fed_press"]}],
    "conflicts": [],
    "facts": ["f1"], "inferences": ["i1"],
    "contradictions": [], "unknowns": ["u1"],
    "llm_transmission_evidence": {"fed_press": "PROMPTED"},
    "outcomes": [],
}

FUNDAMENTALS = {
    "entity": "NVIDIA CORP", "ticker": "NVDA", "cik": 1045810,
    "history": {"metrics": {
        "revenue": [{"value": 130497.0, "end": "2026-01-26", "fy": 2026},
                    {"value": 60922.0, "end": "2025-01-26", "fy": 2025}],
        "net_margin": [{"value": 0.558, "end": "2026-01-26"}]}},
    "yoy": {"revenue": {"change": 1.1423, "cur_end": "2026-01-26",
                        "prev_end": "2025-01-26"}},
    "fetched_utc": "2026-12-09T13:26:04+00:00",
    "source_id": "edgar_xbrl",
}


def test_dashboard_renders_business_content(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    _write(root, "runtime/assessment_latest.json", ASSESSMENT)
    _write(root, "runtime/heartbeat.json", {
        "pid": 1, "tick_index": 29, "phase": "PRE_OPEN",
        "last_tick_utc": "2026-12-09T12:50:38+00:00", "last_error": None,
        "stops": [], "modules": {"stream": "SUBSCRIBED",
                                 "sources": {"fed_press": "OK"}}})
    fund_dir = root.resolve("fundamentals")
    fund_dir.mkdir(parents=True)
    (fund_dir / "NVDA.json").write_text(json.dumps(FUNDAMENTALS),
                                        encoding="utf-8")
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    # §8: business content carries the page
    assert "NVIDIA CORP" in html and "+114.23%" in html       # real YoY
    assert "2026-01-26" in html                                # fiscal end
    assert "Synthesis over 8 licensed outcome(s)." in html     # AI read
    assert "SPY" in html and "UNCERTAIN" in html               # per-asset
    # §8 honesty: absent dimensions are LABELED absent, never fabricated
    assert "尚无已持久化的宏观数据" in html        # macro wired, no data yet
    assert "OFFLINE_SIMULATION" not in html                    # real page


def test_dashboard_absent_state_is_honest(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    assert "MISSING" in html or "未生成" in html      # no assessment yet
    assert "NVIDIA" not in html                        # no fundamentals rows
    assert "尚无已持久化的宏观数据" in html   # wired macro, honest absence
    assert "尚无来源轮询记录" in html                   # no poll_state yet


HEARTBEAT_LIVE = {
    "pid": 15300, "tick_index": 12, "phase": "IN_SESSION",
    "last_tick_utc": "2026-12-09T16:20:00+00:00", "last_error": None,
    "stops": [],
    "modules": {"stream": "SUBSCRIBED",
                "sources": {"fed_press": "OK", "bea_api": "CADENCE_WAIT"},
                "stream_diagnostics": {
                    "transport_state": "SUBSCRIBED",
                    "health": {"label": "HEALTHY", "detail": ""},
                    "frames_received": 40, "control_messages": 6,
                    "bars_ingested": 20, "bars_persisted_cumulative": 22,
                    "freshness_s": 12.5, "reconnects": 0,
                    "transport_errors": 0,
                    "last_frame_at": "2026-12-09T16:19:50+00:00",
                    "last_bar_persist_at": "2026-12-09T16:20:00+00:00",
                    "parse": {"malformed_refused": 0},
                    "queues": {"sdk_queue_depth": 0},
                    "last_bar_close_by_symbol": {
                        "SPY": "2026-12-09T16:19:00+00:00",
                        "QQQ": "2026-12-09T16:19:00+00:00"}}}}

MACRO = {
    "bls_bd": {"CUUR0000SA0": {"series_id": "CUUR0000SA0",
                               "rows": [{"year": "2026", "period": "M10",
                                         "value": "322.031"}],
                               "fetched_at_utc": "2026-12-09T16:07:30+00:00"}},
    "bea_api": {"nominal_gdp": {
        "table_name": "T10105", "series_label": "nominal_gdp",
        "vintage": "CURRENT_VINTAGE",
        "pit_restriction": "CURRENT_VINTAGE_ONLY: ...",
        "fetched_at_utc": "2026-12-09T16:07:31+00:00",
        "rows": [{"LineNumber": "1",
                  "LineDescription": "Gross domestic product",
                  "TimePeriod": "2026Q3", "DataValue": "30106.506",
                  "CL_UNIT": "Level"}]}},
}

POLL_STATE = {
    "last_poll": {"bea_api": "2026-12-09T16:07:31+00:00",
                  "bls_bd": "2026-12-09T16:07:30+00:00",
                  "fed_press": "2026-12-09T16:05:26+00:00"},
    "last_results": {"bea_api": "OK", "bls_bd": "HTTPError",
                     "fed_press": "OK"},
}


def test_dashboard_renders_stream_health_and_macro(tmp_path,
                                                   monkeypatch) -> None:
    """§7 (2026-12-09 batch): the page shows the REAL stream health
    (never a bare SUBSCRIBED), the realtime-vs-backfill split, the BLS/
    BEA latest values with vintage honesty, per-source last results and
    the DeepSeek spend strip."""
    root = _root(tmp_path, monkeypatch)
    _write(root, "runtime/assessment_latest.json", ASSESSMENT)
    _write(root, "runtime/heartbeat.json", HEARTBEAT_LIVE)
    _write(root, "runtime/macro_latest.json", MACRO)
    _write(root, "runtime/poll_state.json", POLL_STATE)
    bars = root.resolve("stream/bars/2026-12-09.jsonl")
    bars.parent.mkdir(parents=True)
    rows = [{"asset_id": "SPY", "source": "alpaca_iex"},
            {"asset_id": "SPY", "source": "alpaca_iex_rest_backfill"},
            {"asset_id": "QQQ", "source": "alpaca_iex"}]
    bars.write_text("".join(json.dumps(r) + "\n" for r in rows),
                    encoding="utf-8")
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    # stream health is FIRST-CLASS
    assert "HEALTHY" in html and "实时健康" in html
    assert "40" in html and "20" in html                # frames / bars
    # realtime vs backfill are visibly distinct
    assert "实时" in html and "补采" in html
    assert "2" in html and "1" in html
    # BEA latest value with the official line description
    assert "30106.506" in html and "Gross domestic product" in html
    assert "2026Q3" in html
    assert "CURRENT_VINTAGE" in html                    # vintage honesty
    # BLS latest CPI row
    assert "322.031" in html
    # per-source last results (the BLS 403 stays visible)
    assert "HTTPError" in html
    assert "16:07:31" in html                           # BEA last poll


def test_dashboard_macro_wired_but_empty_is_labeled(tmp_path,
                                                    monkeypatch) -> None:
    """Wired-but-no-persisted-data must say so precisely (neither the
    stale 未接入 nor any fabricated number)."""
    root = _root(tmp_path, monkeypatch)
    _write(root, "runtime/heartbeat.json", HEARTBEAT_LIVE)
    _write(root, "runtime/macro_latest.json", {"bls_bd": {}, "bea_api": {}})
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    assert "已接线" in html
    assert "322.031" not in html


def test_dashboard_unhealthy_stream_warns(tmp_path, monkeypatch) -> None:
    """A degraded/blocked stream state must WARN on the page, never pass
    as healthy (§7: 降级、阻塞、恢复及运行异常状态)."""
    root = _root(tmp_path, monkeypatch)
    beat = json.loads(json.dumps(HEARTBEAT_LIVE))
    beat["modules"]["stream_diagnostics"]["health"] = {
        "label": "NO_BARS_SINCE_OPEN",
        "detail": "NO_FRAMES: subscribed in-session but the vendor has "
                  "delivered no market frame"}
    _write(root, "runtime/heartbeat.json", beat)
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    assert "NO_BARS_SINCE_OPEN" in html
    assert "降级" in html or "异常" in html
