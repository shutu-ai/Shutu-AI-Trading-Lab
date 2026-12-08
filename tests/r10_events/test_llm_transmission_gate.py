"""LLM transmission dual gate (T0-R2 P0-B hardened): the event's boolean
declaration is only a necessary condition — permission = attested source
activation + attested runtime scope, checked together. The activation must
attest THIS event's source (identity), the event's category must be inside
the activation's declared categories, and the (source, category) PAIR must
be inside the attested runtime scope."""

from __future__ import annotations

from trading_lab.data.events_r10 import EventCategory, llm_transmission_verdict

# attested runtime scope is a set of allowed (source_id, category) PAIRS
FED_SCOPE = frozenset({("fed_press", "MONETARY"), ("fed_press", "MACRO")})


def _verdict(event, activation):
    return llm_transmission_verdict(event, activation, scope=FED_SCOPE)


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
            activation_factory(source_id="gdelt",
                               data_categories=("INTERNATIONAL",)),
        )
        assert verdict.allowed is False
        assert "PAIR_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons

    def test_category_outside_attested_scope_blocks(self, event_factory, activation_factory):
        verdict = _verdict(
            event_factory(category=EventCategory.CORPORATE),
            activation_factory(data_categories=("CORPORATE",)),
        )
        assert verdict.allowed is False
        assert "PAIR_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons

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
        assert "EVENT_DECLARATION_FALSE" in verdict.reasons
        assert "SOURCE_LLM_NOT_ALLOWED" in verdict.reasons
        assert "PAIR_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons


class TestP0BCounterExamples:
    def test_activation_for_wrong_source_fails_closed(self, event_factory, activation_factory):
        """The wrong authorization object never passes: the activation
        attests a different source than the event carries."""
        verdict = _verdict(
            event_factory(),                                  # fed_press event
            activation_factory(source_id="some_other_source",
                               data_categories=("MONETARY",)),
        )
        assert verdict.allowed is False
        assert "ACTIVATION_SOURCE_MISMATCH" in verdict.reasons

    def test_category_not_in_activation_data_categories_blocks(self, event_factory, activation_factory):
        """An activation only authorizes the categories it declares."""
        verdict = _verdict(
            event_factory(),                                  # MONETARY event
            activation_factory(data_categories=("MACRO",)),   # MONETARY not declared
        )
        assert verdict.allowed is False
        assert "CATEGORY_NOT_IN_SOURCE_ACTIVATION" in verdict.reasons

    def test_pair_outside_scope_blocks_even_when_parts_exist(self, event_factory, activation_factory):
        """Scope is (source, category) PAIRS: a source allowed for one
        category does not transfer to another category."""
        narrow_scope = frozenset({("fed_press", "MACRO")})   # MONETARY pair absent
        verdict = llm_transmission_verdict(
            event_factory(), activation_factory(), scope=narrow_scope)
        assert verdict.allowed is False
        assert "PAIR_OUTSIDE_ATTESTED_SCOPE" in verdict.reasons

    def test_event_cannot_self_authorize(self, event_factory, activation_factory):
        """The event declaration alone never produces permission: every
        attested layer denies, so a True declaration changes nothing."""
        verdict = _verdict(
            event_factory(llm_transmission_allowed=True),
            activation_factory(llm_transmission_allowed=False,
                               research_use_allowed=False),
        )
        assert verdict.allowed is False
        assert "SOURCE_LLM_NOT_ALLOWED" in verdict.reasons
        assert "SOURCE_RESEARCH_USE_NOT_ALLOWED" in verdict.reasons
