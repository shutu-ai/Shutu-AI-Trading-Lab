#!/usr/bin/env python3
"""R6 candidate learning weights under the Cash V2 execution caliber
(2026-12-13 directive §3).

Runs the SAME causal inverse-vol weight replay over the SAME three
library-strategy streams via ``strategy_daily_returns`` (which, since
PR40, drives the budget-aware ``ResearchEngine`` — Cash V2 by
construction), and writes ONE candidate document:

    versions_candidate_cashv2_<YYYY-MM-DD>.json

Production ``versions.json`` is READ ONLY (its last_version and file
hash are recorded as the reference); nothing is written to production
state, the challenger state, or any blending input. Promotion of any
candidate weight set remains PROHIBITED without the operator sign-off
via the existing lifecycle gate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT / "src"), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trading_lab.strategy_learning.daily_loop import (  # noqa: E402
    strategy_daily_returns,
)
from trading_lab.strategy_learning.weight_learner import (  # noqa: E402
    replay_causal_learning,
)

CANDIDATE_BASIS = "engine_default_cost_cash_v2"
CANDIDATE_STATUS = "CANDIDATE_NOT_IN_PRODUCTION"
PROMOTION_NOTE = (
    "PROHIBITED without operator sign-off via the lifecycle machine "
    "(lifecycle.py) — this candidate file is never read by production "
    "blending; adoption requires the standing competition/promotion gate")


def build_candidate_doc(*, replay_result: dict, train_end: dt.date,
                        basis_contract_sha: str,
                        production_last_version: str,
                        production_file_sha: str) -> dict[str, object]:
    """The candidate versions document (pure — no IO)."""
    return {
        "schema": "learning_versions_v1",
        "status": CANDIDATE_STATUS,
        "basis": CANDIDATE_BASIS,
        "learning_method": "inverse_vol_weights",
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="microseconds"),
        "train_end": train_end.isoformat(),
        "basis_contract_sha256": basis_contract_sha,
        "production_reference": {
            "last_version": production_last_version,
            "file_sha256_at_read": production_file_sha,
        },
        "promotion": PROMOTION_NOTE,
        "note": (
            "Cash V2 执行口径下的候选重推导：与生产版本同一学习机制"
            "（inverse_vol_weights 因果月度回放）、同一三条库策略流，"
            "仅执行口径不同；生产 versions.json 只读未改"),
        "replay": replay_result,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot-dir", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--production-versions", required=True, type=Path,
                    help="production versions.json — READ ONLY reference")
    args = ap.parse_args(argv)

    prod_bytes = args.production_versions.read_bytes()
    prod_sha = hashlib.sha256(prod_bytes).hexdigest()
    production_last_version = str(json.loads(
        prod_bytes.decode("utf-8-sig")).get("last_version", "UNKNOWN"))

    streams, contract, window_end = strategy_daily_returns(
        Path(args.snapshot_dir), repo_root=REPO_ROOT)
    replay = replay_causal_learning(
        daily_returns=streams,
        baseline_weights={n: 1.0 / len(streams) for n in streams})
    replay["basis_contract_sha256"] = contract["sessions_sha256"]
    replay["learning_status"] = (
        "LEARNING_REPLAY_VERIFIED"
        if replay["version_count"] >= 2 and replay["parameter_diffs"]
        else "LEARNING_NOT_STARTED")

    doc = build_candidate_doc(
        replay_result=replay, train_end=window_end,
        basis_contract_sha=contract["sessions_sha256"],
        production_last_version=production_last_version,
        production_file_sha=prod_sha)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (
        f"versions_candidate_cashv2_{dt.date.today().isoformat()}.json")
    out_path.write_text(
        json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")

    unchanged = hashlib.sha256(
        args.production_versions.read_bytes()).hexdigest() == prod_sha
    print(f"[candidate] basis={CANDIDATE_BASIS} "
          f"versions={replay['version_count']} "
          f"status={replay['learning_status']}")
    print(f"[candidate] production last_version={production_last_version} "
          f"file_unmodified={unchanged}")
    print(f"[candidate] promotion: {PROMOTION_NOTE}")
    print(f"[candidate] wrote -> {out_path}")
    if not unchanged:
        print("[candidate] ERROR: production file changed during "
              "derivation — refusing to report success", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
