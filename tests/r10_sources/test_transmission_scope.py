"""Field-level LLM transmission scopes (2026-12-09 directive §6 + user
ruling): GDELT metadata and SEC structured metrics enter the real
analysis; unscoped sources stay local-only; a scope's unlisted fields
can never leak into licensed text."""

from __future__ import annotations

import json

from apps.info_gateway.transmission_scope import (
    allowed_fields,
    transmittable_text,
)


def test_gdelt_scope_is_metadata_only() -> None:
    scope = allowed_fields("gdelt_doc")
    assert scope is not None
    assert {"title", "SOURCEDOMAIN", "SOURCEURL", "DATEADDED"} <= scope
    assert "body" not in scope and "article" not in scope


def test_fed_scope_keeps_press_text() -> None:
    scope = allowed_fields("fed_press")
    assert {"title", "description"} <= scope


def test_unscoped_source_is_local_only() -> None:
    assert allowed_fields("bls_bd") is None
    assert transmittable_text("bls_bd", {"title": "CPI report"}) == ""


def test_transmittable_text_never_leaks_unlisted_fields() -> None:
    item = {
        "title": "Trade talks resume",
        "SOURCEURL": "https://example.com/a",
        "SOURCEDOMAIN": "example.com",
        "DATEADDED": "20261209T143000Z",
        "body": "SECRET ARTICLE TEXT",       # never fetched, never sent
        "internal_note": "do not transmit",
    }
    text = transmittable_text("gdelt_doc", item)
    assert "Trade talks resume" in text
    assert "example.com" in text
    assert "SECRET ARTICLE TEXT" not in text
    assert "do not transmit" not in text


def test_sec_metrics_are_transmissible() -> None:
    scope = allowed_fields("edgar_xbrl")
    assert {"entity", "metrics"} <= scope
    text = transmittable_text("edgar_xbrl", {
        "entity": "NVIDIA CORP",
        "metrics": json.dumps({"revenue": 215938000000.0}),
        "filing_body": "LONG FILING TEXT",
    })
    assert "NVIDIA CORP" in text
    assert "LONG FILING TEXT" not in text
