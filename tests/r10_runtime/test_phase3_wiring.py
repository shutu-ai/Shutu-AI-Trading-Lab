"""Round-3 wiring-walk evidence (directive §2 blockers → implementing
artifact + pinning test + honest status) and the GUARD retirement sweep.

The round-1 GUARD-ONLY placeholder (``AlpacaStreamTransport``) is
RETIRED: the real factory + adapter own the gates now. Its two behavior
guarantees (refuse without authorization; SDK lock before anything)
migrated to the new seam in round-2/3 tests — this file pins the
retirement itself.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_guard_placeholder_retired() -> None:
    """The GUARD-ONLY transport is a loud tombstone: stale imports get an
    explanatory refusal, and the real seam owns the gates (architecture
    rule 4 — one responsibility, one formal implementation)."""
    import apps.market_gateway.stream_transport as st

    from apps.market_gateway.collection_session import BlockedEnv

    with pytest.raises(BlockedEnv, match="GUARD_RETIRED"):
        st.AlpacaStreamTransport(authorization_record=None)
    # the migrated behavior guarantees live in the new seam:
    from apps.market_gateway.alpaca_real_factory import real_sdk_stream_factory
    from apps.market_gateway.alpaca_stream_adapter import (
        AdapterRefused,
    )
    # (1) refuse without credentials — factory-level
    import os
    saved = {k: os.environ.pop(k, None)
             for k in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")}
    try:
        with pytest.raises(AdapterRefused, match="CREDENTIALS_MISSING"):
            real_sdk_stream_factory()
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value
    # (2) SDK lock before anything — adapter-level (round-2 test pins it)
    source = Path(st.__file__).read_text(encoding="utf-8")
    assert "GUARD-ONLY this round" not in source


def test_phase3_wiring_evidence_exists_with_blocker_map() -> None:
    """The wiring-walk demo generates evidence mapping every directive §2
    blocker to its artifact + test + honest status."""
    candidates = list((REPO / "artifacts" / "evidence" / "r10" / "phase3")
                       .glob("R10_ROUND3_REAL_RUNTIME_WIRING_evidence_*.md"))
    assert candidates, "run scripts/run_r10_phase3_wiring_demo.py first"
    text = candidates[-1].read_text(encoding="utf-8")
    for blocker in (
            "实际SDK运行循环及异步回调",
            "真实订阅回执及迟到分钟Bar更新",
            "授权valid_from、valid_until及撤销的持续校验",
            "429计数在启动、重连及运行期间持续有效",
            "REST与WebSocket各自遵守对应停止条件",
            "真实信息源授权记录绑定",
            "每个真实网络请求均经过主机、路径、频率及预算门",
            "独立进程运行、退出及恢复"):
        assert blocker in text, f"blocker row missing: {blocker}"
    # honest statuses only — the real connection is operator-gated
    assert "DEV_READY" in text
    assert "BLOCKED_ENV" in text
