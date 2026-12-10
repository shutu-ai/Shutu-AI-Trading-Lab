"""Bounded decision-asof derivation (readiness-gate §3, Task 1).

The AUTH-C wrapper must make a catch-up decision with the information
frame of the TARGET session, never the wall clock of the (possibly much
later) firing. ``scripts/next_trading_day.py`` therefore derives, per
requested session, the earliest instant at which that session's decision
could legally be made:

    decision_asof(session) = max(
        max(prev-bar ts_available_utc),      # information_available_at
        ET-midnight of the session,          # session resolution floor
    )

Availability instants are the SNAPSHOT's recorded ``ts_available_utc``
values (PIT_ASSUMED_NEXT_OPEN) — never re-derived from the calendar.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

_SPEC = importlib.util.spec_from_file_location(
    "next_trading_day", REPO / "scripts" / "next_trading_day.py")
assert _SPEC is not None and _SPEC.loader is not None
ntd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ntd)


def _calendar(tmp_path: Path, *, valid_from: str, valid_until: str,
              holidays: tuple[str, ...] = ()) -> Path:
    path = tmp_path / "calendar.yaml"
    lines = [
        "version: test-supply-v1",
        f'valid_from: "{valid_from}"',
        f'valid_until: "{valid_until}"',
        "holidays: []" if not holidays else "holidays:",
        *[f'  - "{d}"' for d in holidays],
        "half_days: []",
        'license_note: "LICENSE_UNVERIFIED — test supply, never operational"',
        "source_refs:",
        '  - "https://example.invalid/test-calendar-source"',
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _snapshot(tmp_path: Path, *, window_end: str,
              bars: list[dict]) -> Path:
    """A minimal merged snapshot: manifest + one symbol's bars.jsonl."""
    snap = tmp_path / "merged"
    (snap / "SPY").mkdir(parents=True)
    (snap / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2026-12-01", "end": window_end},
    }), encoding="utf-8")
    (snap / "SPY" / "bars.jsonl").write_text(
        "".join(json.dumps(b) + "\n" for b in bars), encoding="utf-8")
    return snap


def _bar(ts_event: str, ts_available: str) -> dict:
    return {"asset_id": "SPY", "ts_event_utc": ts_event,
            "ts_available_utc": ts_available, "interval": "1Day",
            "open": "1", "high": "1", "low": "1", "close": "1",
            "volume": "1", "source": "test", "adjustment": "RAW",
            "quality": "PIT_ASSUMED_NEXT_OPEN"}


def _run(tmp_path: Path, snap: Path, cal: Path, *extra: str):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = ntd.main(["--snapshot-dir", str(snap),
                       "--calendar-config", str(cal), *extra])
    return rc, json.loads(buf.getvalue())


def test_est_session_bounded_asof_uses_prev_bar_availability(tmp_path):
    """EST December: the 12-02 close became available at the 12-03 open
    (14:30Z) — the bounded decision instant is exactly that availability
    instant, not the wall clock and not ET midnight."""
    snap = _snapshot(tmp_path, window_end="2026-12-02", bars=[
        _bar("2026-12-01T21:00:00Z", "2026-12-02T14:30:00Z"),
        _bar("2026-12-02T21:00:00Z", "2026-12-03T14:30:00Z"),
    ])
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31", holidays=("2026-12-25",))
    rc, out = _run(tmp_path, snap, cal, "--session", "2026-12-03")
    assert rc == 0
    assert out["target_session"] == "2026-12-03"
    assert out["decision_asof_utc"] == "2026-12-03T14:30:00+00:00"
    assert out["availability_basis"] == "prev_bar_available_at"
    assert out["information_available_at"] == out["decision_asof_utc"]


