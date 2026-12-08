"""Slice-side activation registry (C线).

The vertical slice's attested runtime scope and per-source activations.
Fed-only is the honest status quo (master plan §D3): GDELT metadata is
declared (storage yes / LLM transmission NO) with a PENDING authorization
ref — the fixture encodes the current authorization reality, not a wish.
Unknown source ids refuse: no ad-hoc activations at analysis time.
"""

from __future__ import annotations

from trading_lab.data.events_r10 import InfoSourceActivation

__all__ = ["SLICE_SCOPE", "build_slice_activation"]

#: attested runtime LLM scope — (source_id, category) PAIRS. Fed-only.
SLICE_SCOPE = frozenset({
    ("fed_press", "MONETARY"),
    ("fed_press", "MACRO"),
})

_PRESETS: dict[str, dict] = {
    "fed_press": dict(
        source_id="fed_press",
        allowed=True,
        data_categories=("MONETARY", "MACRO"),
        min_interval_seconds=60,
        storage_allowed=True,
        research_use_allowed=True,
        llm_transmission_allowed=True,
        retention_days=3650,
        authorization_ref="AUTH-INFO-SOURCES-fed-press-2026-12",
        attested_by="operator",
        attested_at="2026-12-07",
    ),
    "gdelt_sim": dict(
        source_id="gdelt_sim",
        allowed=True,
        data_categories=("INTERNATIONAL",),
        min_interval_seconds=5,
        storage_allowed=True,
        research_use_allowed=True,
        llm_transmission_allowed=False,   # license check + grant still pending
        retention_days=3650,
        authorization_ref="AUTH-INFO-SOURCES-gdelt-sim-PENDING",
        attested_by="operator",
        attested_at="2026-12-07",
    ),
}


def build_slice_activation(source_id: str) -> InfoSourceActivation:
    try:
        return InfoSourceActivation(**_PRESETS[source_id])
    except KeyError:
        raise ValueError(
            f"ACTIVATION_UNKNOWN:{source_id} — the slice registry only "
            f"attests {sorted(_PRESETS)}") from None
