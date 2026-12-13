"""Cash reservations for research drivers, outside the frozen M3 kernel.

Only capped research buys opt into quantity reduction. Delegate clock,
execution eligibility, pricing, settlement, ledger and fill events to M3.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_EVEN

from trading_lab.backtest.engine import (
    BacktestEngine, BacktestError, BacktestEvent,
    _PendingOrder, _PRICE_QUANT, _require_decimal,
)


@dataclass
class _ReservedBuy(_PendingOrder):
    cash_limit: Decimal


class ResearchEngine(BacktestEngine):
    @property
    def unreserved_cash(self) -> Decimal:
        return self.account.cash_available - sum(
            (o.cash_limit for o in self._pending if isinstance(o, _ReservedBuy)),
            Decimal("0"))

    def has_pending(self, symbol: str) -> bool:
        return any(o.symbol == symbol for o in self._pending)

    def submit(self, *, decision_at: dt.datetime, symbol: str, side: str,
               qty: Decimal, cash_limit: Decimal | None = None) -> None:
        if cash_limit is not None:
            _require_decimal(qty, "qty")
            _require_decimal(cash_limit, "cash_limit")
            if side != "buy" or qty != qty.to_integral_value():
                raise BacktestError("cash_limit requires whole-share buys")
            if not 0 < cash_limit <= self.unreserved_cash:
                raise BacktestError("cash_limit exceeds unreserved cash or is nonpositive")
        super().submit(decision_at=decision_at, symbol=symbol, side=side, qty=qty)
        if cash_limit is not None:
            # Attach the reservation to the kernel's scheduled order. Removal
            # from the pending queue (including end-of-data) releases it.
            self._pending[-1] = _ReservedBuy(**vars(self._pending[-1]), cash_limit=cash_limit)
            self.events[-1] = replace(self.events[-1], detail=f"side=buy;cash_limit={cash_limit}")

    def _execute(self, order: _PendingOrder, ts: dt.datetime) -> None:
        # Only the kernel dispatches due orders, after settlement. At this
        # point the current reservation is released, others are still held.
        free = self.unreserved_cash
        reserved = isinstance(order, _ReservedBuy)
        if not reserved and free == self.account.cash_available:
            return super()._execute(order, ts)
        bar = self._bars[order.symbol][order.exec_bar_index]
        if bar.ts_event_utc <= order.decision_at:
            return super()._execute(order, ts)
        price = self._side_price(bar.open, order.side)
        fee = self.cost.commission_per_trade.quantize(_PRICE_QUANT, ROUND_HALF_EVEN)
        volume = (self.execution.volume_limit_pct * bar.volume).quantize(
            _PRICE_QUANT, ROUND_HALF_EVEN)
        if not isinstance(order, _ReservedBuy):
            debit = fee
            if order.side == "buy":
                debit += (min(order.qty, volume) * price).quantize(
                    _PRICE_QUANT, ROUND_HALF_EVEN)
            if debit > free:
                self.events.append(BacktestEvent(
                    ts=ts, kind="REJECT", symbol=order.symbol, qty=order.qty,
                    detail="insufficient unreserved cash"))
                return
            return super()._execute(order, ts)
        if price <= 0:
            raise BacktestError("nonpositive execution price")
        affordable = max(Decimal("0"), min(order.cash_limit, free) - fee) // price
        capacity = min(order.qty, volume // 1)
        qty = min(affordable, capacity)
        if qty == 0:
            self.events.append(BacktestEvent(
                ts=ts, kind="UNFILLED", symbol=order.symbol, qty=order.qty,
                exec_price=price, detail=("cash_limit_below_one_share"
                                          if capacity else "volume_cap_zero")))
            return
        super()._execute(replace(order, qty=qty), ts)
        if qty < order.qty:
            self.events.append(BacktestEvent(
                ts=ts, kind="CANCEL", symbol=order.symbol, qty=order.qty - qty,
                detail=("cash_limit_residual" if affordable < capacity
                        else "volume_cap_residual")))
