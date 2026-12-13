"""Continuous mock execution: one persistent fictional account driven
session-by-session through the REAL SchemaGate -> RiskEngine -> OMS ->
FakeBroker chain (V0.2 B3).

Differences from V0.1's ``_run_mock_scenarios`` (which runs isolated
representative scenarios on throwaway accounts):

- ONE account persists across the whole replay: positions and cash carry
  forward, sizing sees the live book.
- EVERY decision cycle flows through execution (or records NO_TRADE /
  risk-refusal with reasons) — not one hand-picked intent.
- Deterministic client order ids embed the session counter and symbol,
  so replaying the same cycle cannot create duplicate broker orders
  (idempotency by construction), and re-running the demo reproduces the
  same ledger.
- The continuous MOCK ledger (``ledger``) stays a SEPARATE, labeled book
  from the formal backtest account; the report shows both curves
  independently and never mixes them.

Execution timing per cycle (deterministic fixture clock): decision at
session close ``asof`` -> intents evaluated at ``asof`` -> fills at the
fixture NEXT OPEN price (whole shares). A risk refusal is recorded and
NOT retried or bypassed; a same-session re-invocation of an already
submitted intent is refused downstream by the OMS journal (duplicate
protection).
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Callable, Mapping, Sequence

from trading_lab.business.config import BusinessConfig
from trading_lab.business.decision import demo_strategy_build_hashes
from trading_lab.business.mockexec import (
    MOCK_COMMISSION_PER_FILL,
    MOCK_INITIAL_CASH,
    MockExecutionStack,
)
from trading_lab.business.types import DecisionOutput, ExecutionOutcome
from trading_lab.contracts import MarketSnapshot
from dataclasses import replace

__all__ = ["ContinuousMockRunner", "MIN_ORDER_NOTIONAL"]

MIN_ORDER_NOTIONAL = Decimal("100.00")   # ignore dust rebalances
NowFn = Callable[[], dt.datetime]


class ContinuousMockRunner:
    """Session-loop execution adapter over one persistent mock account."""

    def __init__(
        self,
        *,
        config: BusinessConfig,
        state_dir: Path,
        clock: NowFn,
        labels: Mapping[str, str] | None = None,
        resume: bool = False,
    ) -> None:
        self._config = config
        quality = labels.get("data_quality", "SYNTHETIC_OFFLINE_DEMO") \
            if labels else "SYNTHETIC_OFFLINE_DEMO"
        self._dataset_hash = "d" * 32
        self._stack = MockExecutionStack(
            config=config.mock_execution,
            initial_cash=MOCK_INITIAL_CASH,
            state_dir=state_dir,
            now_fn=clock,
            snapshot_provider=lambda: MarketSnapshot(
                snapshot_id=f"continuous-{clock().date().isoformat()}",
                asof_utc=clock() - dt.timedelta(hours=8),
                knowledge_cutoff_utc=clock() - dt.timedelta(hours=8),
                dataset_hash=self._dataset_hash,
                data_quality=quality),
            strategy_build_hashes=demo_strategy_build_hashes(),
            allowed_symbols=tuple(config.fixture.symbols),
        )
        self._session_index = 0
        # Persistence shim (V0.3 daily engine): the OMS journal/fence sqlite
        # files persist in ``state_dir`` across processes, but the in-memory
        # ledger and counters start fresh. A runner built with ``resume=True``
        # is bound to an EXISTING stack directory and MUST be hydrated via
        # :meth:`restore_state` before its first step — silently starting on
        # a fresh ledger would double-count the persistent account.
        self._resume_requested = bool(resume)
        self._hydrated = not resume
        self.outcomes: list[ExecutionOutcome] = []
        self.cycle_records: list[dict[str, object]] = []
        self._marks: dict[str, Decimal] = {}
        self._stack.set_marks_provider(lambda: dict(self._marks))

    def bind_dataset(self, dataset_hash: str) -> None:
        """Pin the run's dataset identity into the snapshot provider."""
        self._dataset_hash = dataset_hash

    # -- introspection -------------------------------------------------------

    @property
    def stack(self) -> MockExecutionStack:
        """The underlying gate/risk/OMS/broker stack (ONE per state dir)."""
        return self._stack

    @property
    def ledger(self) -> MockAccountLedger:
        """The persistent fictional account ledger."""
        return self._stack.ledger

    # -- persistence shim (V0.3 daily engine) --------------------------------

    def export_state(self) -> dict[str, object]:
        """Persistable execution state: ledger plus the minting counters.

        ``intent_seq``/``session_index`` MUST survive restarts — they feed
        the deterministic intent ids and release ids, so a resumed runner
        can never re-mint an id the persisted OMS journal has already seen.
        """
        ledger = self._stack.ledger
        return {
            "session_index": self._session_index,
            "intent_seq": getattr(self._stack, "_intent_seq", 0),
            # the FAKE BROKER's event counter must survive restarts too:
            # a resumed process that re-mints EVT-1-FILL collides with
            # the durable OMS journal's duplicate protection and the
            # next cross-process drain refuses its own fills (found live
            # 2026-12-10, R11 wave-2 — production had simply never
            # filled twice across processes before)
            "broker_event_seq": getattr(
                getattr(getattr(self._stack, "_refs", None),
                        "broker", None), "_event_seq", 0),
            "initial_cash": str(ledger.initial_cash),
            "cash": str(ledger.cash),
            "positions": {k: str(v)
                          for k, v in sorted(ledger.positions.items())},
            "fill_log": [dict(f) for f in ledger.fill_log],
        }

    def restore_state(self, state: Mapping[str, object]) -> None:
        """Hydrate ledger + counters from :meth:`export_state` output.

        Only valid on a ``resume=True`` runner (fail-closed: restoring onto
        a fresh runner would mask a lost state file as an empty account).
        """
        if not self._resume_requested:
            raise RuntimeError(
                "restore_state requires a ContinuousMockRunner built with "
                "resume=True (refusing to overwrite a fresh account)")
        ledger = self._stack.ledger
        ledger.initial_cash = Decimal(str(state["initial_cash"]))
        ledger.cash = Decimal(str(state["cash"]))
        ledger.positions = {
            str(k): Decimal(str(v))
            for k, v in dict(state.get("positions") or {}).items()}
        ledger.fill_log = [dict(f) for f in state.get("fill_log") or []]
        self._session_index = int(state.get("session_index") or 0)
        # documented same-module shim: the minting counter lives on the
        # stack; restoring it keeps resumed intent ids collision-free with
        # the persisted journal (the journal's duplicate protection stays
        # the safety net behind this).
        self._stack._intent_seq = int(state.get("intent_seq") or 0)  # noqa: SLF001
        broker = getattr(getattr(self._stack, "_refs", None),
                         "broker", None)
        if broker is not None and hasattr(broker, "_event_seq"):
            raw_seq = state.get("broker_event_seq")
            if raw_seq is None and state.get("fill_log"):
                # review M-1: a PRE-FIX state file that already filled
                # cannot be resumed safely — the counter is unknowable
                # from the export alone and a guessed 0 would re-mint
                # EVT ids the durable OMS journal refuses, wedging the
                # book on every retry. Fail loudly instead.
                raise RuntimeError(
                    "state file predates broker_event_seq persistence "
                    "but carries fills — refusing to guess the broker "
                    "event counter (a resumed process would re-mint "
                    "EVT ids the OMS journal already refuses). Set "
                    "broker_event_seq in the state file to the "
                    "journal's max EVT-n, or start a fresh account.")
            broker._event_seq = int(raw_seq or 0)  # noqa: SLF001
        self._hydrated = True

    # -- the per-session step ------------------------------------------------

    def step(
        self,
        *,
        asof: dt.datetime,
        decision: DecisionOutput,
        marks: Mapping[str, Decimal],
        next_opens: Mapping[str, Decimal],
    ) -> list[ExecutionOutcome]:
        """Execute one decision cycle on the persistent account.

        ``marks``: PIT-respecting prices for account valuation at
        ``asof``. ``next_opens``: next-open prices per symbol for fill
        valuation (symbol -> price; missing = no fill possible this
        cycle). Returns per-symbol ExecutionOutcomes plus a NO_TRADE
        cycle record when the decision produced no orders.
        """
        if not self._hydrated:
            raise RuntimeError(
                "resumed ContinuousMockRunner must be hydrated via "
                "restore_state() before step() (restart safety)")
        self._session_index += 1
        self._marks = dict(marks)
        outcomes: list[ExecutionOutcome] = []

        if decision.target is None or decision.chosen_strategy_id is None:
            self.cycle_records.append(self._record(
                asof, decision, [], "NO_TRADE",
                list(decision.no_trade_reasons)))
            self.outcomes.extend(outcomes)
            return outcomes

        weights = {a.symbol: a.weight for a in decision.target.allocation}
        symbols = sorted(set(weights) | set(self._stack.ledger.positions))
        equity = self._stack.ledger.equity(self._marks)
        min_notional = min(MIN_ORDER_NOTIONAL, equity * Decimal("0.01"))
        skipped: list[dict[str, str]] = []
        for symbol in symbols:
            # SIZING PRICE: the PIT decision mark ONLY. The future
            # next-open never sizes an order; without a legal decision
            # price the leg records a NO_DECISION_PRICE skip and no order.
            decision_price = marks.get(symbol)
            if decision_price is None or decision_price <= 0:
                skipped.append(
                    {"symbol": symbol, "reason": "NO_DECISION_PRICE"})
                continue
            weight = weights.get(symbol, Decimal("0"))
            held_shares = self._stack.ledger.positions.get(
                symbol, Decimal("0"))
            held_notional = held_shares * decision_price
            desired_notional = (weight * equity).quantize(Decimal("0.01"))
            delta = desired_notional - held_notional
            if abs(delta) < min_notional:
                skipped.append({"symbol": symbol, "reason": "DUST_DELTA"})
                continue
            side = "buy" if delta > 0 else "sell"
            # WHOLE SHARES, determined BEFORE submission at the decision
            # price (never at the future open)
            shares = (abs(delta) / decision_price).quantize(
                Decimal("1"), rounding=ROUND_DOWN)
            if shares <= 0:
                skipped.append({"symbol": symbol, "reason": "DUST_DELTA"})
                continue
            if side == "sell":
                shares = min(shares, held_shares)
            else:
                # fee reserve + budget cap (same discipline as the
                # research plane's cash_limit): a buy is sized against
                # the cash that stays after THIS fill's commission, at
                # decision-time information only. The RiskEngine's
                # INSUFFICIENT_SETTLED_FUNDS remains the strict
                # fixed-quantity rejection for anything still submitted.
                buy_budget = (self._stack.ledger.cash
                              - MOCK_COMMISSION_PER_FILL)
                affordable = (
                    (min(abs(delta), buy_budget) / decision_price).quantize(
                        Decimal("1"), rounding=ROUND_DOWN)
                    if buy_budget > 0 else Decimal("0"))
                if affordable < 1:
                    skipped.append(
                        {"symbol": symbol,
                         "reason": "INSUFFICIENT_CASH_FOR_BUY"})
                    continue
                shares = min(shares, affordable)
            # unified USD order contract: intent desired_change == risk
            # notional == OMS sealed quantity == broker order == fill
            # accumulation, all in USD; shares travel separately for
            # reconciliation and the ledger
            order_notional = (shares * decision_price).quantize(
                Decimal("0.01"))
            intent = self._intent_for(asof, symbol, order_notional)
            out = self._stack.submit(intent=intent, asof=asof,
                                     symbol=symbol, side=side,
                                     quantity=order_notional)
            out = replace(out, order_notional_usd=order_notional,
                          order_shares=shares)
            outcomes.append(out)
            if out.outcome_state == "ACKED":
                fill_price = next_opens.get(symbol)
                if fill_price is not None and shares > 0:
                    outcomes.append(self._stack.apply_mock_fill(
                        out, symbol=symbol, side=side, shares=shares,
                        price=fill_price))
        filled = any(o.outcome_state == "FILLED" for o in outcomes)
        refused = any(o.outcome_state in ("REJECTED", "HALT_NEW_RISK")
                      for o in outcomes)
        action = ("TRADE_FILLED" if filled
                  else "RECORDED_REFUSAL" if refused else "NO_CHANGE")
        self.cycle_records.append(self._record(
            asof, decision, outcomes, action,
            list(decision.no_trade_reasons), skipped))
        self.outcomes.extend(outcomes)
        return outcomes

    # -- helpers -----------------------------------------------------------

    def _intent_for(self, asof: dt.datetime, symbol: str,
                    delta: Decimal):
        """Deterministic per-(session, symbol) intent — replay-safe."""
        return self._stack.next_intent(
            asof=asof,
            desired_change=delta.quantize(Decimal("0.01")),
            release_id=f"rel-cont-{self._session_index:06d}-{symbol}",
        )

    def _record(self, asof: dt.datetime, decision: DecisionOutput,
                outcomes: Sequence[ExecutionOutcome], action: str,
                reasons: list[str],
                skipped: Sequence[Mapping[str, str]] = ()) -> dict[str, object]:
        ledger = self._stack.ledger
        return {
            "asof_utc": asof.isoformat(),
            "session_index": self._session_index,
            "chosen": decision.chosen_strategy_id,
            "action": action,
            "reasons": reasons,
            "skipped": [dict(s) for s in skipped],
            "outcomes": [
                {"intent_id": o.intent_id, "state": o.outcome_state,
                 "risk_verdict": o.risk_verdict,
                 "risk_reasons": list(o.risk_reasons),
                 "fill_qty": o.fill_qty, "fill_price": o.fill_price}
                for o in outcomes],
            "cash": str(ledger.cash),
            "positions": {k: str(v)
                          for k, v in sorted(ledger.positions.items())},
            "equity": str(ledger.equity(self._marks)),
        }

    # -- teardown ------------------------------------------------------------

    def close(self) -> dict[str, object]:
        conservation = self._stack.ledger.conservation_report()
        self._stack.close()
        return {
            "mode": "CONTINUOUS_MOCK_ACCOUNT",
            "ledger": conservation,
            "cycles": len(self.cycle_records),
            "cycle_records": self.cycle_records,
        }
