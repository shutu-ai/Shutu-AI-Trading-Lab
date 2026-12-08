"""A2 SDK lock (T0 D1): alpaca-py is pinned at exactly 0.45.0.

The phase's only approved new runtime dependency. The lock check uses
``importlib.metadata`` only — never an SDK import — so a live connection
can be gated before the SDK is loaded, and the check itself works in
offline/CI environments regardless of SDK internals. Fail-closed: a
missing distribution or any other version raises ``SDKLockError`` —
an unverifiable SDK is a refused SDK, never an assumed one.
"""

from __future__ import annotations

import importlib.metadata

__all__ = ["SDK_LOCK_VERSION", "SDKLockError", "verify_sdk_lock"]

SDK_LOCK_VERSION = "0.45.0"
_SDK_DISTRIBUTION = "alpaca-py"


class SDKLockError(RuntimeError):
    """The installed alpaca-py does not satisfy the locked version."""


def verify_sdk_lock() -> str:
    """Return the installed alpaca-py version, refusing anything but the
    locked one. Import-surface only: no vendor module is imported here."""
    try:
        installed = importlib.metadata.version(_SDK_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError as exc:
        raise SDKLockError(
            f"SDK_LOCK_VIOLATION: {_SDK_DISTRIBUTION} is not installed — "
            f"the locked SDK ({SDK_LOCK_VERSION}) is required, absence is "
            "never assumed present") from exc
    if installed != SDK_LOCK_VERSION:
        raise SDKLockError(
            f"SDK_LOCK_VIOLATION: installed {_SDK_DISTRIBUTION}=={installed} "
            f"violates the locked version {SDK_LOCK_VERSION}")
    return installed
