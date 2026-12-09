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
    assert "未接入" in html                                     # macro section
    assert "OFFLINE_SIMULATION" not in html                    # real page


def test_dashboard_absent_state_is_honest(tmp_path, monkeypatch) -> None:
    root = _root(tmp_path, monkeypatch)
    data = collect_dashboard_data(root)
    html = build_dashboard(data)
    assert "MISSING" in html or "未生成" in html      # no assessment yet
    assert "NVIDIA" not in html                        # no fundamentals rows
    assert "未接入" in html
