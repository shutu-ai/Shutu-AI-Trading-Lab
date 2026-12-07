"""R10 unified experiment protocol v2 — group specs + increment
definition (研究线, T0-R1 P0-A).

The five-arm fair comparison G0–G4, all arms on the SAME daily baseline
(no arm gets a different history or a different fill rule). ``G4 − G3``
is THE LLM independent increment; ``NO_INCREMENT`` and ``INCONCLUSIVE``
are first-class admissible outcomes — a null result is a result, and
feature count never translates into an effectiveness claim. Holdout
stays SEALED: no field here references holdout access, and the spec
types make such a field inexpressible.

The authoritative prose protocol lives in
``docs/research/R10_G0-G4_protocol_v2.md``; this module is the data
interface experiments will consume (frozen dataclasses, same spirit as
``validation.protocol`` — a change means a new version, never a silent
edit).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

__all__ = [
    "GROUP_SPECS",
    "INCREMENT_DEFINITION",
    "GroupSpec",
    "IncrementDefinition",
    "ResearchGroup",
]


class ResearchGroup(StrEnum):
    G0 = "G0"   # daily baseline only
    G1 = "G1"   # daily baseline + realtime bars
    G2 = "G2"   # daily baseline + multi-source structured events
    G3 = "G3"   # daily baseline + realtime bars + multi-source events (no new LLM)
    G4 = "G4"   # G3 + LLM synthesis — the increment carrier


@dataclass(frozen=True)
class GroupSpec:
    group: ResearchGroup
    data_composition: str
    data_available_at: str   # PIT availability rule for the arm's inputs
    baseline: str = "shared daily baseline (identical across G0-G4)"


@dataclass(frozen=True)
class IncrementDefinition:
    comparison: str
    admissible_results: tuple[str, ...] = field(default=(
        "INCREMENT", "NO_INCREMENT", "INCONCLUSIVE"))


GROUP_SPECS: tuple[GroupSpec, ...] = (
    GroupSpec(
        group=ResearchGroup.G0,
        data_composition="daily OHLCV baseline only",
        data_available_at="daily bar at its vendor availability stamp",
    ),
    GroupSpec(
        group=ResearchGroup.G1,
        data_composition="daily baseline + realtime 1m/agg bars (sim admitted set)",
        data_available_at="bar admissible at minute close (bars_r10 semantics)",
    ),
    GroupSpec(
        group=ResearchGroup.G2,
        data_composition="daily baseline + multi-source structured events (MarketEvent)",
        data_available_at="event actual_available_at (PIT boundary, strict <=)",
    ),
    GroupSpec(
        group=ResearchGroup.G3,
        data_composition="daily baseline + realtime bars + multi-source events; "
                         "no new LLM analysis",
        data_available_at="min(bar close, event actual_available) per input",
    ),
    GroupSpec(
        group=ResearchGroup.G4,
        data_composition="G3 inputs + LLM structured synthesis (gated by "
                         "transmission verdict; sim-LLM offline phase)",
        data_available_at="G3 inputs + analysis_generated_at >= event "
                          "actual_available",
    ),
)

INCREMENT_DEFINITION = IncrementDefinition(
    comparison="G4 - G3 = the LLM independent increment "
               "(identical inputs below the analysis layer)",
)
