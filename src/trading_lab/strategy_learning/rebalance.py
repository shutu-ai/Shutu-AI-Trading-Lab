"""Executable portfolio rebalancing (R6 B线): the preregistered
weight-band rule for the learning-blend account.

Preregistered rule (declared here, before any live application): an
order is warranted for a symbol only when the gap between its TARGET
weight and its CURRENT weight is at least :data:`REBALANCE_BAND`
(0.05); symbols inside the band keep their CURRENT weight, so the
engine sees zero delta for them and places no order. The resulting
target then flows through the ordinary engine chain (SchemaGate ->
RiskEngine -> OMS -> FakeBroker via ``DailyWorkflow.apply_decision``)
— order costs are the engine's own fees, never an assumed-free trade,
and capital conservation is the ledger's own invariant (checked by
``MockAccountLedger.conservation_report``).

Everything here is a pure Decimal computation — the module never touches
an account; callers read the live book via the workflow's runner.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Mapping

__all__ = ["REBALANCE_BAND", "band_rebalance_target", "rebalance_gaps",
           "current_weights"]

#: minimum |target - current| weight gap that warrants an order
REBALANCE_BAND = Decimal("0.05")
#: weight quantization — the engine's own cash quantum
#: (daily._pending_to_decision quantizes cash at 1e-8; weights must be
#: multiples of it so allocation + cash sums to exactly 1 downstream)
WEIGHT_QUANTUM = Decimal("0.00000001")


def current_weights(positions: Mapping[str, Decimal],
                    marks: Mapping[str, Decimal],
                    equity: Decimal) -> dict[str, Decimal]:
    """The live book's per-symbol weights (position value / equity),
    quantized at the engine's weight quantum (so a pinned target keeps
    allocation + cash == 1 through the engine's own re-validation). A
    held symbol without a mark is refused (fail closed — the same PIT
    rule the daily engine applies before sizing)."""
    if equity <= 0:
        raise ValueError(
            f"REBALANCE_REFUSED:equity must be positive, got {equity}")
    out: dict[str, Decimal] = {}
    for symbol, quantity in sorted(positions.items()):
        if quantity <= 0:
            continue
        mark = marks.get(symbol)
        if mark is None:
            raise ValueError(
                f"REBALANCE_REFUSED:held symbol {symbol} has no mark "
                "(fail closed)")
        out[symbol] = (quantity * mark / equity).quantize(WEIGHT_QUANTUM)
    return out


def band_rebalance_target(
    target_weights: Mapping[str, Decimal],
    current_weights_: Mapping[str, Decimal],
    *,
    band: Decimal = REBALANCE_BAND,
) -> dict[str, Decimal]:
    """Apply the preregistered band rule: symbols whose |target -
    current| gap reaches ``band`` move to their target weight; symbols
    inside the band are PINNED at their current weight (no order).
    Keys cover the union of both maps (a target symbol not held and a
    held symbol not targeted are both real gaps)."""
    if band < 0:
        raise ValueError(f"band must be >= 0, got {band}")
    out: dict[str, Decimal] = {}
    for symbol in sorted(set(target_weights) | set(current_weights_)):
        target = Decimal(str(target_weights.get(symbol, Decimal("0"))))
        current = Decimal(str(current_weights_.get(symbol, Decimal("0"))))
        out[symbol] = target if abs(target - current) >= band else current
    return out


def rebalance_gaps(
    target_weights: Mapping[str, Decimal],
    current_weights_: Mapping[str, Decimal],
) -> dict[str, Decimal]:
    """Absolute |target - current| gaps per symbol (the union) — the
    disclosure companion to :func:`band_rebalance_target`."""
    return {
        symbol: abs(
            Decimal(str(target_weights.get(symbol, Decimal("0"))))
            - Decimal(str(current_weights_.get(symbol, Decimal("0")))))
        for symbol in sorted(set(target_weights) | set(current_weights_))
    }
