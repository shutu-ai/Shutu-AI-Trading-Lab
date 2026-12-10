"""Tests for the 统一投资者总览 block (cockpit/blocks_business_overview.py,
R11 F2/F3) — the seven investor questions at the top of the existing
cockpit page.

Pinned contracts:
- All seven question sections always render (hermetic fixtures and the
  all-None source map alike); a missing source renders an honest
  数据缺失 marker WITH its reason — never a crash, never a placeholder.
- Per-book money numbers are the SAME declared derivations the accounts
  block uses (equity series over initial cash), recomputed independently
  here.
- No fabricated values: the shared no-fabrication checker runs over the
  full page with the R10 runtime fixtures present.
- The detail-links section links the R10 intel page RELATIVE to the
  output directory and anchors the existing same-page blocks.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT / "cockpit",
           REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from realops import test_cockpit as tc  # noqa: E402

mod = tc.mod  # cockpit/generate.py loaded the same way the main suite does


# ---------------------------------------------------------------------------
# Fixtures: R10 runtime state (real schema shapes, small values)
# ---------------------------------------------------------------------------


def make_r10_runtime(root: Path, *, heartbeat: bool = True,
                     view: bool = True, assessment: bool = True,
                     intel: bool = True) -> Path:
    rt = root / "artifacts" / "r10_state" / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    if heartbeat:
        (rt / "heartbeat.json").write_text(json.dumps({
            "phase": "MARKET_OPEN", "pid": 4242, "tick_index": 3,
            "last_tick_utc": "2026-12-02T15:05:00+00:00",
            "stops": [], "last_error": None,
            "modules": {
                "stream": "CONNECTED",
                "analysis": {"last_analysis_at": "2026-12-02T15:04:00+00:00",
                             "provenance": "REAL"},
                "stream_diagnostics": {
                    "health": {"label": "HEALTHY", "detail": "nominal"}},
            },
        }, indent=1), encoding="utf-8")
    if view:
        (rt / "view_latest.json").write_text(json.dumps({
            "market_read": "Synthesis over 2 licensed outcome(s) from "
                           "fed_press: majority read SPY=UNCERTAIN, "
                           "QQQ=UNCERTAIN, rest NEUTRAL.",
            "assessment_status": "PRESENT",
            "connection": "CONNECTED",
            "generated_at": "2026-12-02T15:06:00+00:00",
            "coverage_days": ["2026-12-02"],
            "source_status": {"fed_press": "REAL_TIME_OK"},
            "provenance_by_source": {"fed_press": "REAL"},
            "last_bar_close": {"SPY": "2026-12-02 15:04:00+00:00"},
            "staleness_timeout_s": 90.0,
        }, indent=1), encoding="utf-8")
    if assessment:
        (rt / "assessment_latest.json").write_text(json.dumps({
            "assessment_id": "f" * 64,
            "locked_at": "2026-12-02 15:04:00+00:00",
            "market_read": "as above",
            "asset_impacts": [
                {"asset": "SPY", "direction": "UNCERTAIN", "confidence": 0.2,
                 "rationale": "2 licensed outcome(s) vote"}],
        }, indent=1), encoding="utf-8")
    if intel:
        (rt / "market_intel_real.html").write_text(
            "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>R10 intel</title></head><body><p>intel page stub</p>"
            "</body></html>", encoding="utf-8")
    return rt


def make_production_cycle(root: Path, name: str, *, cycle_id: str,
                          chosen: str = "ma_cross_trend",
                          action: str = "PENDING",
                          reasons: list[str] | None = None) -> Path:
    """The AUTH-C nightly layout: runs/production/daily_cycle_<stamp>/summary.json."""
    d = root / "runs" / "production" / name
    d.mkdir(parents=True, exist_ok=True)
    summary = {
        "mode": "daily", "action": action,
        "asof_utc": "2026-12-03T04:30:00+00:00",
        "pending_open": 1, "idempotent_replay": False,
        "record": {
            "cycle_id": cycle_id, "action": action,
            "account_id": "MOCK-ACCT-001", "equity": "40000.00",
            "session_date": "2026-12-03", "cycle_number": 6,
            "chosen_strategy": chosen, "decision_status": "PENDING",
            "reasons": reasons if reasons is not None
            else ["PENDING_NEXT_SESSION_OPEN"],
            "data": {"research_admitted": False,
                     "admission_blockers": ["ADMISSION_NOT_RELEASED"]},
        },
        "data_admission": {"research_admitted": False,
                           "admission_blockers": ["ADMISSION_NOT_RELEASED"]},
    }
    (d / "summary.json").write_text(json.dumps(summary, indent=1),
                                    encoding="utf-8")
    return d


def full_sources(root: Path) -> tuple[dict, Path]:
    """Fixture tree + R10 runtime; returns (sources, runtime dir)."""
    tc.make_full_fixture_tree(root)
    runtime = make_r10_runtime(root)
    make_production_cycle(root, "daily_cycle_20261203_043000",
                          cycle_id="dcy-prod03")
    return tc.base_sources(root), runtime


def _overview(html: str) -> str:
    return tc._section_html(html, "business-overview")


# ---------------------------------------------------------------------------
# 1. All seven questions render from real fixtures
# ---------------------------------------------------------------------------

QUESTION_HEADINGS = [
    "1. 系统在运行吗？", "2. 市场什么状态？", "3. 现在用哪些策略？",
    "4. 今天交易了吗？为什么？", "5. 赚钱了吗？", "6. AI 在学习吗？",
    "7. 想看细节去哪？",
]
QUESTION_IDS = ["q1-running", "q2-market", "q3-strategies", "q4-traded",
                "q5-money", "q6-learning", "q7-links"]


def test_business_overview_renders_all_seven_questions(tmp_path):
    src, runtime = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED",
                             html_dir=runtime)
    sec = _overview(html)
    for heading in QUESTION_HEADINGS:
        assert heading in sec, f"missing question heading: {heading}"
    for qid in QUESTION_IDS:
        assert f"id='{qid}'" in sec, f"missing question anchor: {qid}"
    # Q1: R10 heartbeat verbatim phase/tick + health chips
    assert "MARKET_OPEN" in sec
    assert "2026-12-02T15:05:00+00:00" in sec
    assert "HEALTHY" in sec
    assert "FRESH" in sec
    # Q1: ops chain newest acceptance (forward_run_20261202 fixture)
    assert "COMPLETED" in sec
    # Q2: fused view market_read verbatim + assessment/connection chips
    assert "SPY=UNCERTAIN" in sec
    assert "assessment PRESENT" in sec
    assert "实时连接 CONNECTED" in sec
    # Q3: daily decision strategy + roster + learned weights verbatim
    assert "ma_cross_trend" in sec
    assert "B1_buy_hold_50_50" in sec
    assert "0.349225" in sec, "last registered weight (versions.json原文)"
    # Q4: action + reason verbatim + PENDING honesty note
    assert "PENDING" in sec
    assert "PENDING_NEXT_SESSION_OPEN" in sec
    assert "PENDING 是合法业务状态" in sec
    # Q6: learning register last change + R10 analysis freshness
    assert "496489236af3a3eb" in sec
    assert "2026-12-01T21:46:11+00:00" in sec
    assert "2026-12-02T15:04:00+00:00" in sec, "R10 analysis freshness"
    # Q7: intel page link RELATIVE to html_dir + same-page anchors
    assert "market_intel_real.html" in sec
    assert "href='#run-status'" in sec
    assert "href='#learning'" in sec


def test_business_overview_block_in_expected_positions(tmp_path):
    src, runtime = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED",
                             html_dir=runtime)
    ids = list(tc._sections(html))
    assert set(ids) == set(tc.EXPECTED_BLOCK_IDS)
    assert ids.index("business-overview") == 2, \
        "overview renders directly under hero + alerts"


def test_business_overview_money_derived_from_shadow_daily_state(tmp_path):
    src, _ = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sec = _overview(html)
    # verbatim latest equity + the declared derivation recomputed here
    assert "40168.07" in sec
    assert "40136.53" in sec
    assert "40037.72" in sec
    assert "0.42%" in sec, "(40168.07-40000)/40000*100 = 0.42"
    assert "0.34%" in sec, "(40136.53-40000)/40000*100 = 0.34"
    assert "0.09%" in sec, "(40037.72-40000)/40000*100 = 0.09"
    # the empty book renders NOT_STARTED, never an invented number
    assert "learning_blend" in sec
    assert "NOT_STARTED" in sec


def test_business_overview_derivation_rule_labelled(tmp_path):
    src, _ = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sec = _overview(html)
    assert "声明式推导" in sec, "return/drawdown labelled as declared derivations"
    assert "无任何真实资金" in sec, "MOCK/SHADOW boundary stated on the block"


# ---------------------------------------------------------------------------
# 2. Missing sources → honest markers, never a crash
# ---------------------------------------------------------------------------


def test_business_overview_all_sources_missing_renders_markers():
    html = mod.generate_html(sources=tc._all_none_sources(),
                             generated_at="FIXED")
    assert "business-overview" in tc._sections(html), \
        "the block always renders, even with every source missing"
    sec = _overview(html)
    for heading in QUESTION_HEADINGS:
        assert heading in sec
    assert "数据缺失" in sec
    assert sec.count("数据缺失") >= 5, "every missing question carries its marker"
    assert "区块渲染失败" not in html, "fail-soft must not trigger for None slots"


def test_business_overview_missing_r10_only_is_partial(tmp_path):
    tc.make_full_fixture_tree(tmp_path)  # NO r10 runtime files
    src = tc.base_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sec = _overview(html)
    assert "heartbeat.json 未发现" in sec
    assert "view_latest.json 未发现" in sec
    assert tc._sections(html)["business-overview"] == "PARTIAL"
    # real daily-chain answers still render from the fixture tree
    assert "40168.07" in sec


def test_business_overview_missing_summary_only_reports_it(tmp_path):
    tc.make_full_fixture_tree(tmp_path)
    make_r10_runtime(tmp_path)
    src = tc.base_sources(tmp_path)
    src["daily_summary"] = None  # the run tree vanishes
    html = mod.generate_html(sources=src, generated_at="FIXED")
    sec = _overview(html)
    assert "未发现任何运行 summary" in sec
    assert "SPY=UNCERTAIN" in sec, "R10 answers unaffected by the missing run"


# ---------------------------------------------------------------------------
# 3. No fabricated values (shared checker, then explicit placeholder scan)
# ---------------------------------------------------------------------------


def test_business_overview_no_fabricated_values(tmp_path):
    src, runtime = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="2026-11-30T00:00:00Z",
                             html_dir=runtime)
    tc._assert_no_fabrication(src, html)


def test_business_overview_has_no_demo_placeholders(tmp_path):
    src, runtime = full_sources(tmp_path)
    html = mod.generate_html(sources=src, generated_at="FIXED",
                             html_dir=runtime)
    sec = _overview(html)
    assert "绝不使用占位指标" in sec, "honesty promise stated on the block"
    for token in ("演示", "DEMO", "demo", "placeholder",
                  "123456", "example.com"):
        assert token not in sec, f"placeholder token leaked: {token}"