def test_edt_session_uses_summer_afternoon_availability(tmp_path):
    """EDT June: next session opens 13:30Z — the recorded availability
    instant is used verbatim (never a hardcoded 14:30Z)."""
    snap = tmp_path / "merged"
    (snap / "SPY").mkdir(parents=True)
    (snap / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2026-06-01", "end": "2026-06-01"},
    }), encoding="utf-8")
    (snap / "SPY" / "bars.jsonl").write_text(
        json.dumps(_bar("2026-06-01T20:00:00Z", "2026-06-02T13:30:00Z")) + "\n",
        encoding="utf-8")
    cal = _calendar(tmp_path, valid_from="2026-06-01",
                    valid_until="2026-06-30")
    rc, out = _run(tmp_path, snap, cal, "--session", "2026-06-02")
    assert rc == 0
    assert out["decision_asof_utc"] == "2026-06-02T13:30:00+00:00"
    assert out["availability_basis"] == "prev_bar_available_at"


def test_first_session_falls_back_to_et_midnight(tmp_path):
    """No bar precedes the session: the floor is ET midnight of the
    session itself (the earliest asof whose ET date resolves to it)."""
    snap = _snapshot(tmp_path, window_end="2026-12-03", bars=[
        _bar("2026-12-03T21:00:00Z", "2026-12-04T14:30:00Z"),
    ])
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31", holidays=("2026-12-25",))
    rc, out = _run(tmp_path, snap, cal, "--session", "2026-12-03")
    assert rc == 0
    assert out["decision_asof_utc"] == "2026-12-03T05:00:00+00:00", \
        "EST ET-midnight = 05:00Z"
    assert out["availability_basis"] == "session_et_midnight"


def test_holiday_skipped_and_session_flag_works(tmp_path):
    """Calendar holidays (Thu 12-24 + Fri 12-25) are skipped by the
    default derivation and an explicit --session on the post-holiday
    Monday still resolves with the pre-holiday availability instant."""
    snap = _snapshot(tmp_path, window_end="2026-12-23", bars=[
        _bar("2026-12-23T21:00:00Z", "2026-12-24T14:30:00Z"),
    ])
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31",
                    holidays=("2026-12-24", "2026-12-25"))
    rc, out = _run(tmp_path, snap, cal, "--session", "2026-12-28")
    assert rc == 0
    assert out["target_session"] == "2026-12-28"
    # the holiday-gap availability (12-24T14:30Z) precedes the session's
    # ET-midnight floor (12-28T05:00Z): the floor wins — the asof's ET
    # date must resolve to the session itself
    assert out["decision_asof_utc"] == "2026-12-28T05:00:00+00:00"
    assert out["availability_basis"] == "session_et_midnight"
    # and the default derivation hops the holidays
    rc2, out2 = _run(tmp_path, snap, cal)
    assert rc2 == 0
    assert out2["next_session"] == "2026-12-28"


def test_naive_availability_instant_is_refused():
    """Availability instants must be timezone-aware; naive inputs fail
    closed (a wall-clock string would silently shift the frame)."""
    with pytest.raises(ValueError):
        ntd.bounded_decision_asof(
            [dt.datetime(2026, 12, 3, 14, 30)], dt.date(2026, 12, 4))


def test_default_output_keys_unchanged(tmp_path):
    """Without --session the emitted JSON keeps exactly the original
    contract keys (the wrapper's current consumer is untouched)."""
    snap = _snapshot(tmp_path, window_end="2026-12-02", bars=[
        _bar("2026-12-02T21:00:00Z", "2026-12-03T14:30:00Z"),
    ])
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31", holidays=("2026-12-25",))
    rc, out = _run(tmp_path, snap, cal)
    assert rc == 0
    assert out == {"last_session": "2026-12-02",
                   "next_session": "2026-12-03",
                   "supply_valid_until": "2026-12-31"}


