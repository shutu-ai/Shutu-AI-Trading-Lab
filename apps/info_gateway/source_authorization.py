"""Structured source authorization records.

Directive §2: 真实信息源授权记录必须绑定来源、接口、类别、期限及用途，
不得仅以非空字符串作为授权 — a real information-source authorization
record MUST bind source, interface (host + path), category, term window
and purpose; a bare non-empty string is never an authorization.

The parser is strict and fail-closed: every binding must be present and
well-typed; timestamps must carry an explicit UTC offset (normalized to
UTC); the day cap must be a positive integer; ``revoked`` must be a real
boolean. :meth:`SourceAuthorization.validate` re-checks the window and
revocation on EVERY fetch (executor-side continuous validation).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = ["SourceAuthorization", "parse_source_authorization"]


@dataclass(frozen=True)
class SourceAuthorization:
    """One source's authorization facts, bound to its wire interface."""

    source_id: str
    interface_host: str
    interface_path_prefix: str
    category: str
    purpose: str
    valid_from: dt.datetime
    valid_until: dt.datetime
    daily_cap: int
    revoked: bool = False

    def validate(self, now: dt.datetime) -> None:
        if now.tzinfo is None:
            raise ValueError(
                "NAIVE_CLOCK: source authorization validation requires a "
                "timezone-aware clock")
        if now < self.valid_from:
            raise ValueError(
                f"SOURCE_AUTH_NOT_YET_VALID: {self.source_id} authorization "
                f"valid from {self.valid_from.isoformat()} "
                f"(now {now.isoformat()})")
        if now > self.valid_until:
            raise ValueError(
                f"SOURCE_AUTH_EXPIRED: {self.source_id} authorization "
                f"expired {self.valid_until.isoformat()} "
                f"(now {now.isoformat()})")
        if self.revoked:
            raise ValueError(
                f"SOURCE_AUTH_REVOKED: {self.source_id} authorization is "
                "marked revoked — refusing")


def parse_source_authorization(payload: Mapping[str, Any]) -> SourceAuthorization:
    """Strictly parse an authorization record; any missing, empty or
    mistyped binding refuses with ``SOURCE_AUTH_INCOMPLETE`` naming the
    field (fail-closed — the record is never guessed into validity)."""
    missing = _missing_bindings(payload)
    if missing:
        raise ValueError(
            f"SOURCE_AUTH_INCOMPLETE: authorization record missing/invalid "
            f"binding(s): {', '.join(missing)}")

    valid_from = _parse_utc(payload["valid_from"], "valid_from")
    valid_until = _parse_utc(payload["valid_until"], "valid_until")
    if valid_until <= valid_from:
        raise ValueError(
            "SOURCE_AUTH_INCOMPLETE: valid_until must be after valid_from")
    revoked = payload["revoked"] if "revoked" in payload else False
    return SourceAuthorization(
        source_id=str(payload["source_id"]).strip(),
        interface_host=str(payload["interface_host"]).strip().lower(),
        interface_path_prefix=str(payload["interface_path_prefix"]).strip(),
        category=str(payload["category"]).strip(),
        purpose=str(payload["purpose"]).strip(),
        valid_from=valid_from,
        valid_until=valid_until,
        daily_cap=int(payload["daily_cap"]),
        revoked=bool(revoked),
    )


_REQUIRED_STR = ("source_id", "interface_host", "interface_path_prefix",
                 "category", "purpose")
_REQUIRED_TS = ("valid_from", "valid_until")


def _missing_bindings(payload: Mapping[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in _REQUIRED_STR:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            missing.append(field)
    for field in _REQUIRED_TS:
        value = payload.get(field)
        if not isinstance(value, str) or _parse_utc(value, field) is None:
            missing.append(field)
    cap = payload.get("daily_cap")
    if not isinstance(cap, int) or isinstance(cap, bool) or cap <= 0:
        missing.append("daily_cap")
    if "revoked" in payload and not isinstance(payload["revoked"], bool):
        missing.append("revoked")
    return missing


def _parse_utc(raw: str, field: str) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(dt.timezone.utc)
