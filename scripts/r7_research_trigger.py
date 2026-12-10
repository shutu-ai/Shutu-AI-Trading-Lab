#!/usr/bin/env python3
"""R7 wave-2 research trigger — deterministic, event-driven, honest.

Decides whether an R7 research round is DUE, printing a JSON verdict the
scheduler wrapper acts on. A DUE verdict requires REAL new evidence; the
absence of it is a legal, recorded outcome (NOT_DUE / NO_NEW_EVIDENCE /
INCONCLUSIVE) — the directive forbids forced daily hypothesis generation
and unbounded re-triggering of the same event.

Evidence inputs (all read-only):
- the experiment registry's hypothesis ledger: when the newest AI round
  was archived, how many PASS candidates exist, and whether the last
  round concluded;
- the production daily chain's decided sessions (new market evidence
  since the last research round);
- the learning trigger's latest verdict (strategy degradation signal);
- a minimum-days cadence floor between AI rounds (budget discipline:
  DeepSeek envelope is shared and finite).

Verdicts:
- DUE_<REASON>            — run one research round now (reason recorded)
- NOT_DUE                 — cadence floor not reached / no new sessions
- NO_NEW_EVIDENCE         — cadence reached but nothing new to study
- INCONCLUSIVE            — inputs unreadable (the wrapper reports it
                            and does NOT run a round on a guess)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

#: minimum calendar days between AI research rounds (budget discipline;
#: the historical rounds cost ~$0.008 each — the floor paces, the cap
#: protects)
MIN_DAYS_BETWEEN_ROUNDS = 7
#: decided production sessions since the last research round that
#: constitute "new market evidence"
NEW_SESSIONS_FOR_EVIDENCE = 3

UTC = dt.timezone.utc


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_jsonl(path: Path) -> list[dict]:
    try:
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
        return rows
    except (OSError, ValueError):
        return []


def _registry_state(registry_dir: Path) -> dict:
    hyp_file = registry_dir / "hypotheses.jsonl"
    hypotheses = _read_jsonl(hyp_file)
    experiments = _read_jsonl(registry_dir / "experiments.jsonl")
    pass_candidates = sum(
        1 for e in experiments if str(e.get("verdict")) == "PASS")
    # last research ACTIVITY: newest registered hypothesis timestamp and
    # any ai_cycle_* output dir under the registry's parent tree —
    # template and AI rounds both count (they both spend the shared
    # budget and both consume the cadence window)
    newest_ts: str | None = None
    for h in hypotheses:
        ts = str(h.get("ts_utc") or "")
        if ts > (newest_ts or ""):
            newest_ts = ts
    return {
        "readable": hyp_file.is_file(),
        "hypotheses": len(hypotheses),
        "experiments": len(experiments),
        "pass_candidates": pass_candidates,
        "newest_hypothesis_ts": newest_ts,
    }


def _decide(*, registry_dir: Path, daily_state_file: Path,
            learning_state_dir: Path, now: dt.datetime,
            runs_root: Path | None = None) -> dict:
    reg = _registry_state(registry_dir)
    if not reg["readable"]:
        return {"verdict": "INCONCLUSIVE",
                "reason": "REGISTRY_EMPTY_OR_UNREADABLE", "registry": reg}

    state = _read_json(daily_state_file)
    processed = sorted(str(s) for s in
                       (state or {}).get("processed_sessions") or [])
    if not processed:
        return {"verdict": "INCONCLUSIVE",
                "reason": "PRODUCTION_PROGRESS_UNREADABLE",
                "registry": reg}
    last_decided = dt.date.fromisoformat(processed[-1])

    # the last research round: newest registered hypothesis timestamp
    # (registered = a round CONCLUDED, template or AI), else the newest
    # ai_cycle_* run directory timestamp
    last_round_date: dt.date | None = None
    newest_ts = reg["newest_hypothesis_ts"]
    if newest_ts:
        try:
            last_round_date = dt.datetime.fromisoformat(
                newest_ts.replace("Z", "+00:00")).date()
        except ValueError:
            last_round_date = None
    if last_round_date is None:
        # review M-7: scheduled rounds write ai_cycle_* under the RUNS
        # root, not beside the registry — scan both (runs_root first:
        # it is where the scheduled wrapper actually puts them)
        roots = [registry_dir.parent]
        if runs_root is not None:
            roots = [runs_root, registry_dir.parent]
        for root in roots:
            for d in sorted(root.glob("ai_cycle_*"), reverse=True):
                for token in d.name.split("_"):
                    if len(token) == 8 and token.isdigit():
                        try:
                            last_round_date = dt.datetime.strptime(
                                token, "%Y%m%d").date()
                            break
                        except ValueError:
                            continue
                if last_round_date is not None:
                    break
            if last_round_date is not None:
                break
    if last_round_date is None:
        # nothing was ever registered in THIS registry: a first round is
        # due on the cadence floor alone (real, bounded, budget-capped)
        return {"verdict": "DUE_FIRST_AI_ROUND",
                "reason": "no research round archived in the production "
                          "registry; cadence floor met by definition",
                "registry": reg, "last_decided_session":
                    last_decided.isoformat()}

    days_since = (now.date() - last_round_date).days
    if days_since < MIN_DAYS_BETWEEN_ROUNDS:
        return {"verdict": "NOT_DUE",
                "reason": f"cadence floor: {days_since}d since "
                          f"{last_round_date.isoformat()} "
                          f"(< {MIN_DAYS_BETWEEN_ROUNDS}d)",
                "registry": reg,
                "last_decided_session": last_decided.isoformat()}

    new_sessions = [s for s in processed
                    if s > last_round_date.isoformat()]
    if len(new_sessions) < NEW_SESSIONS_FOR_EVIDENCE:
        return {"verdict": "NO_NEW_EVIDENCE",
                "reason": f"cadence reached ({days_since}d) but only "
                          f"{len(new_sessions)} new decided session(s) "
                          f"(< {NEW_SESSIONS_FOR_EVIDENCE})",
                "registry": reg,
                "last_decided_session": last_decided.isoformat()}

    learning = _read_json(learning_state_dir / "learning_state.json") or {}
    verdict = {"verdict": "DUE_SCHEDULED_WITH_NEW_EVIDENCE",
               "reason": f"{days_since}d since last AI round, "
                         f"{len(new_sessions)} new decided session(s)",
               "registry": reg,
               "last_decided_session": last_decided.isoformat(),
               "learning_verdict": learning.get("last_verdict")}
    return verdict


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry-dir", required=True)
    ap.add_argument("--daily-state", required=True)
    ap.add_argument("--learning-state-dir", required=True)
    ap.add_argument("--runs-root", default=None,
                    help="the scheduled wrapper's output root — ai_cycle_* "
                         "round directories live there (M-7)")
    ap.add_argument("--now-utc", default=None,
                    help="ISO instant override (deterministic tests)")
    args = ap.parse_args(argv)
    now = (dt.datetime.fromisoformat(args.now_utc)
           if args.now_utc else dt.datetime.now(UTC))
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    verdict = _decide(registry_dir=Path(args.registry_dir),
                      daily_state_file=Path(args.daily_state),
                      learning_state_dir=Path(args.learning_state_dir),
                      now=now,
                      runs_root=Path(args.runs_root)
                      if args.runs_root else None)
    print(json.dumps(verdict, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
