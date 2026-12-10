"""R7 wave-2 research trigger semantics (§3): event-driven, honest.

- a production registry with NO archived AI round -> DUE_FIRST_AI_ROUND
- within the cadence floor -> NOT_DUE (the floor paces the budget)
- cadence reached but too few new decided sessions -> NO_NEW_EVIDENCE
- cadence reached AND >= 3 new decided sessions -> DUE_...
- empty/unreadable registry -> INCONCLUSIVE (never a guessed DUE)
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

_SPEC = importlib.util.spec_from_file_location(
    "r7_research_trigger", REPO / "scripts" / "r7_research_trigger.py")
assert _SPEC is not None and _SPEC.loader is not None
trg = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trg)

NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


def _registry(tmp_path: Path, *, ai_round_ids: tuple[str, ...],
              pass_candidates: int = 0,
              newest_ts: str | None = None) -> Path:
    d = tmp_path / "registry"
    d.mkdir(parents=True)
    hyp = []
    for rid in ai_round_ids:
        for i in range(2):
            hyp.append({"hypothesis_id": f"{rid}-{i}", "round_id": rid,
                        "source": "ai:dsl"})
    if newest_ts is not None:
        hyp.append({"hypothesis_id": "newest", "ts_utc": newest_ts})
    (d / "hypotheses.jsonl").write_text(
        "".join(json.dumps(h) + "\n" for h in hyp), encoding="utf-8")
    exps = [{"verdict": "PASS"} for _ in range(pass_candidates)]
    (d / "experiments.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in exps), encoding="utf-8")
    return d


def _daily_state(tmp_path: Path, sessions: tuple[str, ...]) -> Path:
    f = tmp_path / "daily_r4" / "daily_state.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({
        "schema": "daily_workflow_state_v1",
        "processed_sessions": list(sessions)}), encoding="utf-8")
    return f


def _run(tmp_path, registry, daily_state, runs_root=None):
    import contextlib
    import io
    argv = [
        "--registry-dir", str(registry),
        "--daily-state", str(daily_state),
        "--learning-state-dir", str(tmp_path / "learning"),
        "--now-utc", NOW.isoformat()]
    if runs_root is not None:
        argv += ["--runs-root", str(runs_root)]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = trg.main(argv)
    return rc, json.loads(buf.getvalue())


def test_first_round_due_when_no_ai_round_archived(tmp_path):
    reg = _registry(tmp_path, ai_round_ids=())
    state = _daily_state(tmp_path, ("2026-12-08",))
    rc, out = _run(tmp_path, reg, state)
    assert rc == 0
    assert out["verdict"] == "DUE_FIRST_AI_ROUND"


def test_not_due_within_cadence_floor(tmp_path):
    reg = _registry(tmp_path, ai_round_ids=("ai_cycle_20261208_round1",),
                    newest_ts="2026-12-08T09:00:00+00:00")
    state = _daily_state(tmp_path, ("2026-12-09", "2026-12-10"))
    rc, out = _run(tmp_path, reg, state)
    assert rc == 0
    assert out["verdict"] == "NOT_DUE"


def test_no_new_evidence_when_cadence_reached_but_no_sessions(tmp_path):
    reg = _registry(tmp_path, ai_round_ids=("ai_cycle_20261128_round1",),
                    newest_ts="2026-11-28T09:00:00+00:00")
    state = _daily_state(tmp_path, ("2026-11-28",))
    rc, out = _run(tmp_path, reg, state)
    assert rc == 0
    assert out["verdict"] == "NO_NEW_EVIDENCE"


def test_due_with_cadence_and_new_evidence(tmp_path):
    reg = _registry(tmp_path, ai_round_ids=("ai_cycle_20261202_round1",),
                    newest_ts="2026-12-02T09:00:00+00:00")
    state = _daily_state(
        tmp_path, ("2026-12-03", "2026-12-04", "2026-12-05",
                   "2026-12-08", "2026-12-09"))
    rc, out = _run(tmp_path, reg, state)
    assert rc == 0
    assert out["verdict"] == "DUE_SCHEDULED_WITH_NEW_EVIDENCE"
    assert out["last_decided_session"] == "2026-12-09"


def test_inconclusive_on_empty_registry(tmp_path):
    reg = tmp_path / "registry"
    reg.mkdir()
    state = _daily_state(tmp_path, ("2026-12-09",))
    rc, out = _run(tmp_path, reg, state)
    assert rc == 0
    assert out["verdict"] == "INCONCLUSIVE"


def test_runs_root_ai_cycle_dirs_count_as_rounds(tmp_path):
    """Review M-7: scheduled rounds write ai_cycle_* under the RUNS
    root — they must count as the last research round even when the
    registry carries no usable timestamp."""
    reg = _registry(tmp_path, ai_round_ids=())   # no ts_utc rows
    runs = tmp_path / "runs"
    (runs / "ai_cycle_20261208_070000").mkdir(parents=True)
    state = _daily_state(tmp_path, ("2026-12-09", "2026-12-10"))
    rc, out = _run(tmp_path, reg, state, runs_root=runs)
    assert rc == 0
    assert out["verdict"] == "NOT_DUE", \
        "a scheduled round 2 days ago paces the cadence floor"
