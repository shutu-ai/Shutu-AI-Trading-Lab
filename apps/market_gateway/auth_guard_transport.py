"""Continuous authorization validation during a live stream session.

Directive §2: ``valid_from`` / ``valid_until`` and revocation are
re-checked DURING the run, not only at construction — a grant that
expires or is revoked mid-session must stop the stream fail-closed.

The guard wraps any ``StreamTransport``: every ``poll()`` and
``subscribe()`` first re-validates the ``AdapterAuthorization`` when the
injected clock says the revalidation cadence elapsed, then delegates. The
resulting ``AdapterRefused`` (``AUTH_EXPIRED`` / ``AUTH_REVOKED`` /
``AUTH_NOT_YET_VALID`` / ``NAIVE_CLOCK``) propagates to the session layer,
whose terminal-reason classification stops the stream without burning the
reconnect budget on a grant that cannot recover.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
)

__all__ = ["AuthorizationGuardTransport"]


class AuthorizationGuardTransport:
    """A StreamTransport wrapper re-validating authorization on cadence."""

    def __init__(self, inner: Any, authorization: AdapterAuthorization, *,
                 revalidate_every: dt.timedelta = dt.timedelta(seconds=30),
                 clock: Callable[[], dt.datetime] | None = None) -> None:
        self._inner = inner
        self._authorization = authorization
        self._revalidate_every = revalidate_every
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._last_check: dt.datetime | None = None

    def subscribe(self, symbols: tuple[str, ...], feed: str) -> None:
        self._validate()
        self._inner.subscribe(symbols, feed)

    def poll(self) -> Any | None:
        self._validate()
        return self._inner.poll()

    def close(self) -> None:
        self._inner.close()

    # -- internals ---------------------------------------------------------------

    def _validate(self) -> None:
        now = self._clock()
        if now.tzinfo is None:
            raise AdapterRefused(
                "NAIVE_CLOCK",
                "guard clock must be timezone-aware (UTC-anchored)")
        if self._last_check is None or \
                (now - self._last_check) >= self._revalidate_every:
            self._authorization.validate(now)
            self._last_check = now
