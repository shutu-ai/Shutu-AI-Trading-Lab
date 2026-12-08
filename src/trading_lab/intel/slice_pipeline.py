"""The OFFLINE_SIMULATION vertical slice (§5) — one walk through every
module, not a set of independent test reports:

SPY/QQQ sim 1m bars → admitted bar store; Fed sim + GDELT-sim events →
EventStore (per-category authorization) → transmission-gated sim-LLM
analyses (sim budget in the loop) → market cross-validation → aftermath
tracking → research evidence registration. Dashboard rendering attaches
in the D-line module; until then ``dashboard_path`` stays None.

Everything is OFFLINE SIMULATION: synthetic bars, simulated events, a
deterministic stand-in model and an isolated simulated budget. Nothing
here claims real data, real LLM calls or forward effectiveness.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from apps.market_gateway.sim_stream import ScriptedEventStream
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import (
    BarIngestStatus,
    BarSemanticsError,
    MinuteBarStore,
    admit,
    bar_close_utc,
)
from trading_lab.data.dev_root import DevStateRoot
from trading_lab.data.event_store import EventStore, IngestStatus
from trading_lab.data.events_r10 import MarketEvent
from trading_lab.intel.activations import SLICE_SCOPE, build_slice_activation
from trading_lab.intel.analyze import PipelineOutcome, run_event_analysis
from trading_lab.intel.corroboration import (
    AftermathRecord,
    CorroborationRecord,
    cross_validate,
    track_aftermath,
)
from trading_lab.intel.evidence import EvidenceReceipt, register_evidence
from trading_lab.intel.schema import AnalysisOutcome, SIMULATION_LABEL
from trading_lab.intel.sim_budget import SimBudgetCaps, SimBudgetLedger
from trading_lab.intel.sim_llm import SimLLM

__all__ = ["SliceResult", "run_vertical_slice", "tally_bar_ingest"]

_BUDGET_CAP = SimBudgetCaps(total_usd=Decimal("1.00"), max_calls=100)


def tally_bar_ingest(bar_store: MinuteBarStore,
                     bars) -> dict[str, int]:
    """Round-3 P1-1: honest bar-ingest accounting. ``bars_admitted``
    counts ONLY bars that are actually admissible (complete-at-close);
    premature (audit-only, never visible), duplicate, revised and
    rejected bars are counted SEPARATELY — never folded into the
    admitted number. A rejected bar never enters the store audit."""
    counts = {"bars_admitted": 0, "bars_premature_audited": 0,
              "bars_duplicate": 0, "bars_revised": 0, "bars_rejected": 0}
    for bar in bars:
        try:
            decision = admit(bar)
        except BarSemanticsError:
            counts["bars_rejected"] += 1
            continue
        result = bar_store.append(bar)
        if result.status is BarIngestStatus.DUPLICATE:
            counts["bars_duplicate"] += 1
        elif result.status is BarIngestStatus.REVISED:
            counts["bars_revised"] += 1
        elif decision.complete:
            counts["bars_admitted"] += 1
        else:
            counts["bars_premature_audited"] += 1
    return counts


@dataclass(frozen=True)
class SliceResult:
    events_ingested: int
    events_refused: int
    analyses: tuple[AnalysisOutcome, ...]
    refusals: tuple[PipelineOutcome, ...]
    corroborations: tuple[CorroborationRecord, ...]
    aftermaths: tuple[AftermathRecord, ...]
    evidence: tuple[EvidenceReceipt, ...]
    dashboard_path: str | None
    budget_occupied_usd: Decimal
    #: honest summaries of every stored event (dashboard event-stream table)
    events: tuple[dict, ...]
    #: round-3 P1-1 honest bar-ingest accounting (dashboard KPI + evidence)
    bar_tally: dict[str, int]
    #: per event×asset pre/post-event close path for the dashboard's
    #: price-path charts (local inline SVG data; no external assets)
    chart_series: tuple[dict, ...]


def run_vertical_slice(*, root: DevStateRoot, stream=None,
                       now_fn=None, dashboard_renderer=None) -> SliceResult:
    """``stream`` defaults to :meth:`ScriptedEventStream.default_spy_qqq`;
    the §4 acceptance run passes ``full_aftermath_window()`` (a complete
    aftermath horizon in-data). ``dashboard_renderer`` is injected (a
    ``(result, generated_at) -> html`` callable, wired to the D-line
    module by the entry script) so ``src/trading_lab`` never imports the
    cockpit package."""
    stream = stream or ScriptedEventStream.default_spy_qqq()
    now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))

    # -- A-side: admitted bars ------------------------------------------
    bar_store = MinuteBarStore()
    bar_tally = tally_bar_ingest(bar_store, stream.bars)

    # -- B-side: authorized event storage --------------------------------
    store = EventStore(root.resolve("state/events.jsonl"), now_fn=now_fn)
    for source_id in ("fed_press", "gdelt_sim"):
        store.register_activation(build_slice_activation(source_id))
    ingested = refused = 0
    for event in stream.events:
        result = store.append(event)
        if result.status is IngestStatus.INGESTED:
            ingested += 1
        elif result.status not in (IngestStatus.DUPLICATE,
                                   IngestStatus.DUPLICATE_CONTENT):
            refused += 1

    receipts: list[EvidenceReceipt] = [register_evidence(
        root, kind="SIM_INGEST", now_fn=now_fn,
        payload={
            "simulation": SIMULATION_LABEL,
            **bar_tally,
            "events_ingested": ingested,
            "events_refused_store": refused,
            "event_ids": [e.event_id for e in store.load_all()],
        })]

    # -- C-side: gated analyses over the PIT view ------------------------
    budget = SimBudgetLedger(root.resolve("state/sim_budget.jsonl"), _BUDGET_CAP)
    llm = SimLLM()
    latest = max(e.actual_available_at.value for e in stream.events)
    late_asof = latest + dt.timedelta(hours=1)
    full_bars = bar_store.history_view(late_asof)
    analyses: list[AnalysisOutcome] = []
    refusals_out: list[PipelineOutcome] = []
    corroborations: list[CorroborationRecord] = []
    aftermaths: list[AftermathRecord] = []
    chart_series: list[dict] = []

    for event in store.effective_view(late_asof):
        outcome, pre = _analyze_one(event, store=bar_store,
                                    full_bars=full_bars,
                                    budget=budget, llm=llm, now_fn=now_fn)
        if outcome.record is not None:
            analyses.append(outcome.record)
            receipts.append(register_evidence(
                root, kind="SIM_ANALYSIS", now_fn=now_fn,
                payload={"simulation": SIMULATION_LABEL,
                         "analysis": outcome.record.model_dump(mode="json")}))
            post = _post_bars(event, full_bars)
            # per-asset: baseline and aftermath windows must never mix
            # assets (a QQQ baseline with an SPY close is nonsense math)
            assets_in_data = {b.asset_id for b in full_bars}
            for asset in [a for a in event.entities_assets
                          if a in assets_in_data]:
                pre_asset = tuple(b for b in pre if b.asset_id == asset)
                post_asset = tuple(b for b in post if b.asset_id == asset)
                baseline = (pre_asset[-1].close if pre_asset
                            else post_asset[0].open if post_asset
                            else None)
                if baseline is None:
                    continue
                horizon_end = (event.actual_available_at.value
                               + dt.timedelta(
                                   minutes=outcome.record.aftermath_horizon_minutes))
                corroboration = cross_validate(outcome.record, post_asset,
                                               baseline_close=baseline,
                                               window_end=horizon_end)
                corroborations.append(dataclasses.replace(corroboration,
                                                          asset=asset))
                aftermaths.append(dataclasses.replace(
                    track_aftermath(
                        event, post_asset,
                        horizon_minutes=outcome.record.aftermath_horizon_minutes,
                        window_end=horizon_end),
                    asset=asset))
                # §4: the dashboard's price-path chart data — the
                # asset's closes from the pre-event baseline through the
                # bounded window end (never beyond the horizon)
                chart_bars = tuple(
                    b for b in pre_asset + post_asset
                    if bar_close_utc(b) <= horizon_end)
                chart_series.append({
                    "event_id": event.event_id, "asset": asset,
                    "baseline_close": str(baseline),
                    "status": aftermaths[-1].status.value,
                    "points": [[b.ts_event_utc.isoformat(), str(b.close)]
                               for b in chart_bars],
                })
                receipts.append(register_evidence(
                    root, kind="SIM_CORROBORATION", now_fn=now_fn,
                    payload={"simulation": SIMULATION_LABEL, "asset": asset,
                             "corroboration": _asdict(corroboration)}))
                receipts.append(register_evidence(
                    root, kind="SIM_AFTERMATH", now_fn=now_fn,
                    payload={"simulation": SIMULATION_LABEL, "asset": asset,
                             "aftermath": _asdict(aftermaths[-1])}))
        else:
            refusals_out.append(outcome)
            receipts.append(register_evidence(
                root, kind="SIM_REFUSAL", now_fn=now_fn,
                payload={"simulation": SIMULATION_LABEL,
                         "event_id": outcome.event_id,
                         "refusal_kind": outcome.refusal_kind,
                         "reasons": list(outcome.verdict.reasons)}))

    receipts.append(register_evidence(
        root, kind="SIM_BUDGET_SUMMARY", now_fn=now_fn,
        payload={"simulation": SIMULATION_LABEL,
                 "occupied_usd": str(budget.occupied_usd()),
                 "rows": len(budget.rows())}))

    events_summary = tuple({
        "event_id": e.event_id,
        "source_id": e.source_id,
        "category": str(e.category.value),
        "actual_available_at": e.actual_available_at.value.isoformat(),
        "llm_transmission_allowed": e.llm_transmission_allowed,
        "license_scope": e.license_scope,
        "dataset_class": str(e.dataset_class.value),
    } for e in store.load_all())

    result = SliceResult(
        events_ingested=ingested,
        events_refused=refused,
        analyses=tuple(analyses),
        refusals=tuple(refusals_out),
        corroborations=tuple(corroborations),
        aftermaths=tuple(aftermaths),
        evidence=tuple(receipts),
        dashboard_path=None,   # set below when a renderer is wired
        budget_occupied_usd=budget.occupied_usd(),
        events=events_summary,
        bar_tally=bar_tally,
        chart_series=tuple(chart_series),
    )
    if dashboard_renderer is not None:
        page = dashboard_renderer(result, generated_at=now_fn().isoformat())
        dash_path = root.resolve("dashboard/index.html")
        dash_path.parent.mkdir(parents=True, exist_ok=True)
        dash_path.write_text(page, encoding="utf-8")
        result = dataclasses.replace(result, dashboard_path=str(dash_path))
    return result


def _analyze_one(event: MarketEvent, *, store: MinuteBarStore,
                 full_bars: tuple[MarketBar, ...],
                 budget: SimBudgetLedger, llm: SimLLM,
                 now_fn) -> tuple[PipelineOutcome, tuple[MarketBar, ...]]:
    available_at = event.actual_available_at.value
    pre = store.history_view(available_at)
    outcome = run_event_analysis(
        event, build_slice_activation(event.source_id), scope=SLICE_SCOPE,
        budget=budget, llm=llm, pre_context_bars=pre, now_fn=now_fn)
    return outcome, pre


def _post_bars(event: MarketEvent,
               full_bars: tuple[MarketBar, ...]) -> tuple[MarketBar, ...]:
    available_at = event.actual_available_at.value
    return tuple(b for b in full_bars if bar_close_utc(b) > available_at)


def _asdict(record) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else
                (list(v) if isinstance(v, tuple) else v))
            for k, v in record.__dict__.items()}
