"""Session-aware stream data-health classification (D2, 2026-12-09).

The defect: a channel sitting in SUBSCRIBED while delivering zero bars
was invisible in-process — the 12-09 open passed with zero frames and
the heartbeat still said SUBSCRIBED. These tests pin the declared
thresholds (declared before execution, per the stage-gate rules):

- outside a session window (PRE_OPEN/CLOSED/NO_SESSION) → EXPECTED_QUIET
  (a quiet subscription is not an outage);
- in-session beyond the open grace with ZERO bars → NO_BARS_SINCE_OPEN,
  and the detail separates NO_FRAMES (transport/vendor problem) from
  FRAMES_NO_BARS (admission/parse problem — the exact D2 signature);
- in-session with frames gone mute > staleness window → STALE_NO_FRAMES;
- otherwise HEALTHY. Connection/subscribed state alone is NEVER a
  health claim.
"""

from __future__ import annotations

import datetime as dt

from apps.market_gateway.stream_health import classify_stream_health

UTC = dt.timezone.utc
OPEN = dt.datetime(2026, 12, 9, 14, 30, 0, tzinfo=UTC)


def _classify(**kw):
    base = dict(
        transport_state="SUBSCRIBED",
        session_phase="IN_SESSION",
        session_open_utc=OPEN,
        now=OPEN + dt.timedelta(minutes=10),
        last_frame_at=None,
        frames_received=0,
        bars_ingested=0,
    )
    base.update(kw)
    return classify_stream_health(**base)


def test_outside_session_is_expected_quiet_not_an_outage() -> None:
    verdict = _classify(session_phase="PRE_OPEN")
    assert verdict.label == "EXPECTED_QUIET"
    assert "PRE_OPEN" in verdict.detail


def test_non_subscribed_state_is_not_a_health_claim() -> None:
    verdict = _classify(transport_state="RECONNECTING")
    assert verdict.label == "NOT_SUBSCRIBED"


def test_zero_frames_beyond_open_grace_is_loud() -> None:
    """The exact 12-09 D2 signature: subscribed, in-session, open+10min,
    nothing ever delivered."""
    verdict = _classify(
        now=OPEN + dt.timedelta(minutes=10),
        last_frame_at=None, frames_received=0, bars_ingested=0)
    assert verdict.label == "NO_BARS_SINCE_OPEN"
    assert "NO_FRAMES" in verdict.detail


def test_frames_but_zero_bars_beyond_grace_names_the_parse_layer() -> None:
    """Frames arrive but no bar survives admission — the parse/acceptance
    layer is eating them (the D2 root cause's fingerprint)."""
    verdict = _classify(
        last_frame_at=OPEN + dt.timedelta(minutes=9, seconds=30),
        frames_received=42, bars_ingested=0,
        now=OPEN + dt.timedelta(minutes=10))
    assert verdict.label == "NO_BARS_SINCE_OPEN"
    assert "FRAMES_NO_BARS" in verdict.detail
    assert "42" in verdict.detail


def test_within_open_grace_with_no_bars_is_still_healthy() -> None:
    """The first closed minute cannot exist before open+~60s; the grace
    window must not cry outage during normal session startup."""
    verdict = _classify(
        now=OPEN + dt.timedelta(minutes=2),
        last_frame_at=None, frames_received=0, bars_ingested=0)
    assert verdict.label == "HEALTHY"


def test_mid_session_frame_silence_beyond_staleness_is_loud() -> None:
    verdict = _classify(
        last_frame_at=OPEN + dt.timedelta(minutes=8, seconds=10),
        frames_received=30, bars_ingested=8,
        now=OPEN + dt.timedelta(minutes=10))   # 110 s since last frame
    assert verdict.label == "STALE_NO_FRAMES"


def test_bars_flow_is_healthy() -> None:
    verdict = _classify(
        last_frame_at=OPEN + dt.timedelta(minutes=9, seconds=50),
        frames_received=30, bars_ingested=10,
        now=OPEN + dt.timedelta(minutes=10))
    assert verdict.label == "HEALTHY"


def test_no_session_open_cannot_mask_the_silence() -> None:
    """A calendar-less path cannot judge the grace window — it must NOT
    downgrade a zero-bar in-session silence to HEALTHY: the loud verdict
    stands (only the staleness rule is unavailable)."""
    verdict = _classify(
        session_open_utc=None,
        last_frame_at=None, frames_received=0, bars_ingested=0)
    assert verdict.label == "NO_BARS_SINCE_OPEN"
    assert "NO_FRAMES" in verdict.detail
