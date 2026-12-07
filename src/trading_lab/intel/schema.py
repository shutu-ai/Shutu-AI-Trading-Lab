"""Six-category structured analysis output schema (C线 C1).

One record per analyzed event, across all six ``EventCategory`` values.
The schema FORCES separation of: observed facts (each citing its
evidence), inferences, rationale, impact direction/targets/horizon,
confidence, contradicting evidence, unknowns and the aftermath horizon —
an analysis that cannot show its own evidence chain cannot be recorded.

``simulation_label`` is validator-enforced to the literal
``OFFLINE_SIMULATION``: a record from this layer can never masquerade as
a real-data or real-LLM run.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field, model_validator

from trading_lab.contracts.events import NonEmptyStr, UtcDatetime, _Contract
from trading_lab.data.events_r10 import DatasetClass, EventCategory

__all__ = [
    "AnalysisFact",
    "AnalysisOutcome",
    "EvidenceKind",
    "ImpactDirection",
    "ImpactHorizon",
    "SIMULATION_LABEL",
]

SIMULATION_LABEL = "OFFLINE_SIMULATION"

PositiveInt = Annotated[int, Field(gt=0)]
ConfidenceFloat = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class ImpactDirection(StrEnum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    UNCERTAIN = "UNCERTAIN"


class ImpactHorizon(StrEnum):
    INTRADAY = "INTRADAY"
    DAYS = "DAYS"
    WEEKS = "WEEKS"


class EvidenceKind(StrEnum):
    OBSERVED_EVENT = "OBSERVED_EVENT"
    OBSERVED_BAR = "OBSERVED_BAR"
    DERIVED = "DERIVED"


class AnalysisFact(_Contract):
    """One observed fact with its evidence citation — never a guess."""

    statement: NonEmptyStr
    kind: EvidenceKind
    evidence_ref: NonEmptyStr   # event_id or bar_key


class AnalysisOutcome(_Contract):
    """The structured analysis record for one event (the only payload the
    sim-LLM pipeline emits downstream)."""

    analysis_id: NonEmptyStr
    event_id: NonEmptyStr
    category: EventCategory   # the six-class discriminator

    facts: tuple[AnalysisFact, ...]
    inferences: tuple[NonEmptyStr, ...]
    rationale: NonEmptyStr

    impact_direction: ImpactDirection
    impact_targets: tuple[NonEmptyStr, ...]
    impact_horizon: ImpactHorizon
    confidence: ConfidenceFloat

    contradicting_evidence: tuple[NonEmptyStr, ...]
    unknowns: tuple[NonEmptyStr, ...]
    aftermath_horizon_minutes: PositiveInt

    analysis_generated_at: UtcDatetime
    dataset_class: DatasetClass
    simulation_label: str
    verdict_reasons: tuple[NonEmptyStr, ...]
    budget_row_id: int

    @model_validator(mode="after")
    def _discipline(self) -> "AnalysisOutcome":
        if self.simulation_label != SIMULATION_LABEL:
            raise ValueError(
                f"SIMULATION_LABEL_REQUIRED: analysis records must carry "
                f"{SIMULATION_LABEL!r}, got {self.simulation_label!r}")
        if not self.facts:
            raise ValueError(
                "FACTS_REQUIRED: an analysis cites at least one observed "
                "fact with its evidence")
        return self
