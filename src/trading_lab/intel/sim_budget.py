"""Isolated OFFLINE_SIMULATION budget ledger (C线).

Deliberately NOT the real ``apps.llm_gateway.budget.BudgetLedger``: this
ledger backs SIMULATED calls only, persists as JSONL (every line carries
``"simulation": "OFFLINE_SIMULATION"``), lives wherever the caller points
it (the slice puts it under the DevStateRoot), and can never be confused
with the global real-call ledger. It mirrors the reserve/commit money
discipline so a future authorized real integration keeps the same shape
(§4.3 of the R10 plan: no second real-call ledger is created here).

Scope honesty: this is a SINGLE-PROCESS, in-memory-row ledger —
``reserve`` re-reads its OWN rows (not a cross-process atomic re-read,
and two instances on one file diverge silently), and ``commit_actual``
rewrites the file in place (not append-only at the byte level). Those
guarantees belong to the real ledger; do not reuse this class where
they are required.

Semantics: ``reserve`` enforces caps and appends a PENDING row that
occupies its estimate; ``commit_actual`` records the simulated actual;
a refused reserve writes nothing.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from trading_lab.intel.schema import SIMULATION_LABEL

__all__ = ["SimBudgetCaps", "SimBudgetExceeded", "SimBudgetLedger"]


@dataclass(frozen=True)
class SimBudgetCaps:
    total_usd: Decimal | None
    max_calls: int


class SimBudgetExceeded(RuntimeError):
    """A simulated call was refused: the reservation would break a cap."""

    def __init__(self, message: str, *, spent: Decimal, cap: Decimal) -> None:
        super().__init__(message)
        self.spent = spent
        self.cap = cap


class SimBudgetLedger:
    """JSONL append-only simulated budget ledger."""

    def __init__(self, path: Path, caps: SimBudgetCaps) -> None:
        self._path = Path(path)
        self._caps = caps
        self._rows: list[dict] = []
        if self._path.exists():
            for line_text in self._path.read_text(encoding="utf-8").splitlines():
                if line_text.strip():
                    self._rows.append(json.loads(line_text))

    # -- persistence ---------------------------------------------------------

    def _append(self, row: dict) -> None:
        full = {"simulation": SIMULATION_LABEL, **row}
        self._rows.append(full)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(full, sort_keys=True, separators=(",", ":")) + "\n")

    def _rewrite_all(self) -> None:
        """Rewrite for in-place state updates (commit); line count never
        shrinks and every line keeps its simulation marker."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("w", encoding="utf-8") as fh:
            for row in self._rows:
                full = {"simulation": SIMULATION_LABEL, **row}
                fh.write(json.dumps(full, sort_keys=True, separators=(",", ":")) + "\n")

    # -- queries ---------------------------------------------------------------

    def rows(self) -> tuple[dict, ...]:
        return tuple(self._rows)

    def occupied_usd(self) -> Decimal:
        total = Decimal("0")
        for row in self._rows:
            actual = row.get("actual_cost_usd")
            if row["state"] == "COMMITTED" and actual is not None:
                total += Decimal(str(actual))
            else:
                total += Decimal(str(row["est_cost_usd"]))
        return total

    # -- transactions ------------------------------------------------------------

    def reserve(self, *, model: str, est_cost: Decimal) -> int:
        occupied = self.occupied_usd()
        if self._caps.max_calls and len(self._rows) >= self._caps.max_calls:
            raise SimBudgetExceeded(
                f"CALL_CAP_REACHED:{len(self._rows)} calls already recorded",
                spent=occupied, cap=Decimal(self._caps.max_calls))
        new_total = occupied + est_cost
        if self._caps.total_usd is not None and new_total > self._caps.total_usd:
            raise SimBudgetExceeded(
                f"TOTAL_CAP_EXCEEDED:{occupied} + {est_cost} > "
                f"{self._caps.total_usd}",
                spent=occupied, cap=self._caps.total_usd)
        row = {
            "row_id": len(self._rows) + 1,
            "ts_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "model": model,
            "state": "PENDING",
            "est_cost_usd": str(est_cost),
            "actual_cost_usd": None,
            "tokens": None,
        }
        self._append(row)
        return row["row_id"]

    def commit_actual(self, row_id: int, *, actual_cost: Decimal,
                      tokens: tuple[int, int]) -> None:
        row = self._rows[row_id - 1]
        if row["row_id"] != row_id:
            raise ValueError(f"ROW_ID_MISMATCH:{row_id}")
        row["state"] = "COMMITTED"
        row["actual_cost_usd"] = str(actual_cost)
        row["tokens"] = [tokens[0], tokens[1]]
        self._rewrite_all()
