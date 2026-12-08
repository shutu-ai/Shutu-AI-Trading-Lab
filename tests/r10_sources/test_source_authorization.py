"""Structured source authorization records (directive §2: 真实信息源授权
记录必须绑定来源、接口、类别、期限及用途，不得仅以非空字符串作为授权).

A bare non-empty string is no longer an authorization: the executor binds
a structured record (source, interface host+path, category, term window,
purpose, day cap) and re-validates it on EVERY fetch.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.info_gateway.source_authorization import (
    SourceAuthorization,
    parse_source_authorization,
)

BASE = dt.datetime(2026, 12, 8, 15, 0, tzinfo=dt.timezone.utc)

FULL = {
    "source_id": "fed_press",
    "interface_host": "www.federalreserve.gov",
    "interface_path_prefix": "/feeds/",
    "category": "public_press",
    "purpose": "personal local read-only research",
    "valid_from": "2026-12-07T00:00:00Z",
    "valid_until": "2027-03-07T00:00:00Z",
    "daily_cap": 400,
}


def _payload(**overrides):
    doc = dict(FULL)
    for key, value in overrides.items():
        if value is _DELETE:
            doc.pop(key, None)
        else:
            doc[key] = value
    return doc


class _DELETE:
    """Sentinel: remove the key entirely."""


# ---- parse: every binding is required ----

@pytest.mark.parametrize("missing", [
    "source_id", "interface_host", "interface_path_prefix", "category",
    "purpose", "valid_from", "valid_until", "daily_cap",
])
def test_parse_refuses_missing_binding(missing) -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE") as exc:
        parse_source_authorization(_payload(**{missing: _DELETE}))
    assert missing in str(exc.value)


def test_parse_refuses_empty_binding() -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE"):
        parse_source_authorization(_payload(purpose="   "))


def test_parse_refuses_bad_cap_and_revoked() -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE"):
        parse_source_authorization(_payload(daily_cap=0))
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE"):
        parse_source_authorization(_payload(daily_cap="400"))
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE"):
        parse_source_authorization(_payload(revoked="no"))


def test_parse_normalizes_offset_to_utc() -> None:
    auth = parse_source_authorization(_payload(
        valid_from="2026-12-07T00:00:00-05:00"))
    assert auth.valid_from.utcoffset() == dt.timedelta(0)
    assert auth.valid_from.hour == 5   # -05:00 offset normalized to UTC


def test_parse_refuses_naive_timestamp() -> None:
    with pytest.raises(Exception, match="SOURCE_AUTH_INCOMPLETE"):
        parse_source_authorization(_payload(valid_from="2026-12-07T00:00:00"))


def test_parse_roundtrip() -> None:
    auth = parse_source_authorization(FULL)
    assert auth.source_id == "fed_press"
    assert auth.interface_host == "www.federalreserve.gov"
    assert auth.interface_path_prefix == "/feeds/"
    assert auth.daily_cap == 400
    assert auth.revoked is False
    assert isinstance(auth, SourceAuthorization)
    with pytest.raises((AttributeError, TypeError)):
        auth.revoked = True   # frozen


# ---- validate: window + revocation, UTC-anchored ----

def test_validate_window_and_revocation() -> None:
    auth = parse_source_authorization(FULL)   # 2026-12-07 .. 2027-03-07
    early = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    with pytest.raises(Exception, match="SOURCE_AUTH_NOT_YET_VALID"):
        auth.validate(early)
    late = dt.datetime(2027, 3, 8, tzinfo=dt.timezone.utc)
    with pytest.raises(Exception, match="SOURCE_AUTH_EXPIRED"):
        auth.validate(late)
    auth.validate(BASE)   # inside: ok
    revoked = parse_source_authorization(_payload(revoked=True))
    with pytest.raises(Exception, match="SOURCE_AUTH_REVOKED"):
        revoked.validate(BASE)


def test_validate_refuses_naive_clock() -> None:
    auth = parse_source_authorization(FULL)
    with pytest.raises(Exception, match="NAIVE_CLOCK"):
        auth.validate(dt.datetime(2026, 12, 8, 15, 0))
