"""D线: Market Intelligence dashboard — anti-forgery tests.

The page is generated ONLY from an OFFLINE_SIMULATION slice run; it must
carry the banner, label every source as sim, show refusals honestly,
render analysis fields separated, and render honest empty states — never
fabricated rows, never a real-data claim.
"""

from __future__ import annotations

import re
import sys
from decimal import Decimal
from pathlib import Path

COCKPIT_DIR = Path(__file__).resolve().parents[2] / "cockpit"
sys.path.insert(0, str(COCKPIT_DIR))   # cockpit is a FLAT module dir, not a package

from blocks_market_intel import render_market_intel_page   # noqa: E402

from trading_lab.data.dev_root import DevStateRoot
from trading_lab.intel.schema import SIMULATION_LABEL
from trading_lab.intel.slice_pipeline import SliceResult, run_vertical_slice

GENERATED_AT = "2026-12-07T18:00:00+00:00"


def _tmp_root(tmp_path):
    tree = tmp_path / "devtree"
    (tree / "state").mkdir(parents=True)
    (tree / "pyproject.toml").write_text("[project]\nname='s'\n", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)


def _run_slice(tmp_path):
    from cockpit.blocks_market_intel import render_market_intel_page as renderer
    return run_vertical_slice(root=_tmp_root(tmp_path),
                              dashboard_renderer=renderer)


def _empty_result() -> SliceResult:
    return SliceResult(
        events_ingested=0, events_refused=0, analyses=(), refusals=(),
        corroborations=(), aftermaths=(), evidence=(),
        dashboard_path=None, budget_occupied_usd=Decimal("0"), events=(),
        bar_tally={"bars_admitted": 0, "bars_premature_audited": 0,
                   "bars_duplicate": 0, "bars_revised": 0,
                   "bars_rejected": 0},
        chart_series=())


class TestAntiForgery:
    def test_page_carries_offline_simulation_banner(self, tmp_path):
        result = _run_slice(tmp_path)
        page = (tmp_path / "devtree" / "state" / "r10" / "dashboard"
                / "index.html").read_text(encoding="utf-8")
        assert "OFFLINE_SIMULATION" in page
        assert result.dashboard_path is not None

    def test_sources_labeled_sim_only(self, tmp_path):
        result = _run_slice(tmp_path)
        page = (tmp_path / "devtree" / "state" / "r10" / "dashboard"
                / "index.html").read_text(encoding="utf-8")
        # every alpaca mention must be the _sim source — never bare iex
        assert "alpaca_iex_sim" in page
        assert not re.search(r"alpaca_iex(?!_sim)", page)

    def test_refusals_visible_with_reasons(self, tmp_path):
        _run_slice(tmp_path)
        page = (tmp_path / "devtree" / "state" / "r10" / "dashboard"
                / "index.html").read_text(encoding="utf-8")
        assert "geo-0001" in page
        assert "TRANSMISSION_REFUSED" in page
        assert "SOURCE_LLM_NOT_ALLOWED" in page

    def test_analysis_card_fields_separated(self, tmp_path):
        _run_slice(tmp_path)
        page = (tmp_path / "devtree" / "state" / "r10" / "dashboard"
                / "index.html").read_text(encoding="utf-8")
        for section in ("事实 Facts", "推断 Inferences", "依据 Rationale",
                        "未知项 Unknowns"):
            assert section in page, section
        # round-3 P0-2: source / mode / grade chip — never LIVE_FORWARD
        assert "SIM_SYNTHETIC · OFFLINE_SIMULATION · SIM_DOCUMENTED" in page
        assert "LIVE_FORWARD" not in page

    def test_empty_result_renders_honest_empty_states(self):
        page = render_market_intel_page(_empty_result(),
                                        generated_at=GENERATED_AT)
        assert "NOT_STARTED" in page
        assert "an-fed-0001" not in page      # no fabricated analyses
        assert "fed-0001" not in page         # no fabricated events

    def test_no_fabricated_numbers_on_empty(self):
        page = render_market_intel_page(_empty_result(),
                                        generated_at=GENERATED_AT)
        assert "CONTRADICT" not in page       # nothing ran: no agreements shown

    def test_empty_run_does_not_claim_freshness(self):
        """A zero-data run must not render a green LATEST chip — that
        would fabricate freshness on an empty state."""
        page = render_market_intel_page(_empty_result(),
                                        generated_at=GENERATED_AT)
        assert '<span class="chip ok">LATEST' not in page
