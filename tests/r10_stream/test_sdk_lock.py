"""A2 SDK lock: alpaca-py pinned at 0.45.0, verified fail-closed.

The lock check must work WITHOUT importing the SDK (importlib.metadata
only), so it can gate a live connection before the SDK is ever loaded.
"""

import importlib.metadata

import pytest

from apps.market_gateway.stream_sdk_lock import (
    SDK_LOCK_VERSION,
    SDKLockError,
    verify_sdk_lock,
)


def test_lock_version_is_0_45_0() -> None:
    assert SDK_LOCK_VERSION == "0.45.0"


def test_verify_returns_installed_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        importlib.metadata, "version", lambda _name: "0.45.0"
    )
    assert verify_sdk_lock() == "0.45.0"


def test_wrong_version_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        importlib.metadata, "version", lambda _name: "0.46.0"
    )
    with pytest.raises(SDKLockError, match="SDK_LOCK_VIOLATION"):
        verify_sdk_lock()


def test_absent_sdk_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError("alpaca-py")

    monkeypatch.setattr(importlib.metadata, "version", _boom)
    with pytest.raises(SDKLockError, match="SDK_LOCK_VIOLATION"):
        verify_sdk_lock()
