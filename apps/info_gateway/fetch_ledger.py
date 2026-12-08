"""B-line persisted per-source wire-intent budget ledger.

One file (``sources/ledger.json`` under the DevStateRoot) holds every
source's per-UTC-day request counts: ``{"schema",
"days": {source_id: {date_iso: count}}}``. Reload-before-read on every
access (overlapping executor instances share ONE envelope), fail-closed
on corruption, atomic writes. Wire intents are counted BEFORE the send —
failed fetches consume budget exactly like successes.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trading_lab.data.dev_root import DevStateRoot

__all__ = ["SourceFetchLedger"]

_LEDGER_SCHEMA = "r10_source_ledger_v1"


class LedgerCorrupt(RuntimeError):
    """The source ledger is unusable — fail closed, never guess."""


class SourceFetchLedger:
    def __init__(self, state_root: "DevStateRoot") -> None:
        self._path = state_root.resolve("sources/ledger.json")
        self._days: dict[str, dict[str, int]] = {}
        self._reload()

    def _reload(self) -> None:
        self._days = {}
        if not self._path.exists():
            return
        try:
            doc = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LedgerCorrupt(
                f"LEDGER_CORRUPT: source ledger at {self._path} unreadable: "
                f"{exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != _LEDGER_SCHEMA:
            raise LedgerCorrupt(
                f"LEDGER_CORRUPT: source ledger at {self._path} has an "
                "unrecognized schema — refusing to count against an "
                "unknown envelope")
        days = doc.get("days", {})
        if not isinstance(days, dict):
            raise LedgerCorrupt("LEDGER_CORRUPT: days block malformed")
        for source_id, day_map in days.items():
            if not isinstance(day_map, dict):
                raise LedgerCorrupt(
                    f"LEDGER_CORRUPT: day map for {source_id!r} malformed")
            for day, count in day_map.items():
                if not isinstance(count, int) or isinstance(count, bool) \
                        or count < 0:
                    raise LedgerCorrupt(
                        f"LEDGER_CORRUPT: count for {source_id!r}/{day} "
                        "is not a non-negative int")
        self._days = {str(s): {str(d): int(c) for d, c in m.items()}
                      for s, m in days.items()}

    def count(self, day: dt.date, source_id: str) -> int:
        self._reload()
        return self._days.get(source_id, {}).get(day.isoformat(), 0)

    def bump(self, day: dt.date, source_id: str, n: int = 1) -> None:
        self._reload()
        day_map = self._days.setdefault(source_id, {})
        key = day.isoformat()
        day_map[key] = day_map.get(key, 0) + n
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"schema": _LEDGER_SCHEMA,
                                   "days": self._days},
                                  sort_keys=True, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self._path)
