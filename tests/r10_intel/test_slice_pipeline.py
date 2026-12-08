"""OFFLINE vertical slice (§5): the integration spine.

One walk through every module: sim stream → admitted bar store + event
store → gated analyses → cross-validation → aftermath → evidence
registration. State confinement is enforced by DevStateRoot; the entry
script refuses production roots before any write.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from apps.market_gateway.sim_stream import BASE as STREAM_BASE
from apps.market_gateway.sim_stream import ScriptedEventStream
from trading_lab.contracts.enums import AdjustmentKind
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.intel.corroboration import AftermathStatus, Agreement
from trading_lab.intel.evidence import register_evidence
from trading_lab.intel.slice_pipeline import run_vertical_slice, tally_bar_ingest
from trading_lab.intel.schema import SIMULATION_LABEL

REPO_ENTRY = Path(__file__).resolve().parents[2] / "scripts" / "run_r10_vertical_slice.py"


def _tmp_root(tmp_path: Path) -> DevStateRoot:
    tree = tmp_path / "devtree"
    (tree / "state").mkdir(parents=True)
    (tree / "pyproject.toml").write_text("[project]\nname='scaffold'\n", encoding="utf-8")
    return DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)


class TestEvidenceRegistration:
    def test_receipt_binds_id_digest_and_path(self, tmp_path):
        root = _tmp_root(tmp_path)
        payload = {"simulation": SIMULATION_LABEL, "k": 1}
        receipt = register_evidence(root, kind="SIM_X", payload=payload)
        assert receipt.evidence_id.startswith("EV-")
        assert receipt.path.exists()
        line = json.loads(receipt.path.read_text(encoding="utf-8").splitlines()[-1])
        assert line["evidence_id"] == receipt.evidence_id
        assert line["payload"] == payload

    def test_sim_kind_without_label_refused(self, tmp_path):
        root = _tmp_root(tmp_path)
        import pytest
        with pytest.raises(ValueError, match="SIMULATION_LABEL_REQUIRED"):
            register_evidence(root, kind="SIM_X", payload={"k": 1})

    def test_digest_stable_on_same_payload(self, tmp_path):
        root = _tmp_root(tmp_path)
        a = register_evidence(root, kind="SIM_X",
                              payload={"simulation": SIMULATION_LABEL, "k": "v"})
        b = register_evidence(root, kind="SIM_X",
                              payload={"simulation": SIMULATION_LABEL, "k": "v"})
        assert a.digest == b.digest


class TestSliceEndToEnd:
    def test_slice_walks_every_module(self, tmp_path):
        root = _tmp_root(tmp_path)
        result = run_vertical_slice(root=root)
        # analyses: the fed event passes the gate and produces a record
        assert len(result.analyses) >= 1
        assert all(a.simulation_label == SIMULATION_LABEL for a in result.analyses)
        # refusals: the gdelt sim event is transmission-refused, audited
        assert len(result.refusals) >= 1
        assert result.refusals[0].refusal_kind == "TRANSMISSION_REFUSED"
        assert result.refusals[0].verdict.allowed is False
        # corroboration + aftermath ran for the analyzed event, per asset
        assert len(result.corroborations) >= 1
        assert len(result.aftermaths) >= 1
        assert result.aftermaths[0].status.value in ("PENDING", "COMPLETE")
        # per-asset sanity: cross-asset mixing produced nonsense like
        # 1543 bps (QQQ baseline vs SPY close); synthetic moves are small
        for aftermath in result.aftermaths:
            if aftermath.move_so_far_bps is not None:
                assert abs(aftermath.move_so_far_bps) < 200, (
                    f"cross-asset contamination: {aftermath}")
        # evidence registered per stage with verifiable digests
        assert len(result.evidence) >= 5
        for receipt in result.evidence:
            assert receipt.path.exists()
            assert receipt.evidence_id.startswith("EV-")
        assert result.budget_occupied_usd > Decimal("0")
        assert result.events_ingested >= 2   # fed + geo both stored

    def test_slice_state_confined_to_root(self, tmp_path):
        tree = tmp_path / "devtree"
        (tree / "state").mkdir(parents=True)
        (tree / "pyproject.toml").write_text("[project]\nname='scaffold'\n",
                                             encoding="utf-8")
        before = {str(p) for p in tree.rglob("*") if p.is_file()}
        root = DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)
        result = run_vertical_slice(root=root)
        after = {str(p) for p in tree.rglob("*") if p.is_file()}
        new_files = after - before
        assert new_files, "the slice must have written state"
        root_prefix = str(root.root)
        assert all(f.startswith(root_prefix) for f in new_files)

    def test_entry_script_rejects_production_root(self, tmp_path):
        """The real entry script must refuse a production-rooted env var
        BEFORE writing anything (P0-C entry enforcement). The refusal is
        fail-closed on every platform; the reason code follows path
        semantics (Windows: PRODUCTION_ROOT_FORBIDDEN; POSIX: the literal
        Windows path resolves outside the POSIX dev tree →
        OUTSIDE_DEV_TREE — both refuse before any write; CI ubuntu run
        47870411893 is the RED evidence for the POSIX branch)."""
        env = dict(os.environ)
        env["SHUTU_R10_STATE_ROOT"] = "C:\\shutu\\state_r10_dev\\slice_should_not_exist"
        env.pop("PYTEST_CURRENT_TEST", None)   # behave like a real entry
        proc = subprocess.run(
            [sys.executable, str(REPO_ENTRY)], env=env,
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=str(tmp_path))
        assert proc.returncode != 0
        out = proc.stdout + proc.stderr
        if sys.platform == "win32":
            assert "PRODUCTION_ROOT_FORBIDDEN" in out
        else:
            assert "OUTSIDE_DEV_TREE" in out

    def test_full_window_scenario_isolated_from_default_state(self, tmp_path):
        """Review finding 3: the two fixtures reuse event ids with
        different content — the full-window run must use its own state
        root; sharing the default run's store would silently DUPLICATE
        stale lines and degrade every aftermath to PENDING."""
        import shutil
        state = (Path(__file__).resolve().parents[2] / "artifacts"
                 / "r10_state" / "scenario_isolation_test")
        env = dict(os.environ)
        env["SHUTU_R10_STATE_ROOT"] = str(state)
        env.pop("PYTEST_CURRENT_TEST", None)
        try:
            first = subprocess.run(
                [sys.executable, str(REPO_ENTRY)], env=env,
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=180, cwd=str(tmp_path))
            assert first.returncode == 0, first.stdout + first.stderr
            second = subprocess.run(
                [sys.executable, str(REPO_ENTRY), "--scenario", "full-window"],
                env=env, capture_output=True, encoding="utf-8",
                errors="replace", timeout=180, cwd=str(tmp_path))
            assert second.returncode == 0, second.stdout + second.stderr
            # the discriminating invariant: the full-window run ingests
            # its OWN three events fresh — a shared store would swallow
            # fed-0001/geo-0001 as DUPLICATEs of the default run's
            # different-content lines (stale availability times)
            assert "events ingested   : 3" in second.stdout, (
                "full-window run degraded by shared state: "
                + second.stdout[-2000:])
            assert "COMPLETE" in second.stdout
        finally:
            shutil.rmtree(state, ignore_errors=True)


def _bar(minute: int, *, close: Decimal = Decimal("600.25"),
         premature: bool = False, interval: str = "1m",
         asset: str = "SPY") -> MarketBar:
    ts = STREAM_BASE + dt.timedelta(minutes=minute)
    return MarketBar(
        asset_id=asset, ts_event_utc=ts,
        ts_available_utc=ts if premature else ts + dt.timedelta(minutes=1),
        interval=interval,
        open=Decimal("600.00"), high=Decimal("601.00"), low=Decimal("599.00"),
        close=close, volume=Decimal("100"), source="alpaca_iex_sim",
        adjustment=AdjustmentKind.RAW, quality="OK")


class TestBarIngestTally:
    """Round-3 P1-1: bars_admitted counts ACTUALLY ADMISSIBLE bars only;
    premature (audit-only), duplicates, revisions and rejections are
    counted separately — never folded into the admitted number."""

    def test_tally_counts_each_status_separately(self):
        store = MinuteBarStore()
        bars = [
            _bar(0),                                   # admitted
            _bar(1, close=Decimal("600.30")),          # admitted
            _bar(0),                                   # exact duplicate
            _bar(2, premature=True),                   # audit-only
            _bar(3, interval="7m"),                    # unsupported interval
        ]
        counts = tally_bar_ingest(store, bars)
        assert counts == {
            "bars_admitted": 2,
            "bars_premature_audited": 1,
            "bars_duplicate": 1,
            "bars_revised": 0,
            "bars_rejected": 1,
        }
        # the rejected bar never entered the store audit
        assert all(b.interval == "1m" for b in store.load_all())

    def test_sim_ingest_evidence_counts_separately(self, tmp_path):
        root = _tmp_root(tmp_path)
        run_vertical_slice(root=root)
        evidence_path = root.resolve("evidence/evidence.jsonl")
        records = [json.loads(line) for line in
                   evidence_path.read_text(encoding="utf-8").splitlines()]
        ingest = next(r for r in records if r["kind"] == "SIM_INGEST")
        payload = ingest["payload"]
        stream = ScriptedEventStream.default_spy_qqq()
        assert payload["bars_admitted"] == len(stream.bars)
        assert payload["bars_premature_audited"] == 0
        assert payload["bars_duplicate"] == 0
        assert payload["bars_revised"] == 0
        assert payload["bars_rejected"] == 0


class TestFullWindowFixture:
    """§4 E2E acceptance: a COMPLETE aftermath window produces the final
    engineered result, an incomplete window stays PENDING, per-asset
    cross-validation separates the assets, and the rendered dashboard
    matches the raw evidence line by line."""

    def _run(self, tmp_path, renderer=None):
        root = _tmp_root(tmp_path)
        result = run_vertical_slice(
            root=root, stream=ScriptedEventStream.full_aftermath_window(),
            dashboard_renderer=renderer)
        return root, result

    def test_complete_window_yields_engineered_finals(self, tmp_path):
        root, result = self._run(tmp_path)
        assert len(result.analyses) == 2            # fed-0001 + fed-0002
        assert len(result.refusals) == 1            # geo-0001
        assert result.events_ingested == 3
        assert result.bar_tally["bars_admitted"] == 80
        by = {(c.event_id, c.asset): c for c in result.corroborations}
        assert by[("fed-0001", "SPY")].agreement is Agreement.AGREE
        assert by[("fed-0001", "QQQ")].agreement is Agreement.CONTRADICT
        am = {(a.event_id, a.asset): a for a in result.aftermaths}
        # aftermath move uses its documented convention: first POST-event
        # bar's open (SPY 600.00 / QQQ 520.00) — the PRE-event close
        # baseline (600.25 / 520.10) is asserted via the cross-validation
        # agreements above (AGREE requires that baseline's engineering)
        assert am[("fed-0001", "SPY")].status is AftermathStatus.COMPLETE
        assert am[("fed-0001", "SPY")].final_move_bps == Decimal("-45.8")
        assert am[("fed-0001", "QQQ")].status is AftermathStatus.COMPLETE
        assert am[("fed-0001", "QQQ")].final_move_bps == Decimal("30.8")
        for key in (("fed-0002", "SPY"), ("fed-0002", "QQQ")):
            assert am[key].status is AftermathStatus.PENDING
            assert am[key].final_move_bps is None
            assert am[key].move_so_far_bps is not None

    def test_evidence_registers_source_mode_and_grade(self, tmp_path):
        """§4: research evidence registration carries the correct data
        source (SIM_SYNTHETIC) and run mode (OFFLINE_SIMULATION)."""
        root, result = self._run(tmp_path)
        records = [json.loads(line) for line in root.resolve(
            "evidence/evidence.jsonl").read_text(
            encoding="utf-8").splitlines()]
        analysis_payloads = [r["payload"]["analysis"] for r in records
                             if r["kind"] == "SIM_ANALYSIS"]
        assert len(analysis_payloads) == 2
        for payload in analysis_payloads:
            assert payload["dataset_class"] == "SIM_SYNTHETIC"
            assert payload["run_mode"] == "OFFLINE_SIMULATION"
            assert payload["evidence_grade"] == "SIM_DOCUMENTED"

    def test_dashboard_matches_raw_evidence(self, tmp_path):
        cockpit_dir = Path(__file__).resolve().parents[2] / "cockpit"
        sys.path.insert(0, str(cockpit_dir))   # flat module dir (order-safe)
        from cockpit.blocks_market_intel import render_market_intel_page
        root, result = self._run(tmp_path,
                                 renderer=render_market_intel_page)
        page = Path(result.dashboard_path).read_text(encoding="utf-8")
        records = [json.loads(line) for line in root.resolve(
            "evidence/evidence.jsonl").read_text(
            encoding="utf-8").splitlines()]
        aftermath_payloads = [r["payload"]["aftermath"] for r in records
                              if r["kind"] == "SIM_AFTERMATH"]
        ingest = next(r["payload"] for r in records
                      if r["kind"] == "SIM_INGEST")
        # every aftermath move rendered on the page == the raw evidence
        for ap in aftermath_payloads:
            if ap["status"] == "COMPLETE":
                assert f"{ap['final_move_bps']} bps (final)" in page
            else:
                assert f"{ap['move_so_far_bps']} bps (move so far" in page
        # admitted-bar KPI == the SIM_INGEST evidence number
        assert f"<div class='kpi-value'>{ingest['bars_admitted']}</div>" in page
        assert "PENDING" in page
        assert "CONTRADICT" in page
        assert "<svg" in page          # price-path charts rendered
        assert "fed-0001" in page and "fed-0002" in page