def test_non_trading_session_refused(tmp_path):
    """--session on a calendar holiday refuses (the bounded frame of a
    non-session is meaningless and must not be guessed)."""
    snap = _snapshot(tmp_path, window_end="2026-12-02", bars=[
        _bar("2026-12-02T21:00:00Z", "2026-12-03T14:30:00Z"),
    ])
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31", holidays=("2026-12-25",))
    rc, out = _run(tmp_path, snap, cal, "--session", "2026-12-25")
    assert rc == 1
    assert "error" in out


def test_list_sessions_emits_sorted_event_dates(tmp_path):
    """--list-sessions returns the snapshot's session dates (bar event
    dates, sorted, unique) — the wrapper's catch-up loop iterates this
    list to decide every unprocessed session oldest-first."""
    snap = tmp_path / "merged"
    (snap / "SPY").mkdir(parents=True)
    (snap / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2026-12-01", "end": "2026-12-03"},
    }), encoding="utf-8")
    rows = [
        {"asset_id": "SPY", "ts_event_utc": "2026-12-01T21:00:00Z",
         "ts_available_utc": "2026-12-02T14:30:00Z"},
        {"asset_id": "SPY", "ts_event_utc": "2026-12-02T21:00:00Z",
         "ts_available_utc": "2026-12-03T14:30:00Z"},
        {"asset_id": "SPY", "ts_event_utc": "2026-12-03T21:00:00Z",
         "ts_available_utc": "2026-12-04T14:30:00Z"},
    ]
    (snap / "SPY" / "bars.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    cal = _calendar(tmp_path, valid_from="2026-12-01",
                    valid_until="2026-12-31", holidays=("2026-12-25",))
    rc, out = _run(tmp_path, snap, cal, "--list-sessions")
    assert rc == 0
    assert out["sessions"] == ["2026-12-01", "2026-12-02", "2026-12-03"]


# ---------------------------------------------------------------------------
# --last-session-on-or-before (R11 wave-2 §5): the wrapper's collection-
# range END — the newest calendar trading session whose close+publication
# has passed. Calendar-only: no snapshot manifest is needed.
# ---------------------------------------------------------------------------


def _run_last(tmp_path: Path, cal: Path, *extra: str):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = ntd.main(["--calendar-config", str(cal), *extra])
    return rc, json.loads(buf.getvalue())


def test_last_session_on_or_before_hits_the_day_itself(tmp_path):
    """A trading day resolves to itself."""
    cal = _calendar(tmp_path, valid_from="2026-12-01", valid_until="2026-12-31")
    rc, out = _run_last(tmp_path, cal,
                        "--last-session-on-or-before", "2026-12-04")
    assert rc == 0
    assert out["requested"] == "2026-12-04"
    assert out["session"] == "2026-12-04"   # Friday: itself


def test_last_session_on_or_before_snaps_weekend_back(tmp_path):
    """A Saturday resolves to the previous Friday (the last session whose
    close has published by then)."""
    cal = _calendar(tmp_path, valid_from="2026-12-01", valid_until="2026-12-31")
    rc, out = _run_last(tmp_path, cal,
                        "--last-session-on-or-before", "2026-12-05")
    assert rc == 0
    assert out["session"] == "2026-12-04"


def test_last_session_on_or_before_skips_holiday(tmp_path):
    """A holiday resolves to the previous trading session."""
    cal = _calendar(tmp_path, valid_from="2026-12-01", valid_until="2026-12-31",
                    holidays=("2026-12-25",))
    rc, out = _run_last(tmp_path, cal,
                        "--last-session-on-or-before", "2026-12-25")
    assert rc == 0
    assert out["session"] == "2026-12-24"


def test_last_session_on_or_before_before_supply_start_is_null(tmp_path):
    """Nothing publishable within the calendar supply -> null (the
    wrapper treats that as nothing-to-collect, honestly)."""
    cal = _calendar(tmp_path, valid_from="2026-12-10", valid_until="2026-12-31")
    rc, out = _run_last(tmp_path, cal,
                        "--last-session-on-or-before", "2026-12-09")
    assert rc == 0
    assert out["session"] is None
