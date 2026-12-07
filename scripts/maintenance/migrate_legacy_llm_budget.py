"""STATUS (2026-12-07): COMPLETED one-shot migration, archived here under
scripts/maintenance/ — do NOT run again; it carries hardcoded dev-worktree
paths from the session that ran it (kept verbatim as historical record).

One-time CONTROLLED migration (R4 T1.3): legacy JSONL call ledgers ->
the persistent SQLite budget ledger as COMMITTED rows. Idempotent:
re-running refuses when the legacy entry's prompt signature already
exists in the database. Never deletes the legacy file (read-only
source; the SQLite row carries its provenance)."""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from apps.llm_gateway.budget import BudgetLedger, Caps

LEGACY_PATHS = [
    Path(r"C:\shutu\runs\cline-first-run-20261128\llm_calls.jsonl"),
]
DB_PATH = Path(r"C:\shutu\state\llm\budget.sqlite3")


def main() -> int:
    ledger = BudgetLedger(DB_PATH, Caps(
        total_usd=Decimal("0.20"), monthly_usd=None, max_calls=5))
    migrated, skipped = 0, 0
    for legacy in LEGACY_PATHS:
        if not legacy.is_file():
            print(f"[migrate] legacy file absent (nothing to do): {legacy}")
            continue
        existing = {r[0] for r in ledger._db.execute(
            "SELECT note FROM budget_rows")}
        for line in legacy.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            provenance = f"migrated:{legacy}:{entry.get('ts_utc')}"
            if any(provenance in str(note) for note in existing):
                skipped += 1
                continue
            rid = ledger.reserve(model=str(entry.get("model", "unknown")),
                                 est_cost=Decimal(
                                     str(entry.get("estimated_cost_usd",
                                                   "0"))))
            ledger.commit_actual(
                rid,
                actual_cost=Decimal(str(entry.get("estimated_cost_usd", "0"))),
                tokens=(int(entry.get("input_tokens", 0)),
                        int(entry.get("output_tokens", 0))),
                note=provenance)
            migrated += 1
    print(f"[migrate] migrated={migrated} skipped(existing)={skipped} "
          f"-> {DB_PATH}")
    print(f"[migrate] ledger occupied now: {ledger.occupied_usd()} "
          f"(conservative: the legacy call counts against the trial cap)")
    ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
