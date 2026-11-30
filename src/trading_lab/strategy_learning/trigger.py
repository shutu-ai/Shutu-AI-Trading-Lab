"""Learning trigger (R6 B线): the preregistered monthly-batch condition,
evaluated by the daily flow. DUE when the newest recorded training month
is strictly before the current month; NOT_DUE otherwise (with the real
reason recorded — never fabricated). On DUE the runner re-learns from
the CURRENT real data (which by then includes the new forward sessions)
and writes a new version — that is the genuine forward learning event
whose absence currently keeps the state at LEARNING_REPLAY_VERIFIED."""
from __future__ import annotations

import datetime as dt

__all__ = ["evaluate_trigger"]


def evaluate_trigger(today: dt.date, last_train_end: dt.date | None, *,
                     min_gap_days: int = 28) -> dict[str, str]:
    if last_train_end is None:
        return {"verdict": "DUE", "reason": "NEVER_TRAINED: no recorded "
                                           "training month exists"}
    gap = (today - last_train_end).days
    if gap >= min_gap_days:
        return {"verdict": "DUE",
                "reason": f"MONTHLY_BATCH_DUE:{gap}d since last training "
                          f"({last_train_end.isoformat()}) >= {min_gap_days}d"}
    return {"verdict": "NOT_DUE",
            "reason": f"MONTHLY_BATCH_NOT_DUE:{gap}d since last training "
                      f"({last_train_end.isoformat()}) < {min_gap_days}d; "
                      "next due in "
                      f"{min_gap_days - gap}d"}
