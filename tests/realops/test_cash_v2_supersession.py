"""Cash V2 supersession register (2026-12-13 directive §3):

- append-only, hash-chained ``supersession_cash_v2.jsonl`` next to the R7
  registries — old verdicts are NEVER rewritten, the register only records
  what superseded them;
- ``load_research_history`` verifies the register (verify-before-read, same
  discipline as the ledgers) and injects it into the generator context so
  the next R7 round reads the fixed results, failure reasons and fair
  baselines instead of the superseded absolute-return verdicts.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from trading_lab.research_agent.experiment_registry import (
    ExperimentRegistry, HypothesisLedger, HypothesisRecord,
    RegistryIntegrityError,
)
from trading_lab.research_agent.hypothesis_gen import (
    load_research_history, read_supersession_register,
)

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from register_cash_v2_supersession import build_register_rows, main as register_main  # noqa: E402


def _replay_doc(rows: list[dict]) -> dict:
    return {"execution": "research-cash-v2",
            "source_sha256": "ab" * 32,
            "scope": "HIST-EXP-UNVERIFIED", "rows": rows}


def _replay_row(hyp_id: str, name: str, verdict: str, original: str) -> dict:
    def metrics(ret: str, mdd: str) -> dict:
        return {"total_return_pct": ret, "max_drawdown_pct": mdd}

    return {
        "id": hyp_id, "symbol": "QQQ", "name": name, "dataset": "d" * 64,
        "original": original, "verdict": verdict, "reasons": ("r",),
        "paired_months": {"status": "NO_FLAG", "adjusted_p": 1.0},
        "costs": {
            "1": {"full": metrics("109.74", "15.64"),
                  "same_symbol": {"full": metrics("142.94", "30.05")},
                  "B1": {"full": metrics("131.58", "30.05")}},
            "2": {"full": metrics("89.63", "15.64")},
            "3": {"full": metrics("89.63", "15.64")},
        },
    }


def _seed_ledger(tmp_path: Path, ids: list[str]) -> None:
    ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
    for i, hyp_id in enumerate(ids):
        ledger.append(HypothesisRecord(
            hypothesis_id=hyp_id, factor_name=f"f_{i}", symbol="QQQ",
            statement="S" * 300, status="HYPOTHESIZED"))


def _write_replay(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(_replay_doc(rows)), encoding="utf-8")
    return path


class TestRegisterScript:
    def test_append_only_chained_and_idempotent(self, tmp_path):
        ids = [f"{i:06d}" + "0" * 58 for i in range(2)]
        _seed_ledger(tmp_path, ids)
        replay = _write_replay(tmp_path, [
            _replay_row(ids[0], "qqq_vol25_lowvol_gate_026", "PASS", "PASS"),
            _replay_row(ids[1], "mean_reversion_zscore_5d", "FAIL", "PASS"),
        ])
        out = tmp_path / "supersession_cash_v2.jsonl"
        assert register_main(["--replay", str(replay),
                              "--registry-dir", str(tmp_path)]) == 0
        assert register_main(["--replay", str(replay),
                              "--registry-dir", str(tmp_path)]) == 0
        first = out.read_bytes()
        assert register_main(["--replay", str(replay),
                              "--registry-dir", str(tmp_path)]) == 0
        assert out.read_bytes() == first, "rerun must be byte-identical"
        rows = read_supersession_register(out)
        assert len(rows) == 2
        assert [r["seq"] for r in rows] == [1, 2]
        assert rows[0]["prev_digest"] == "GENESIS"
        assert rows[1]["prev_digest"] == rows[0]["digest"]
        assert rows[0]["cash_v2_verdict"] == "PASS"
        assert rows[1]["old_verdict"] == "PASS"
        assert rows[1]["cash_v2_verdict"] == "FAIL"
        assert rows[0]["old_status"] == "HYPOTHESIZED"
        assert rows[0]["replay_code_sha"] == "ab" * 32
        assert rows[0]["cash_v2_return_regular"] == "109.74"
        assert rows[0]["same_symbol_buy_hold_return"] == "142.94"
        assert rows[0]["benchmark_5050_return"] == "131.58"

    def test_unknown_ledger_id_recorded_honestly(self, tmp_path):
        ids = ["9" * 64]
        replay = _write_replay(tmp_path, [
            _replay_row(ids[0], "orphan_rule", "PASS", "INCONCLUSIVE")])
        # no ledger entry for ids[0] — the register must not invent a status
        assert register_main(["--replay", str(replay),
                              "--registry-dir", str(tmp_path)]) == 0
        rows = read_supersession_register(tmp_path / "supersession_cash_v2.jsonl")
        assert rows[0]["old_status"] == "NOT_IN_LEDGER"


class TestHistoryInjection:
    def _prepare(self, tmp_path):
        ids = [f"{i:06d}" + "0" * 58 for i in range(2)]
        _seed_ledger(tmp_path, ids)
        replay = _write_replay(tmp_path, [
            _replay_row(ids[0], "qqq_vol25_lowvol_gate_026", "PASS", "PASS"),
            _replay_row(ids[1], "mean_reversion_zscore_5d", "FAIL", "PASS"),
        ])
        register_main(["--replay", str(replay),
                       "--registry-dir", str(tmp_path)])
        exp = ExperimentRegistry(tmp_path / "experiments.jsonl")
        return ids, exp, tmp_path / "supersession_cash_v2.jsonl"

    def test_injects_verified_supersession(self, tmp_path):
        ids, exp, sup = self._prepare(tmp_path)
        history = load_research_history(experiments=exp,
                                        hypotheses=HypothesisLedger(
                                            tmp_path / "hypotheses.jsonl"),
                                        supersession_path=sup)
        block = history["cash_v2_supersession"]
        assert block["count"] == 2
        assert len(block["entries"]) == 2
        assert block["entries"][0]["hypothesis_id"] == ids[0]
        assert "research-cash-v2" in block["disclosure"]

    def test_missing_file_leaves_key_absent(self, tmp_path):
        ids, exp, _ = self._prepare(tmp_path)
        history = load_research_history(
            experiments=exp,
            hypotheses=HypothesisLedger(tmp_path / "hypotheses.jsonl"),
            supersession_path=tmp_path / "nope.jsonl")
        assert "cash_v2_supersession" not in history

    def test_entries_carry_superseded_marker_valid_view(self, tmp_path):
        """2026-12-15 §5 研究证据有效视图: entries whose hypothesis_id is in
        the register carry the "superseded" marker (old verdict verbatim,
        replacement facts attached); entries absent from the register are
        untouched."""
        ids = [f"{i:06d}" + "0" * 58 for i in range(3)]
        _seed_ledger(tmp_path, ids)
        replay = _write_replay(tmp_path, [
            _replay_row(ids[0], "qqq_vol25_lowvol_gate_026", "PASS", "PASS"),
            _replay_row(ids[1], "mean_reversion_zscore_5d", "FAIL", "PASS"),
        ])
        register_main(["--replay", str(replay),
                       "--registry-dir", str(tmp_path)])
        history = load_research_history(
            experiments=ExperimentRegistry(tmp_path / "experiments.jsonl"),
            hypotheses=HypothesisLedger(tmp_path / "hypotheses.jsonl"),
            supersession_path=tmp_path / "supersession_cash_v2.jsonl")
        by_id = {e["hypothesis_id"]: e
                 for e in history["latest_by_hypothesis"]}
        marked = by_id[ids[0]]
        assert marked["superseded"]["cash_v2_verdict"] == "PASS"
        assert marked["superseded"]["old_verdict"] == "PASS"
        assert marked["superseded"]["evidence_ref"]
        assert marked["verdict"] != "SUPERSEDED", \
            "the old verdict is never rewritten — only annotated"
        assert "superseded" not in by_id[ids[2]], \
            "a hypothesis absent from the register carries no marker"

    def test_tampered_register_refuses_history(self, tmp_path):
        ids, exp, sup = self._prepare(tmp_path)
        good = json.loads(sup.read_text(encoding="utf-8").splitlines()[0])
        good["cash_v2_verdict"] = "PASS"   # flip a FAIL to PASS
        lines = sup.read_text(encoding="utf-8").splitlines()
        lines[1] = json.dumps(good, sort_keys=True, separators=(",", ":"))
        sup.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError):
            load_research_history(
                experiments=exp,
                hypotheses=HypothesisLedger(tmp_path / "hypotheses.jsonl"),
                supersession_path=sup)


def test_build_register_rows_shape():
    row = _replay_row("1" * 64, "n", "PASS", "FAIL")
    built = build_register_rows(_replay_doc([row]), statuses={"1" * 64: "VALIDATED"},
                                replay_ref="replay.json",
                                now="2026-12-13T00:00:00+00:00")
    assert built[0]["old_status"] == "VALIDATED"
    assert built[0]["superseded_at"] == "2026-12-13T00:00:00+00:00"
