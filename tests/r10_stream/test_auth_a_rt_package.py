"""AUTH-A-RT Batch 1 package integrity: the submission-ready draft must
state the ACTUAL gate-enforced dev root, reference the delivered
offline gate evidence, pin the SDK lock, declare the same REST daily
cap the code enforces, mark console-visible fields honestly, and keep
the Batch-1 scope + stop conditions verbatim.
"""

from __future__ import annotations

from pathlib import Path

from apps.market_gateway.minute_backfill import AUTH_A_RT_DAILY_REST_CAP
from apps.market_gateway.stream_sdk_lock import SDK_LOCK_VERSION

REPO = Path(__file__).resolve().parents[2]
DRAFT = REPO / "docs" / "auth" / "AUTH-A-RT_application_draft_2026-12-07.md"
INFO_SOURCES = REPO / "docs" / "auth" / "AUTH-INFO-SOURCES_batch1_draft_2026-12-07.md"


def test_draft_states_actual_gate_enforced_state_root() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "artifacts/r10_state" in text, (
        "draft must name the ACTUAL dev-tree state root the gate enforces")
    assert "C:\\shutu\\state_r10_dev" in text and "PRODUCTION_ROOT_FORBIDDEN" in text, (
        "draft must record the §3 unification: the T0-era C:\\shutu path is "
        "refused by the gate — the gate was NOT relaxed to accept it")


def test_draft_references_delivered_offline_gate_evidence() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "REALTIME_STREAM_OFFLINE_GATE_evidence_2026-12-08.md" in text
    evidence = (REPO / "artifacts" / "evidence" / "r10" / "phase2"
                / "REALTIME_STREAM_OFFLINE_GATE_evidence_2026-12-08.md")
    assert evidence.exists(), "referenced gate evidence must exist"
    assert "A1" in text and "A4" in text


def test_draft_pins_sdk_lock() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert f"alpaca-py=={SDK_LOCK_VERSION}" in text
    assert SDK_LOCK_VERSION == "0.45.0"


def test_draft_declares_enforced_daily_rest_cap() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert str(AUTH_A_RT_DAILY_REST_CAP) in text, (
        "draft must declare the daily REST cap equal to the enforced constant")
    assert "AUTH_A_RT_DAILY_REST_CAP" in text


def test_draft_marks_account_owner_fields() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "NEEDS_ACCOUNT_OWNER" in text
    # the console-visible facts no offline run can verify
    for field in ("IEX plan", "key pair"):
        assert field in text


def test_draft_scope_and_stop_conditions_intact() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "SPY/QQQ" in text
    assert "IEX" in text
    assert "不申请 SIP" in text
    assert "90 天" in text
    assert "连续 3 次 401/403/406/407" in text


def test_package_marked_submission_ready() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "READY_FOR_SUBMISSION" in text, (
        "A1-A4 offline gates are green — the package must now carry the "
        "submission-ready marker (sign-off still belongs to the user)")
    assert "PENDING_PRECONDITIONS" not in text


def test_info_sources_draft_state_root_unified() -> None:
    text = INFO_SOURCES.read_text(encoding="utf-8")
    assert "state_r10_dev" in text  # the isolation-root NAME stays
    assert "artifacts/r10_state" in text


# ---- Round 2 directive §4: grant parameters ----

def test_draft_pins_round2_grant_parameters() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "1个 WebSocket 连接" in text or "1 个 WebSocket 连接" in text
    assert "90 天" in text
    # retention proposal: 90 days, never exceeding the actual license
    assert "90 天" in text and "不得超出实际许可" in text
    assert "免费计划" in text
    assert "个人只读研究" in text


def test_draft_keys_are_not_connection_quota() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "不等于" in text and "独立连接额度" in text, (
        "the draft must state that different API keys do not grant "
        "independent connection quota")


def test_draft_short_window_acceptance_gated_on_signature() -> None:
    text = DRAFT.read_text(encoding="utf-8")
    assert "短窗口" in text and ("签署" in text or "签批" in text), (
        "short-window real-connection acceptance may start only after the "
        "signed application")
