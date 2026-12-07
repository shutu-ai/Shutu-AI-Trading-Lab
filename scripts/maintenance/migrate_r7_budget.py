"""STATUS (2026-12-07): COMPLETED one-shot migration, archived here under
scripts/maintenance/ — do NOT run again; it carries hardcoded dev-worktree
paths from the session that ran it (kept verbatim as historical record).

One-time CONTROLLED migration (R5-R7 closure §2): the two per-round
R7 budget SQLite ledgers -> the global budget ledger at
C:\\shutu\\state\\llm\\budget.sqlite3 as COMMITTED rows with provenance
notes. Idempotent by provenance check; originals preserved untouched;
no rows deleted or reset."""
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

REPO = Path(r"C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "src"))

from apps.llm_gateway.budget import BudgetLedger, Caps

GLOBAL_DB = Path(r"C:\shutu\state\llm\budget.sqlite3")
LEGACY_DBS = [
    Path(r"C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01"
         r"\artifacts\evidence\r7\ai_cycle_20261202_round1\llm_calls.sqlite3"),
    Path(r"C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees\business-mvp-v01"
         r"\artifacts\evidence\r7\ai_cycle_20261202_round2\llm_calls.sqlite3"),
    Path(r"C:\shutu\state\llm\llm_calls.sqlite3"),
]


def main() -> int:
    ledger = BudgetLedger(GLOBAL_DB, Caps(
        total_usd=Decimal("20.00"), monthly_usd=None, max_calls=1000))
    existing = {r[0] for r in ledger._db.execute("SELECT note FROM budget_rows")}
    migrated = skipped = 0
    for legacy in LEGACY_DBS:
        if not legacy.is_file():
            print(f"[migrate] legacy absent: {legacy}")
            continue
        db = sqlite3.connect(str(legacy))
        for ts, model, est, actual, tok_in, tok_out in db.execute(
                "SELECT ts_utc, model, est_cost_usd, actual_cost_usd, "
                "input_tokens, output_tokens FROM budget_rows "
                "WHERE state='COMMITTED' ORDER BY id"):
            provenance = f"migrated:{legacy.name}:{ts}"
            if any(provenance in str(note) for note in existing):
                skipped += 1
                continue
            rid = ledger.reserve(model=model,
                                 est_cost=Decimal(str(est)))
            ledger.commit_actual(
                rid, actual_cost=Decimal(str(actual)),
                tokens=(int(tok_in or 0), int(tok_out or 0)),
                note=provenance)
            migrated += 1
        db.close()
    print(f"[migrate] migrated={migrated} skipped={skipped} "
          f"-> {GLOBAL_DB}")
    print(f"[migrate] global occupied now: {ledger.occupied_usd()} "
          f"of $20.00")
    ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
