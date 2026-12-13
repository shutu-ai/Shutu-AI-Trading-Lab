"""Prereg-yaml drift pin (review fix 2026-12-13, Important #2).

``configs/r7_prereg_v2.yaml`` is documentation of code-constant authority:
the code constants (hypothesis.py / validate.py / factor_library.py) GOVERN
enumeration and rules, and this test makes any yaml<->code drift LOUD
instead of silent. The yaml itself says: 漂移以先提交者为准 — now a drifting
side fails this test before it can mislead a round.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

from trading_lab.research_agent.factor_library import FACTOR_LIBRARY
from trading_lab.research_agent.hypothesis import (
    FACTOR_PREREG, MAX_TRIALS_PER_ROUND, STUDY_PREREG, STUDY_PREREG_V2,
    STATEMENT_TEMPLATES,
)
from trading_lab.research_agent.validate import STRESS_FACTORS

REPO = Path(__file__).resolve().parents[2]

V2_DOC = Path(REPO / "configs/r7_prereg_v2.yaml")


def _doc() -> dict:
    return yaml.safe_load(V2_DOC.read_text(encoding="utf-8"))


class TestPreregV2YamlPinnedToCode:
    def test_prereg_versions_match_code_constants(self):
        doc = _doc()
        assert doc["prereg_version"] == STUDY_PREREG_V2
        assert doc["base_prereg"] == STUDY_PREREG
        assert doc["study_id"] == "r7-c-line-research-cycle"

    def test_trial_cap_matches_code(self):
        assert _doc()["hypothesis_enumeration"]["trial_cap_per_round"] \
            == MAX_TRIALS_PER_ROUND

    def test_new_factors_exist_in_library_and_templates(self):
        doc = _doc()
        declared = [row["factor"] for row in
                    doc["hypothesis_enumeration"]["new_factors"]]
        assert set(declared) == {name for name, prereg in
                                 FACTOR_PREREG.items()
                                 if prereg == STUDY_PREREG_V2}
        for name in declared:
            assert name in FACTOR_LIBRARY
            assert name in STATEMENT_TEMPLATES

    def test_deferred_families_stay_unimplemented(self):
        """登记为 REQUIRES_DRIVER_EXTENSION 的家族必须保持未实现——
        出现于 FACTOR_LIBRARY 即为越权实现（先声明后执行被破坏）。"""
        doc = _doc()
        deferred = [row["factor"]
                    for row in doc.get("deferred_families", ())]
        assert deferred, "the yaml must keep naming the deferred families"
        for name in deferred:
            assert name not in FACTOR_LIBRARY
            assert name not in STATEMENT_TEMPLATES

    def test_universe_and_stress_factors_match_code(self):
        doc = _doc()
        assert list(doc["universe"]["symbols"]) == ["SPY", "QQQ"]
        assert list(doc["comparisons"]["cost_stress_factors"]) \
            == list(STRESS_FACTORS)
