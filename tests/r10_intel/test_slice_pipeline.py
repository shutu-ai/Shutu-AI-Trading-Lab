"""OFFLINE vertical slice (§5): the integration spine.

One walk through every module: sim stream → admitted bar store + event
store → gated analyses → cross-validation → aftermath → evidence
registration. State confinement is enforced by DevStateRoot; the entry
script refuses production roots before any write.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from trading_lab.data.dev_root import DevStateRoot
from trading_lab.intel.evidence import register_evidence
from trading_lab.intel.slice_pipeline import run_vertical_slice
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
        assert result.aftermaths[0].window_complete in (True, False)   # honest either way
        # per-asset sanity: cross-asset mixing produced nonsense like
        # 1543 bps (QQQ baseline vs SPY close); synthetic moves are small
        for aftermath in result.aftermaths:
            if aftermath.realized_move_bps is not None:
                assert abs(aftermath.realized_move_bps) < 200, (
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
        BEFORE writing anything (P0-C entry enforcement)."""
        env = dict(os.environ)
        env["SHUTU_R10_STATE_ROOT"] = "C:\\shutu\\state_r10_dev\\slice_should_not_exist"
        env.pop("PYTEST_CURRENT_TEST", None)   # behave like a real entry
        proc = subprocess.run(
            [sys.executable, str(REPO_ENTRY)], env=env,
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=str(tmp_path))
        assert proc.returncode != 0
        assert "PRODUCTION_ROOT_FORBIDDEN" in (proc.stdout + proc.stderr)
