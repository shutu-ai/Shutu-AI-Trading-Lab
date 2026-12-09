"""Field-level LLM transmission scopes (2026-12-09 directive §6 + user
ruling: GDELT real-event metadata and SEC structured financial metrics
enter the real DeepSeek analysis — with PER-FIELD limits).

- ``fed_press``: title/description/link (public domain press text) ✓
- ``gdelt_doc``: METADATA ONLY — title, source domain, URL, seen-date;
  the publisher's article body is never fetched and never transmitted
- ``edgar_xbrl``: structured us-GAAP numbers + entity names (SEC public
  structured facts); filing bodies excluded
- everything else: no transmission scope → local-analysis only

An event whose source has a scope may transmit ONLY the listed fields;
the analyzer's prompt builder must consume scopes, never raw payloads.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["TRANSMISSION_SCOPES", "allowed_fields", "transmittable_text"]

# field-level transmission manifests (2026-12-09 directive §6 + operator
# ruling: GDELT metadata and SEC structured facts join Fed-only scope)
TRANSMISSION_SCOPES: dict[str, frozenset[str]] = {
    "fed_press": frozenset({
        "title", "description", "link", "pubDate",
        "source_id", "category", "credibility", "published_at_utc",
        "license_scope", "entities_assets", "entities_countries",
    }),
    "gdelt_doc": frozenset({
        # METADATA ONLY — the publisher's article body is never fetched,
        # so it can never be transmitted either. BOTH casings carried:
        # the real wire items are GDELT's raw uppercase keys (TITLE/
        # SOURCEURL/SOURCEDOMAIN/DATEADDED), the event objects are
        # lowercase — found live 2026-12-09 §6: the lowercase-only
        # manifest transmitted empty text for every real GDELT item.
        "title", "TITLE", "SOURCEURL", "SOURCEDOMAIN", "DATEADDED",
        "source_id", "category", "credibility", "published_at_utc",
        "license_scope",
    }),
    "edgar_xbrl": frozenset({
        # structured numbers + entity names only (SEC public XBRL facts)
        "entity", "metrics", "fiscal_period",
    }),
}


def allowed_fields(source_id: str) -> frozenset[str] | None:
    """The transmissible field manifest for a source, or None when the
    source has no LLM transmission scope (local analysis only)."""
    return TRANSMISSION_SCOPES.get(source_id)


def transmittable_text(source_id: str, item: Mapping[str, Any]) -> str:
    """The licensed text for one source item: ONLY the scope's string
    fields, joined — an unscoped field's content can never leak in."""
    scope = allowed_fields(source_id)
    if scope is None:
        return ""
    parts = []
    for field in sorted(scope):
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return " — ".join(parts)
