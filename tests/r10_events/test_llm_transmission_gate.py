"""LLM transmission dual gate: the event's boolean declaration is only a
necessary condition — permission = attested source activation + attested
runtime scope, checked together (T0-R1 P1-F)."""

from __future__ import annotations

from trading_lab.data.events_r10 import EventCategory, llm_transmission_verdict

FED_SCOPE_SOURCES = frozenset({"fed_press"})
FED_SCOPE_CATEGORIES = frozenset({"MONETARY", "MACRO"})


def _verdict(event, activation):
    return llm_transmission_verdict(
        event, activation,
        scope_sources=FED_SCOPE_SOURCES,
        scope_categories=FED_SCOPE_CATEGORIES,
    )


class TestTransmissionGate:
    def test_all_layers_allowed_passes(self, event_factory, activation_factory):
        verdict = _verdict(event_factory(), activation_factory())
        assert verdict.allowed is True
        assert verdict.reasons == ()

    def test_event_declaration_false_blocks_even_with_full_scope(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(llm_transmission_allowed=False),
            activation_factory(),
        )
        assert verdict.allowed is False
        assert "EVENT_DECLARATION_FALSE" in verdict.reasons

    def test_source_activation_llm_false_blocks(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(),
            activation_factory(llm_transmission_allowed=False),
        )
        assert verdict.allowed is False
        assert "SOURCE_LLM_NOT_ALLOWED" in verdict.reasons

    def test_source_outside_attested_scope_blocks(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(source_id="gdelt"),
            activation_factory(source_id="gdelt"),
        )
        assert verdict.allowed is False
        assert "SOURCE_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons

    def test_category_outside_attested_scope_blocks(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(category=EventCategory.CORPORATE),
            activation_factory(data_categories=("CORPORATE",)),
        )
        assert verdict.allowed is False
        assert "CATEGORY_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons

    def test_research_use_not_allowed_blocks(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(),
            activation_factory(research_use_allowed=False),
        )
        assert verdict.allowed is False
        assert "SOURCE_RESEARCH_USE_NOT_ALLOWED" in verdict.reasons

    def test_verdict_collects_multiple_reasons(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(llm_transmission_allowed=False, source_id="gdelt"),
            activation_factory(source_id="gdelt", llm_transmission_allowed=False),
        )
        assert verdict.allowed is False
        assert set(verdict.reasons) >= {
            "EVENT_DECLARATION_FALSE",
            "SOURCE_LLM_NOT_ALLOWED",
            "SOURCE_OUTSIDE_ATTESTED_SCOPE",
        }
