"""C-line unified multi-source synthesis: ONE market read composed from
many licensed sources — per-asset impact rows, conflict flags carried
(never averaged away), facts/inferences/contradictions/unknowns
separated, LLM-transmission gates enforced (unlicensed sources are
disclosed as REFUSED and never prompted), and the lock-before-observe
aftermath discipline: ``score_aftermath`` counts ONLY bars delivered at
or after ``locked_at`` — market movement that happened before the
analysis existed is context, never predictive success.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Iterable

from trading_lab.intel.real_llm_adapter import RealLLMRefused
from trading_lab.intel.schema import ImpactDirection
from trading_lab.data.bars_r10 import MinuteBarStore
from trading_lab.security.canonical import canonical_digest

__all__ = ["AftermathVerdict", "AssetImpact", "ConflictFlag",
           "UnifiedAssessment", "run_unified_synthesis", "score_aftermath"]


@dataclass(frozen=True)
class AssetImpact:
    asset: str
    direction: ImpactDirection
    confidence: float
    rationale: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class ConflictFlag:
    topic: str
    sources: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class AftermathVerdict:
    status: str                     # PENDING | SCORED
    scored_bars: int
    agree: int
    disagree: int
    detail: str


@dataclass(frozen=True)
class UnifiedAssessment:
    assessment_id: str
    locked_at: dt.datetime
    sources_cited: tuple[str, ...]
    market_read: str
    asset_impacts: tuple[AssetImpact, ...]
    conflicts: tuple[ConflictFlag, ...]
    facts: tuple[Any, ...]
    inferences: tuple[str, ...]
    contradictions: tuple[str, ...]
    unknowns: tuple[str, ...]
    llm_transmission_evidence: dict[str, str]
    outcomes: tuple[Any, ...]


def run_unified_synthesis(*, events: Iterable[Any], bar_store: MinuteBarStore,
                          llm: Any, asof_utc: dt.datetime,
                          symbols: tuple[str, ...] = ("SPY", "QQQ"),
                          llm_licensed_sources: Iterable[str] | None = None,
                          market_context: Any = None,
                          on_bad_reply: Callable[[str], None] | None = None
                          ) -> UnifiedAssessment:
    """``llm_licensed_sources`` (2026-12-09 ruling §6): the FIELD-LEVEL
    transmission-scope manifest is the license authority — sources in
    this set reach the model even when their round-2 per-event
    ``llm_transmission_allowed`` flag is stale-False. Callers that omit
    the set keep the historical per-event-flag behavior (the offline
    slice pipeline).

    ``market_context`` (2026-12-10 C4): bounded macro/fundamentals
    structured facts from the runtime's persisted state, passed through
    to the analyzer when supplied; the kwarg is OMITTED (not None) when
    no context exists so legacy analyzers stay untouched."""
    events = tuple(events)
    licensed_sources = (frozenset(llm_licensed_sources)
                        if llm_licensed_sources is not None else None)
    pre_context = tuple(bar_store.history_view(asof_utc))[-30:]
    facts: list[Any] = []
    inferences: list[str] = []
    contradictions: list[str] = []
    unknowns: list[str] = []
    outcomes: list[Any] = []
    transmission: dict[str, str] = {}
    prompted: list[Any] = []
    for event in events:
        if licensed_sources is not None:
            permitted = event.source_id in licensed_sources
        else:
            permitted = bool(getattr(event, "llm_transmission_allowed",
                                     False))
        if not permitted:
            transmission[event.source_id] = "REFUSED"
            continue
        transmission[event.source_id] = "PROMPTED"
        extra = ({"market_context": market_context}
                 if market_context is not None else {})
        try:
            response = llm.analyze(event, pre_context_bars=pre_context, **extra)
        except RealLLMRefused as exc:
            if on_bad_reply is None or exc.reason != "REPLY_UNPARSABLE":
                raise
            on_bad_reply(event.event_id)
            unknowns.append(f"No valid reply for event {event.event_id}")
            continue
        outcome = response.payload
        outcomes.append(outcome)
        prompted.append(event)
        facts.extend(outcome.facts)
        inferences.extend(outcome.inferences)
        contradictions.extend(outcome.contradicting_evidence)
        unknowns.extend(outcome.unknowns)

    if on_bad_reply is not None and not outcomes:
        raise RealLLMRefused("REPLY_UNPARSABLE", "no valid outcomes")

    # ---- per-asset aggregation with conflict detection ----------------------
    votes: dict[str, dict[str, list[str]]] = {s: {} for s in symbols}
    confidences: dict[str, list[float]] = {s: [] for s in symbols}
    for outcome in outcomes:
        for asset in outcome.impact_targets:
            if asset not in votes:
                continue
            direction = outcome.impact_direction
            votes[asset].setdefault(str(direction.value)
                                    if hasattr(direction, "value")
                                    else str(direction), []).append(
                outcome.event_id)
            confidences[asset].append(float(outcome.confidence))

    conflicts: list[ConflictFlag] = []
    impacts: list[AssetImpact] = []
    for asset in symbols:
        directions = votes[asset]
        non_neutral = {d: ids for d, ids in directions.items()
                       if d not in ("NEUTRAL",)}
        if len(non_neutral) >= 2:
            conflicts.append(ConflictFlag(
                topic=f"{asset} direction",
                sources=tuple(sorted({o.event_id.split("|")[0]
                                      for o in outcomes
                                      if asset in o.impact_targets})),
                detail=f"sources disagree on {asset}: "
                       + ", ".join(f"{d} ({len(ids)})" for d, ids
                                   in sorted(non_neutral.items(),
                                             key=lambda kv: -len(kv[1])))))
        chosen = max(directions.items(), key=lambda kv: len(kv[1]))[0] \
            if directions else "NEUTRAL"
        impacted = [o for o in outcomes if asset in o.impact_targets]
        rationale = (f"{len(impacted)} licensed outcome(s) vote; "
                     f"majority direction {chosen}")
        if len(non_neutral) >= 2:
            rationale += " — CONFLICT carried, not averaged away"
        impacts.append(AssetImpact(
            asset=asset,
            direction=chosen,
            confidence=(sum(confidences[asset]) / len(confidences[asset])
                        if confidences[asset] else 0.0),
            rationale=rationale,
            source_ids=tuple(sorted({p.source_id for p in prompted})),
        ))

    # disclosed unknowns: licensed-but-absent categories are visible gaps
    cited = sorted({p.source_id for p in prompted})
    if not any(getattr(p, "category", None) is not None and
               str(getattr(p, "category")) == "INTERNATIONAL"
               for p in prompted):
        unknowns.append("no licensed international source contributed to "
                        "this assessment")
    # honesty by provenance (2026-12-09 §6 real runs): the sim-era line
    # would claim real DeepSeek outcomes are simulated — it only belongs
    # to assessments whose outcomes carry no REAL_LLM_API record
    if not any(str(getattr(o, "run_mode", "")) == "REAL_LLM_API"
               for o in outcomes):
        unknowns.append("all inputs are offline-simulated or recorded "
                        "fixtures until real-source grants activate")

    market_read = (
        f"Synthesis over {len(outcomes)} licensed outcome(s) from "
        f"{', '.join(cited) or 'no sources'}: majority per-asset read "
        + ", ".join(f"{i.asset}={i.direction}" for i in impacts) + ".")
    assessment_id = canonical_digest({
        "locked_at": asof_utc.isoformat(),
        "events": [o.event_id for o in outcomes],
        "impacts": [(i.asset, i.direction) for i in impacts],
    })
    return UnifiedAssessment(
        assessment_id=assessment_id,
        locked_at=asof_utc,
        sources_cited=tuple(cited),
        market_read=market_read,
        asset_impacts=tuple(impacts),
        conflicts=tuple(conflicts),
        facts=tuple(facts),
        inferences=tuple(inferences),
        contradictions=tuple(contradictions),
        unknowns=tuple(unknowns),
        llm_transmission_evidence=transmission,
        outcomes=tuple(outcomes),
    )


def score_aftermath(assessment: UnifiedAssessment, bar_store: MinuteBarStore,
                    *, asof_utc: dt.datetime) -> AftermathVerdict:
    """Score ONLY bars delivered at/after ``locked_at`` — pre-lock
    movement is context, never predictive success. Zero post-lock bars →
    honest PENDING (zero denominator, never fabricated agreement)."""
    lock = assessment.locked_at
    post_lock = [b for b in bar_store.history_view(asof_utc)
                 if b.ts_event_utc >= lock]
    if not post_lock:
        return AftermathVerdict(
            status="PENDING", scored_bars=0, agree=0, disagree=0,
            detail="no post-lock bars delivered yet — PENDING, not scored")
    per_asset_first: dict[str, Decimal] = {}
    per_asset_last: dict[str, Decimal] = {}
    for bar in post_lock:
        if bar.asset_id not in per_asset_first:
            per_asset_first[bar.asset_id] = bar.close
        per_asset_last[bar.asset_id] = bar.close
    agree = disagree = scored = 0
    for impact in assessment.asset_impacts:
        asset = impact.asset
        if asset not in per_asset_first or asset not in per_asset_last:
            continue
        scored += 1
        move_up = per_asset_last[asset] > per_asset_first[asset]
        move_down = per_asset_last[asset] < per_asset_first[asset]
        direction = str(getattr(impact.direction, "value", impact.direction))
        if direction == "BULLISH" and move_up:
            agree += 1
        elif direction == "BEARISH" and move_down:
            agree += 1
        elif direction == "NEUTRAL":
            agree += 1 if not (move_up or move_down) else 0
        else:
            disagree += 1
    return AftermathVerdict(
        status="SCORED", scored_bars=scored, agree=agree, disagree=disagree,
        detail=f"{agree}/{scored} post-lock asset reads agree "
               f"(lock {lock.isoformat()})")
