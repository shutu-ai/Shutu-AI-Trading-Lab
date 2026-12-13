#!/usr/bin/env python3
"""Register the Cash V2 supersession for archived R7 hypotheses
(2026-12-13 directive §3). Append-only, hash-chained, idempotent by
hypothesis_id.

Reads the durable replay output (the B1 evidence JSON produced by
``scripts/replay_research_cash.py``) plus the hypothesis ledger's latest
statuses, and appends one row per replayed hypothesis to
``<registry-dir>/supersession_cash_v2.jsonl``. Old verdicts are NEVER
rewritten — the register records what replaced them and the fair
baselines. Reruns append nothing for already-registered ids (byte-stable).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT / "src"), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trading_lab.research_agent.experiment_registry import (  # noqa: E402
    HypothesisLedger,
)
from trading_lab.research_agent.hypothesis_gen import (  # noqa: E402
    SUPERSESSION_GENESIS,
    SUPERSESSION_REGISTER_FILENAME,
    read_supersession_register,
    supersession_row_digest,
)


def build_register_rows(replay_doc: dict, *, statuses: dict[str, str],
                        replay_ref: str, now: str) -> list[dict[str, str]]:
    """One register row per replayed hypothesis (pure — no IO).

    ``statuses`` maps hypothesis_id -> ledger status; ids absent from the
    ledger are recorded ``NOT_IN_LEDGER`` honestly, never invented."""
    rows: list[dict[str, str]] = []
    for row in replay_doc["rows"]:
        regular = row["costs"]["1"]["full"]
        rows.append({
            "hypothesis_id": str(row["id"]),
            "factor_name": str(row["name"]),
            "symbol": str(row["symbol"]),
            "old_verdict": str(row["original"]),
            "old_status": statuses.get(str(row["id"]), "NOT_IN_LEDGER"),
            "cash_v2_verdict": str(row["verdict"]),
            "cash_v2_return_regular": str(regular["total_return_pct"]),
            "cash_v2_max_drawdown": str(regular["max_drawdown_pct"]),
            "same_symbol_buy_hold_return": str(
                row["costs"]["1"]["same_symbol"]["full"]["total_return_pct"]),
            "benchmark_5050_return": str(
                row["costs"]["1"]["B1"]["full"]["total_return_pct"]),
            "evidence_ref": replay_ref,
            "replay_code_sha": str(replay_doc["source_sha256"]),
            "superseded_at": now,
        })
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--replay", required=True, type=Path,
                    help="replay_research_cash.py stdout JSON (B1 evidence)")
    ap.add_argument("--registry-dir", required=True, type=Path,
                    help="dir holding hypotheses.jsonl; the register is "
                         "written next to it")
    args = ap.parse_args(argv)

    replay_doc = json.loads(args.replay.read_text(encoding="utf-8-sig"))
    ledger_path = args.registry_dir / "hypotheses.jsonl"
    statuses: dict[str, str] = {}
    if ledger_path.exists():
        statuses = {k: v.status
                    for k, v in HypothesisLedger(ledger_path)
                    .latest_by_id().items()}
    try:
        replay_ref = str(args.replay.resolve().relative_to(
            REPO_ROOT.resolve()))
    except ValueError:
        replay_ref = str(args.replay.resolve())
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")
    new_rows = build_register_rows(
        replay_doc, statuses=statuses, replay_ref=replay_ref, now=now)

    out_path = args.registry_dir / SUPERSESSION_REGISTER_FILENAME
    existing = read_supersession_register(out_path)  # verify before append
    known = {str(r["hypothesis_id"]) for r in existing}
    seq = len(existing)
    prev = str(existing[-1]["digest"]) if existing else SUPERSESSION_GENESIS
    lines: list[str] = []
    for content in new_rows:
        if content["hypothesis_id"] in known:
            continue
        seq += 1
        digest = supersession_row_digest(seq, now, prev, content)
        lines.append(json.dumps(
            {**content, "seq": seq, "ts_utc": now, "prev_digest": prev,
             "digest": digest},
            ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        prev = digest
    if lines:
        with out_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
    print(f"supersession register: {len(existing)} existing, "
          f"{len(lines)} appended -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
