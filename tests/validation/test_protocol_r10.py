"""研究线: G0–G4 unified experiment protocol v2 — group specs + increment
definition (T0-R1 P0-A).

All five arms share the SAME daily baseline; G4−G3 is THE LLM independent
increment; NO_INCREMENT / INCONCLUSIVE are first-class admissible
results; no field can reference holdout access (holdout stays SEALED).
"""

from __future__ import annotations

import dataclasses

import pytest

from trading_lab.validation.protocol_r10 import (
    GROUP_SPECS,
    INCREMENT_DEFINITION,
    ResearchGroup,
    GroupSpec,
)


class TestGroupSpecs:
    def test_five_groups_in_order(self):
        assert [spec.group for spec in GROUP_SPECS] == list(ResearchGroup)

    def test_all_groups_share_the_daily_baseline(self):
        for spec in GROUP_SPECS:
            assert "daily baseline" in spec.baseline.lower()

    def test_g4_minus_g3_is_the_llm_increment(self):
        g3 = next(s for s in GROUP_SPECS if s.group is ResearchGroup.G3)
        g4 = next(s for s in GROUP_SPECS if s.group is ResearchGroup.G4)
        assert "llm" in g4.data_composition.lower()
        assert "no new llm" in g3.data_composition.lower()   # G3 excludes it

    def test_specs_are_frozen(self):
        for spec in GROUP_SPECS:
            with pytest.raises(dataclasses.FrozenInstanceError):
                object.__setattr__  # noqa: B018 - existence check companion
                spec.group = ResearchGroup.G0   # type: ignore[misc]

    def test_every_group_declares_availability_rule(self):
        for spec in GROUP_SPECS:
            assert spec.data_available_at.strip()


class TestIncrementDefinition:
    def test_three_admissible_results(self):
        assert INCREMENT_DEFINITION.admissible_results == (
            "INCREMENT", "NO_INCREMENT", "INCONCLUSIVE")

    def test_comparison_is_g4_minus_g3(self):
        assert "G4" in INCREMENT_DEFINITION.comparison
        assert "G3" in INCREMENT_DEFINITION.comparison

    def test_no_effectiveness_improvement_claim_field(self):
        # the definition cannot carry a "strategy effectiveness improved"
        # claim — only the three honest outcomes
        fields = {f.name for f in dataclasses.fields(IncrementDefinition)}
        assert "claim" not in fields
        assert "effectiveness" not in fields


from trading_lab.validation.protocol_r10 import IncrementDefinition  # noqa: E402
