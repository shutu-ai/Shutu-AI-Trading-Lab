#!/usr/bin/env python3
"""Approval-gated surgical cleanup of the TWO synthetic degradation-ledger
entries (readiness-gate §6; evidence:
artifacts/evidence/ops/2026-12-04_final_acceptance_repair/).

The official daily-degradation ledger
``C:\\shutu\\state\\learning\\degradation_daily.json`` holds THREE
entries: the legitimate 2026-12-02 production record and TWO pytest-
synthetic records (``as_of=2024-01-02``, reason=null; ``as_of=2024-09-17``,
reason embedding a pytest temp path). This script removes ONLY the two
synthetic entries and ONLY when the live file is BYTE-IDENTICAL to the
frozen evidence snapshot — any drift stops the cleanup (fail closed).

Hard gates:
- the live file's sha256 must equal the frozen snapshot's;
- the parsed entries must deep-equal the frozen snapshot's entries;
- ``--execute`` requires ``--approval-note <path>`` (an operator-written
  file recording the approval basis) — refusal without it;
- under pytest the PRODUCTION default path is refused outright
  (TEST_PRODUCTION_ISOLATION interlock);
- the rewrite is atomic (tmp + os.replace) with a pre-cleanup backup,
  and the post-state is re-read + re-hashed before the script reports
  success; the evidence block (before/after sha256 + diff + approval
  reference) is appended to the readiness-gate evidence dir.

Default mode is a DRY RUN: it prints the exact planned rewrite and
touches nothing. The top-level mirror follows
``strategy_learning.daily_degradation.update_degradation_daily_state``:
it mirrors the newest (kept) entry with ``updated_at`` = rewrite instant.

Exit codes: 0 dry-run plan printed / execute verified; 2 refusal.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

FROZEN_EVIDENCE = REPO_ROOT / ("artifacts/evidence/ops/"
                               "2026-12-04_final_acceptance_repair/"
                               "degradation_daily_polluted_snapshot.json")
FROZEN_SHA = "DB7BB67D2C9C940B1F9BAF31D79D103E4FD25F8044E641BD9E51BC0055C1DFA2"
PRODUCTION_DEFAULT = Path(r"C:\shutu\state\learning\degradation_daily.json")
EVIDENCE_DIR = REPO_ROOT / "artifacts" / "evidence" / "ops" / \
    "2026-12-05_readiness_gate"

SCHEMA = "learning_degradation_daily_v1"
STREAM_SOURCE = "shadow_learning_blend_engine_flow"
SYNTHETIC_AS_OF = ("2024-01-02", "2024-09-17")
KEPT_AS_OF = "2026-12-02"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _writer_shape(kept: dict, now_iso: str) -> dict:
    """The exact top-level shape the production writer produces
    (top level mirrors the newest entry; entries newest-first)."""
    return {
        "schema": SCHEMA,
        "as_of": kept["as_of"],
        "updated_at": now_iso,
        "status": kept["status"],
        "version": kept["version"],
        "reason": kept["reason"],
        "stream_source": STREAM_SOURCE,
        "evaluated_at": kept["evaluated_at"],
        "entries": [kept],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", default=str(PRODUCTION_DEFAULT),
                    help="the ledger to inspect (default: the official "
                         "production ledger; tests pass a tmp COPY)")
    ap.add_argument("--execute", action="store_true",
                    help="perform the rewrite (default: dry run)")
    ap.add_argument("--approval-note", default=None,
                    help="operator-written approval file (required for "
                         "--execute; its content is quoted into the evidence)")
    ap.add_argument("--allow-default-target", action="store_true",
                    help="REQUIRED for --execute when the target IS the "
                         "production default ledger — one extra explicit "
                         "operator step (incident 2026-12-04: this gate "
                         "exists so no automation can rewrite the real "
                         "ledger even if the pytest interlock ever fails)")
    ap.add_argument("--evidence-dir", default=str(EVIDENCE_DIR),
                    help="where the executed-evidence block is written "
                         "(tests pass a tmp dir — a rehearsal against a "
                         "tmp copy must not land evidence in the real "
                         "readiness-gate record)")
    args = ap.parse_args(argv)

    target = Path(args.file)

    def _refuse(reason: str, detail: str = "") -> int:
        print(f"REFUSED: {reason}")
        if detail:
            print(f"  {detail}")
        return 2

    # gate 0: the production default needs the explicit extra flag —
    # incident defense in depth: even if the pytest interlock below ever
    # fails open again, no un-flagged invocation can rewrite the real
    # ledger. Constant comparison — needs no filesystem, runs FIRST.
    if args.execute and not args.allow_default_target \
            and target.resolve() == PRODUCTION_DEFAULT.resolve():
        return _refuse(
            "DEFAULT_TARGET_REQUIRES_FLAG",
            "the target IS the production default ledger: --execute "
            "requires --allow-default-target (operator flow: --execute "
            "--approval-note <file> --allow-default-target)")

    # gate 1: byte-identity with the frozen evidence. The expected bytes

    # gate 1: byte-identity with the frozen evidence. The expected bytes
    # come from the frozen snapshot AS CHECKED OUT (runtime-derived), so
    # the gate is consistent on every platform; the documented
    # production-machine sha (LF bytes) is printed as a reference.
    frozen_bytes = FROZEN_EVIDENCE.read_bytes()
    expected_sha = _sha(frozen_bytes)
    if not target.is_file():
        return _refuse("LEDGER_NOT_FOUND", str(target))
    live_bytes = target.read_bytes()
    live_sha = _sha(live_bytes)
    if live_sha != expected_sha:
        return _refuse(
            "FROZEN_EVIDENCE_MISMATCH",
            f"live sha256 {live_sha} != frozen snapshot sha256 "
            f"{expected_sha} (production-machine reference {FROZEN_SHA}) — "
            "the file changed since the evidence was frozen; stop and "
            "re-freeze (directive §6: 不一致即停止)")

    # gate 2: entry identity AND content deep-equal the frozen snapshot
    payload = json.loads(live_bytes.decode("utf-8"))
    if payload.get("schema") != SCHEMA:
        return _refuse("SCHEMA_MISMATCH", repr(payload.get("schema")))
    entries = payload.get("entries")
    frozen = json.loads(FROZEN_EVIDENCE.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or len(entries) != len(frozen["entries"]):
        return _refuse("ENTRY_COUNT_MISMATCH",
                       f"live={len(entries or [])} "
                       f"frozen={len(frozen['entries'])}")
    if [dict(e) for e in entries] != [dict(e) for e in frozen["entries"]]:
        return _refuse("ENTRY_CONTENT_MISMATCH",
                       "entries differ from the frozen snapshot")
    as_ofs = sorted(str(e.get("as_of")) for e in entries)
    if as_ofs != sorted([*SYNTHETIC_AS_OF, KEPT_AS_OF]):
        return _refuse("IDENTITY_MISMATCH", f"as_of set {as_ofs}")

    kept = next(e for e in entries
                if str(e.get("as_of")) == KEPT_AS_OF)
    removed = [e for e in entries if str(e.get("as_of")) in SYNTHETIC_AS_OF]
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    planned = _writer_shape(kept, now_iso)

    before_text = json.dumps(payload, indent=2, sort_keys=True,
                             ensure_ascii=False)
    after_text = json.dumps(planned, indent=2, sort_keys=True,
                            ensure_ascii=False)
    diff = "".join(difflib.unified_diff(
        before_text.splitlines(keepends=True),
        after_text.splitlines(keepends=True),
        fromfile=f"{target} (frozen)", tofile="planned cleanup"))

    print("== cleanup plan (readiness-gate §6) ==")
    print(f"target        : {target}")
    print(f"before_sha256 : {live_sha}")
    for e in removed:
        print(f"remove        : as_of={e.get('as_of')} "
              f"version={e.get('version')} "
              f"stream_last_session={e.get('stream_last_session')} "
              f"status={e.get('status')}")
    print(f"keep          : as_of={kept.get('as_of')} (verbatim)")
    print("top-level     : mirror of the kept entry (writer shape), "
          "updated_at = rewrite instant")
    print("PLANNED_JSON_BEGIN")
    print(json.dumps(planned, indent=2, sort_keys=True, ensure_ascii=False))
    print("PLANNED_JSON_END")
    print(diff, end="")

    if not args.execute:
        print("DRY RUN — nothing written. Execute requires --execute "
              "AND --approval-note (operator decision pending).")
        return 0

    # gate 3: the operator's approval note
    note = Path(args.approval_note) if args.approval_note else None
    if note is None or not note.is_file():
        return _refuse("APPROVAL_REQUIRED",
                       "--execute requires --approval-note <file> — the "
                       "operator's written approval basis")
    note_text = note.read_text(encoding="utf-8", errors="replace").strip()

    # gate 4: tests never execute on the production ledger
    from trading_lab.strategy_learning.runtime_isolation import (
        refuse_production_write_under_pytest,
    )
    from trading_lab.strategy_learning.daily_degradation import (
        DegradationStateError,
    )
    try:
        refuse_production_write_under_pytest(
            target, default_path=PRODUCTION_DEFAULT,
            error=DegradationStateError, label="daily-degradation ledger")
    except DegradationStateError as exc:
        return _refuse("PRODUCTION_PATH_UNDER_PYTEST", str(exc))

    # atomic rewrite with backup
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = target.with_name(target.name + f".pre_cleanup_{stamp}")
    backup.write_bytes(live_bytes)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(planned, indent=2, sort_keys=True,
                              ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, target)

    # verify the rewrite by re-reading + re-hashing
    after_bytes = target.read_bytes()
    after_sha = _sha(after_bytes)
    verify = json.loads(after_bytes.decode("utf-8"))
    if [dict(e) for e in verify["entries"]] != [dict(kept)]:
        return _refuse("POST_VERIFY_FAILED", "entries after rewrite wrong")
    if verify["as_of"] != KEPT_AS_OF:
        return _refuse("POST_VERIFY_FAILED", "top-level mirror wrong")

    ev_dir = Path(args.evidence_dir)
    ev_dir.mkdir(parents=True, exist_ok=True)
    ev_path = ev_dir / f"cleanup_executed_{stamp}.json"
    ev_path.write_text(json.dumps({
        "target": str(target),
        "approval_note": str(note),
        "approval_basis": note_text,
        "before_sha256": live_sha,
        "after_sha256": after_sha,
        "backup": str(backup),
        "removed_as_of": list(SYNTHETIC_AS_OF),
        "kept_as_of": KEPT_AS_OF,
        "frozen_evidence": str(FROZEN_EVIDENCE),
        "executed_at_utc": stamp,
    }, indent=2, sort_keys=True), encoding="utf-8")

    print("== executed ==")
    print(f"backup        : {backup}")
    print(f"after_sha256  : {after_sha}")
    print(f"evidence      : {ev_path}")
    print("post-state    : re-read + verified (kept entry verbatim, "
          "writer-shape top level)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
