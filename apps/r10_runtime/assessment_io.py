"""Assessment serialization shared by the runtime and the one-shot
fused-synthesis path (2026-12-09 ruling §6/§8) — ONE payload shape on
disk, whatever process wrote it."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

__all__ = ["assessment_payload"]


def assessment_payload(assessment: Any) -> dict[str, Any]:
    """JSON-safe dict for a UnifiedAssessment: dataclass fields recurse;
    per-event outcomes dump via their pydantic contract (mode="json")
    or fall back to their string form (auxiliary detail, never the
    fields downstream readers consume)."""
    if not is_dataclass(assessment):
        raise TypeError("assessment_payload expects a dataclass assessment")
    payload = asdict(assessment)
    payload["outcomes"] = [
        o.model_dump(mode="json") if hasattr(o, "model_dump") else str(o)
        for o in getattr(assessment, "outcomes", ())]
    return payload
