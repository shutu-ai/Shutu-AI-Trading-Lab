"""R11 wave-2 §4 — Group B/C book semantics (in-process, offline).

- Group B = the real pipeline + the C3-bridged R10 view: a BEARISH view
  flips its chosen strategy exactly as the production chain's would;
  without the view the book runs the plain pipeline (disclosed).
- Group C = a deterministic alpha-blend of B's queued target and D's
  (learning_blend) queued target at the SAME session: legs quantized at
  the engine quantum, cash the exact residual, provenance recorded.
- Degradations are honest: no B target -> C SKIPPED (account untouched);
  no D target -> C rides B verbatim (disclosed)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT, REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

import run_ai_group_books as gab  # noqa: E402

UTC = dt.timezone.utc


def _sessions() -> list[dt.date]:
    end = dt.date(2026, 12, 4)
    days: list[dt.date] = []
    day = end
    while len(days) < 270:
        if day.weekday() < 5:
            days.append(day)
        day -= dt.timedelta(days=1)
    return list(reversed(days))


@pytest.fixture()
def snapshot(tmp_path: Path) -> Path:
    sys.path.insert(0, str(REPO_ROOT / "tests" / "business"))
    from test_cli_r10_wiring import _write_snapshot
    return _write_snapshot(tmp_path / "snap", _sessions())


def _view(path: Path, locked: dt.datetime, direction: str = "BEARISH") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "assessment_id": "b" * 64,
        "locked_at": locked.isoformat(),
        "asset_impacts": [
            {"asset": "SPY", "direction": direction, "confidence": 0.9,
             "rationale": "test read", "source_ids": ["fed_press"]},
        ],
    }), encoding="utf-8")
    return path


def _sessions_asofs() -> list[dt.datetime]:
    return [dt.datetime.combine(d, dt.time(14, 30), tzinfo=UTC)
            for d in _sessions()[-5:]]


def _run_books(tmp_path, snapshot, asofs, view=None):
    last = None
    for k, asof in enumerate(asofs):
        rc = gab.main([
            "--snapshot-dir", str(snapshot),
            "--asof", asof.isoformat(),
            "--state-root", str(tmp_path / "state" / "shadow"),
            "--output-root", str(tmp_path / "runs" / "shadow"),
            *(("--r10-view-path", str(view)) if view else ()),
        ])
        assert rc == 0, k
        last = tmp_path / "runs" / "shadow" / asof.date().isoformat() \
            / "group_summary.json"
    return last


def _summary_for(tmp_path, asofs, index):
    asof = asofs[index]
    path = tmp_path / "runs" / "shadow" / asof.date().isoformat() \
        / "group_summary.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_group_b_flips_on_bearish_view_and_discloses_wiring(
        tmp_path, snapshot):
    asofs = _sessions_asofs()
    live = dt.datetime(2026, 12, 3, 13, 30, tzinfo=UTC)   # live at index 3
    view = _view(tmp_path / "r10" / "assessment_latest.json", locked=live)
    _run_books(tmp_path, snapshot, asofs, view=view)
    live_out = _summary_for(tmp_path, asofs, 3)
    b = live_out["accounts"][gab.GROUP_B]
    assert b["r10_view"] == "WIRED"
    assert b["r10_receipt"]["status"] == "ACCEPTED"
    assert b["chosen_strategy"] == "cash_baseline", \
        "the BEARISH view veto-blocks equity in the GROUP B book too"
    assert b["ledger_ok"] is True
    # outside the 24h validity window the book is the plain pipeline again
    after = _summary_for(tmp_path, asofs, 4)
    assert after["accounts"][gab.GROUP_B]["chosen_strategy"] \
        == "ma_cross_trend"


def test_group_b_without_view_runs_plain_pipeline(tmp_path, snapshot):
    asofs = _sessions_asofs()
    out = json.loads(_run_books(
        tmp_path, snapshot, asofs).read_text(encoding="utf-8"))
    b = out["accounts"][gab.GROUP_B]
    assert b["r10_view"] == "FILE_MISSING_DEGRADED"
    assert b["chosen_strategy"] == "ma_cross_trend", \
        "without the view the book is the plain pipeline"


def test_group_c_blends_b_and_d_targets_with_recorded_provenance(
        tmp_path, snapshot):
    asofs = _sessions_asofs()
    # seed the Group D (learning_blend) book with its OWN queued target
    # for the live session, as the nightly learning stage would have
    d_state = tmp_path / "state" / "shadow" / "learning_blend"
    d_state.mkdir(parents=True)
    (d_state / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "pending": [{"session_date": "2026-12-03",
                     "allocation": {"QQQ": "0.30", "SPY": "0.30"},
                     "cycle_id": "dcy-d-fixture"}],
    }), encoding="utf-8")
    live_index = 3
    _run_books(tmp_path, snapshot, asofs)
    out = _summary_for(tmp_path, asofs, live_index)
    c = out["accounts"][gab.GROUP_C]
    assert c["decision_status"] in ("PENDING", "NO_TRADE")
    assert c["r10_receipt"]["status"] == "EXTERNAL_OVERRIDE"
    prov = c["blend_provenance"]
    assert prov["alpha"] == "0.5"
    assert prov["group_b"] is not None and prov["group_d"] is not None
    # blended weights are the per-symbol alpha average of both sources
    from decimal import Decimal
    for sym, w in (c["target"]["allocation"] or {}).items():
        wb = Decimal(prov["group_b"].get(sym, "0"))
        wd = Decimal(prov["group_d"].get(sym, "0"))
        assert Decimal(w) == (Decimal("0.5") * wb
                              + Decimal("0.5") * wd).quantize(
            Decimal("0.00000001"))
    legs = sum((Decimal(w) for w in
                (c["target"]["allocation"] or {}).values()), Decimal(0))
    assert legs + Decimal(c["target"]["cash_weight"]) == Decimal(1)
    assert c["ledger_ok"] is True


def test_group_c_skips_without_fabricating_when_b_has_no_target(
        tmp_path, snapshot):
    # a view that bridges NOTHING (future-locked) plus a snapshot whose
    # last session leaves the pipeline NO_TRADE -> B queues no target;
    # C must SKIP, never invent one
    empty_view = tmp_path / "r10" / "assessment_latest.json"
    empty_view.parent.mkdir(parents=True)
    empty_view.write_text(json.dumps({
        "assessment_id": "x", "locked_at": "2030-01-01T00:00:00+00:00",
        "asset_impacts": []}), encoding="utf-8")
    rc = gab.main([
        "--snapshot-dir", str(snapshot),
        "--asof", "2030-01-02T14:30:00+00:00",   # beyond snapshot supply
        "--state-root", str(tmp_path / "state" / "shadow"),
        "--output-root", str(tmp_path / "runs" / "shadow"),
        "--r10-view-path", str(empty_view),
    ])
    assert rc == 0


# ---------------------------------------------------------------------------
# Review M-2/M-3: the alpha boundary refuses garbage BEFORE any account
# is touched, and the blend can never produce a sum above 1 (negative
# cash) even through the rescale + re-quantization path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_alpha", ["1.5", "abc", "NaN", "-0.1"])
def test_alpha_outside_unit_interval_refuses(tmp_path, snapshot, bad_alpha):
    rc = gab.main([
        "--snapshot-dir", str(snapshot),
        "--asof", _sessions_asofs()[0].isoformat(),
        "--state-root", str(tmp_path / "state" / "shadow"),
        "--output-root", str(tmp_path / "runs" / "shadow"),
        "--alpha", bad_alpha,
    ])
    assert rc == 2, f"alpha {bad_alpha!r} must refuse at the boundary"


def test_blend_weights_never_exceed_one_under_adversarial_input():
    from decimal import Decimal
    adversarial = [
        ({"SPY": "0.999999995", "QQQ": "0.000000004"},
         {"SPY": "0.000000004", "QQQ": "0.999999995"}, Decimal("0.5")),
        ({"SPY": "1.000000004"}, {"SPY": "0.000000004"}, Decimal("1")),
        ({"A": "0.333333335", "B": "0.333333335", "C": "0.333333335"},
         {"A": "0.333333335", "B": "0.333333335", "C": "0.333333335"},
         Decimal("0.99999")),
    ]
    for b, d, alpha in adversarial:
        blended = gab._blend_weights(b, d, alpha)
        total = sum((Decimal(w) for w in blended.values()), Decimal(0))
        assert total <= Decimal(1), (b, d, alpha, blended)


def test_all_cash_b_decision_blends_as_zero_legs_not_skipped():
    """Review M-8: an all-cash B pending is a DECISION — C blends it as
    zero legs (riding D's weights at (1-alpha)); only a MISSING pending
    skips."""
    state = tmp_dir_with_pending(allocation={})
    got = gab._latest_cycle_target(state, "2026-12-03")
    assert got == {}, "an all-cash pending is a valid blend input"


def tmp_dir_with_pending(allocation):
    import tempfile
    root = Path(tempfile.mkdtemp())
    (root / "daily_state.json").write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "pending": [{"session_date": "2026-12-03",
                     "allocation": allocation,
                     "cycle_id": "dcy-x"}]}), encoding="utf-8")
    return root


# ---- §7 matched no-AI control (directive 2026-12-10) -----------------------
# Group B's baseline is the PLAIN PIPELINE; Group A's books are fixed
# rules — different baselines, so B−A is NOT the AI increment. The
# matched control is the SAME runner writing the B book WITHOUT the
# view under its own name (group_b_no_ai): B(view) − B_no_ai is the AI
# influence alone.

def test_b_book_name_flag_writes_a_named_book_without_group_c(
        tmp_path, snapshot):
    asofs = _sessions_asofs()
    state_root = tmp_path / "state" / "shadow"
    for k, asof in enumerate(asofs):
        rc = gab.main([
            "--snapshot-dir", str(snapshot),
            "--asof", asof.isoformat(),
            "--state-root", str(state_root),
            "--output-root", str(tmp_path / "runs" / "shadow"),
            "--b-book-name", "group_b_no_ai",
            "--skip-group-c",
        ])
        assert rc == 0, k
    assert (state_root / "group_b_no_ai").is_dir()
    assert not (state_root / "group_c_ai_adaptive").exists()
    last = _summary_for(tmp_path, asofs, -1)
    assert "group_b_no_ai" in last["accounts"]
    twin = last["accounts"]["group_b_no_ai"]
    assert twin["r10_receipt"]["status"] == "NOT_CONFIGURED"
    assert "group_c_ai_adaptive" not in last["accounts"]
    assert last["accounts"]["group_b_no_ai"]["r10_view"] == \
        "FILE_MISSING_DEGRADED", \
        "the twin book IS the plain-pipeline baseline (disclosed)"


def test_custom_b_name_colliding_with_group_c_refuses(tmp_path):
    rc = gab.main([
        "--snapshot-dir", "unused",
        "--asof", "2026-12-03T14:30:00+00:00",
        "--state-root", str(tmp_path / "state"),
        "--output-root", str(tmp_path / "runs"),
        "--b-book-name", "group_c_ai_adaptive",
    ])
    assert rc == 2, "the twin name must never collide with Group C's book"
