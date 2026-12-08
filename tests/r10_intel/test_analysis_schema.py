"""C线 C1: six-category structured analysis schema.

Facts / inferences / rationale / impact / confidence / contradicting
evidence / unknowns / aftermath are schema-separated fields; the
OFFLINE_SIMULATION label is validator-enforced (a record that could be
mistaken for a real run cannot exist).
"""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import ValidationError

from trading_lab.data.events_r10 import DatasetClass, EventCategory
from trading_lab.intel.schema import (
    AnalysisFact,
    AnalysisOutcome,
    EvidenceGrade,
    EvidenceKind,
    ImpactDirection,
    ImpactHorizon,
    RunMode,
)

NOW = dt.datetime(2026, 12, 4, 14, 33, 0, tzinfo=dt.timezone.utc)


def _fact(ref: str = "fed-0001") -> AnalysisFact:
    return AnalysisFact(statement="Fed statement released", kind=EvidenceKind.OBSERVED_EVENT,
                        evidence_ref=ref)


def _record(**overrides) -> AnalysisOutcome:
    defaults: dict = dict(
        analysis_id="an-0001", event_id="fed-0001",
        category=EventCategory.MONETARY,
        facts=(_fact(),),
        inferences=("Policy path repricing likely",),
        rationale="Statement wording shifted toward higher-for-longer.",
        impact_direction=ImpactDirection.BEARISH,
        impact_targets=("SPY", "QQQ"),
        impact_horizon=ImpactHorizon.INTRADAY,
        confidence=0.6,
        contradicting_evidence=(),
        unknowns=("Term premium response",),
        aftermath_horizon_minutes=30,
        analysis_generated_at=NOW,
        dataset_class=DatasetClass.SIM_SYNTHETIC,
        run_mode=RunMode.OFFLINE_SIMULATION,
        evidence_grade=EvidenceGrade.SIM_DOCUMENTED,
        simulation_label="OFFLINE_SIMULATION",
        verdict_reasons=(),
        budget_row_id=1,
    )
    defaults.update(overrides)
    return AnalysisOutcome(**defaults)


class TestSchemaDiscipline:
    def test_valid_record_roundtrips(self):
        record = _record()
        parsed = AnalysisOutcome.model_validate_json(record.model_dump_json())
        assert parsed == record

    def test_wrong_simulation_label_refused(self):
        with pytest.raises(ValidationError, match="SIMULATION_LABEL_REQUIRED"):
            _record(simulation_label="LIVE")

    def test_empty_facts_refused(self):
        with pytest.raises(ValidationError):
            _record(facts=())

    def test_confidence_out_of_range_refused(self):
        with pytest.raises(ValidationError):
            _record(confidence=1.5)

    def test_facts_and_inferences_are_separate_fields(self):
        record = _record(inferences=(), contradicting_evidence=("Might be noise",))
        assert record.facts and record.inferences == ()
        assert record.contradicting_evidence == ("Might be noise",)

    def test_all_six_categories_accepted(self):
        for category in EventCategory:
            record = _record(category=category)
            assert record.category is category


class TestSimulationRecordDiscipline:
    """Round-3 P0-2: data source, run mode and evidence grade are
    independent fields, and an offline-simulation record can never
    label itself LIVE_FORWARD."""

    def test_schema_carries_run_mode_and_evidence_grade(self):
        assert "run_mode" in AnalysisOutcome.model_fields
        assert "evidence_grade" in AnalysisOutcome.model_fields

    def test_live_forward_record_refused(self):
        with pytest.raises(ValidationError, match="SIM_RECORD_DISCIPLINE"):
            _record(dataset_class=DatasetClass.LIVE_FORWARD)

    def test_record_carries_distinct_source_mode_and_grade(self):
        record = _record()
        assert record.dataset_class is DatasetClass.SIM_SYNTHETIC
        assert record.run_mode is RunMode.OFFLINE_SIMULATION
        assert record.evidence_grade is EvidenceGrade.SIM_DOCUMENTED
