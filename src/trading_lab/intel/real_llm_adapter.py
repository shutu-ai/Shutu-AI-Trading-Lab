"""Real DeepSeek synthesis path (AUTH-B-R10, directive §5).

Adapts the ``CostedDeepSeekClient`` (shared global budget ledger) to the
synthesis pipeline's ``analyze(event, *, pre_context_bars)`` protocol:

- **Scope gate BEFORE the cache** (Review Focus 5): an event whose
  ``llm_transmission_allowed`` is False refuses ``LLM_SCOPE_REFUSED``
  before ``complete()`` is called — an unlicensed event never reaches the
  model OR the licensed-event reply cache.
- **Fed-only prompt content**: the event's licensed metadata
  (source/category/credibility/timestamps/license scope/entities), the
  OPTIONAL licensed text the caller explicitly passes (e.g. the Fed RSS
  title/description from the fetch cycle), and a NUMERIC pre-context bar
  summary (per-symbol last/mean close). Unlicensed sources' content,
  account data and raw vendor dumps never enter a prompt.
- **REAL record layer**: the sim pipeline's ``AnalysisOutcome`` schema is
  the OFFLINE_SIMULATION record layer (``RunMode``/``EvidenceGrade`` have
  SIM-only members). A real analysis therefore returns
  :class:`RealAnalysisRecord` — duck-compatible with what the synthesis
  consumes, carrying ``run_mode=REAL_LLM_API`` /
  ``evidence_grade=REAL_API_DOCUMENTED`` and the real model id, and NEVER
  a simulation label. A real call is never disguised as a sim record.
- **Strict reply contract**: the model must reply with one JSON object;
  anything unparsable or out-of-contract refuses ``REPLY_UNPARSABLE`` —
  the call still went out, so the client's conservative estimate stays
  booked (spend honesty; no silent free retry).
- **One shared ledger**: real calls book into the client's budget DB; the
  runtime wires it to :data:`GLOBAL_LLM_STATE_DIR` (``C:\\shutu\\state\\llm``)
  — the SAME ledger the R5-R7 cycles use, never a second real ledger.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "GLOBAL_LLM_STATE_DIR", "REPO_ACTIVATION_PATH", "RealAnalysisRecord",
    "RealLLMAnalyzer", "RealLLMRefused", "RealLLMResponse",
]

# directive §5: one shared global budget ledger — same dir as R5-R7
GLOBAL_LLM_STATE_DIR = Path(r"C:\shutu\state\llm")
REPO_ACTIVATION_PATH = (Path(__file__).resolve().parents[3]
                        / "configs" / "provider_activation_r10.yaml")

_DIRECTIONS = frozenset({"BULLISH", "BEARISH", "NEUTRAL", "UNCERTAIN"})
_HORIZONS = frozenset({"INTRADAY", "DAYS", "WEEKS"})
_FACT_KINDS = frozenset({"OBSERVED_EVENT", "OBSERVED_BAR", "DERIVED"})

_REQUIRED_REPLY_KEYS = ("analysis_id", "rationale", "facts", "inferences",
                        "impact_direction", "impact_targets", "impact_horizon",
                        "confidence", "contradicting_evidence", "unknowns")


class RealLLMRefused(RuntimeError):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


@dataclass(frozen=True)
class RealAnalysisRecord:
    """One REAL model analysis — the honest record layer (no SIM labels).

    Duck-compatible with the fields the synthesis consumes from the sim
    pipeline's outcome (facts/inferences/contradicting_evidence/unknowns/
    impact_targets/impact_direction/confidence/event_id)."""

    analysis_id: str
    event_id: str
    category: str
    facts: tuple[dict[str, str], ...]
    inferences: tuple[str, ...]
    rationale: str
    impact_direction: str
    impact_targets: tuple[str, ...]
    impact_horizon: str
    confidence: float
    contradicting_evidence: tuple[str, ...]
    unknowns: tuple[str, ...]
    aftermath_horizon_minutes: int
    analysis_generated_at: dt.datetime
    dataset_class: str
    run_mode: str = "REAL_LLM_API"
    evidence_grade: str = "REAL_API_DOCUMENTED"
    model: str = "deepseek-chat"


@dataclass(frozen=True)
class RealLLMResponse:
    payload: RealAnalysisRecord
    actual_cost: Decimal
    tokens: tuple[int, int]


class RealLLMAnalyzer:
    """The real-LLM twin of :class:`~trading_lab.intel.sim_llm.SimLLM`."""

    def __init__(self, client: Any, *,
                 now: Any = None,
                 licensed_sources: frozenset[str] | None = None) -> None:
        self._client = client
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        # 2026-12-09 ruling §6: the FIELD-LEVEL transmission-scope
        # manifest may license a source whose round-2 per-event flag is
        # stale-False — callers deriving this set from
        # transmission_scope.TRANSMISSION_SCOPES keep one license truth
        self._licensed_sources = licensed_sources

    def analyze(self, event: Any, *, pre_context_bars: tuple[Any, ...],
                licensed_text: str | None = None,
                market_context: Any = None) -> RealLLMResponse:
        # scope gate FIRST — before the client's licensed-event cache
        manifest_licensed = (
            self._licensed_sources is not None
            and event.source_id in self._licensed_sources)
        if not manifest_licensed and \
                not getattr(event, "llm_transmission_allowed", False):
            raise RealLLMRefused(
                "LLM_SCOPE_REFUSED",
                f"event {event.event_id} from {event.source_id} is not "
                "licensed for LLM transmission — nothing sent, nothing "
                "cached")
        prompt = self._build_prompt(event, pre_context_bars, licensed_text,
                                    market_context=market_context)
        reply_text = self._client.complete(prompt)
        record = self._parse_reply(reply_text, event)
        return RealLLMResponse(payload=record,
                               actual_cost=self._client.spent_usd,
                               tokens=(-1, -1))

    # -- internals ---------------------------------------------------------------

    def _build_prompt(self, event: Any, bars: tuple[Any, ...],
                      licensed_text: str | None,
                      market_context: Any = None) -> dict[str, Any]:
        by_symbol: dict[str, list[Any]] = {}
        for bar in bars:
            by_symbol.setdefault(str(bar.asset_id), []).append(bar)
        bar_summary: list[dict[str, Any]] = []
        for symbol, symbol_bars in sorted(by_symbol.items()):
            closes = [float(bar.close) for bar in symbol_bars]
            bar_summary.append({
                "symbol": symbol,
                "bars": len(symbol_bars),
                "last_close": closes[-1],
                "mean_close": round(sum(closes) / len(closes), 4),
                "last_ts_utc":
                    symbol_bars[-1].ts_event_utc.isoformat(),
            })
        event_block: dict[str, Any] = {
            "content_hash": str(event.content_fingerprint),
            "event_id": str(event.event_id),
            "source_id": str(event.source_id),
            "source_url": str(event.source_url),
            "category": _value_of(event.category),
            "credibility": str(event.credibility),
            "published_at_utc": event.published_at.value.isoformat(),
            "actual_available_at_utc":
                event.actual_available_at.value.isoformat(),
            "license_scope": str(event.license_scope),
            "entities_assets": [_value_of(a) for a in event.entities_assets],
            "entities_countries": list(event.entities_countries),
        }
        if licensed_text is not None:
            # ONLY the licensed text the caller explicitly passes (e.g.
            # the Fed RSS title/description) — never third-party bodies
            event_block["licensed_text"] = str(licensed_text)
        prompt = {
            "task": (
                "Analyze this licensed public market event for a research "
                "journal. Respond with ONLY one JSON object matching the "
                "response_contract (no prose, no markdown)."),
            "event": event_block,
            "pre_context_bars": bar_summary,
            "response_contract": {
                "format": "r10_compact_v1",
                "limits": (
                    "Minified JSON, under 450 tokens. Short analysis_id, "
                    "one sentence rationale. facts: 0-2 items. inferences, "
                    "contradicting_evidence, unknowns: arrays of 0-2 short "
                    "strings each. impact_targets: array of symbols. "
                    "Use [] if absent. Never copy input blocks."),
                "required_keys": list(_REQUIRED_REPLY_KEYS),
                "impact_direction": sorted(_DIRECTIONS),
                "impact_horizon": sorted(_HORIZONS),
                "facts_item": {"statement": "str", "kind": sorted(_FACT_KINDS),
                               "evidence_ref": "str"},
                "confidence": "float in [0.0, 1.0]",
                "notes": (
                    "facts are OBSERVED facts with evidence refs; "
                    "inferences may be uncertain; unknowns disclose what "
                    "the input does not determine"),
            },
        }
        # C4 (2026-12-10): bounded macro/fundamentals structured facts
        # from the runtime's persisted state — absent keys stay absent,
        # the block never fabricates context
        if market_context:
            prompt["market_context"] = dict(market_context)
        return prompt

    def _parse_reply(self, reply_text: str,
                     event: Any) -> RealAnalysisRecord:
        # the model often wraps JSON in markdown fences despite the
        # contract — strip them before the strict parse (found on the
        # first real call, 2026-12-08; §6 真实运行驱动修复)
        text = reply_text.strip()
        if text.startswith("```"):
            first_newline = text.find("\n")
            if first_newline != -1 and text.rstrip().endswith("```"):
                text = text[first_newline + 1:].rstrip()
                if text.endswith("```"):
                    text = text[:-3].rstrip()
        try:
            data = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise RealLLMRefused(
                "REPLY_UNPARSABLE", "missing or invalid JSON") from exc
        if not isinstance(data, dict) or \
                any(key not in data for key in _REQUIRED_REPLY_KEYS):
            missing = [key for key in _REQUIRED_REPLY_KEYS
                       if not isinstance(data, dict) or key not in data]
            raise RealLLMRefused(
                "REPLY_UNPARSABLE",
                f"reply contract violated, missing/invalid: {missing}")
        direction = str(data["impact_direction"])
        horizon = str(data["impact_horizon"])
        if direction not in _DIRECTIONS:
            raise RealLLMRefused(
                "REPLY_UNPARSABLE",
                f"impact_direction {direction!r} outside the contract")
        if horizon not in _HORIZONS:
            raise RealLLMRefused(
                "REPLY_UNPARSABLE",
                f"impact_horizon {horizon!r} outside the contract")
        for key in ("analysis_id", "rationale"):
            if not isinstance(data[key], str) or not data[key].strip():
                raise RealLLMRefused("REPLY_UNPARSABLE", f"invalid {key}")
        for key in ("impact_targets", "inferences", "contradicting_evidence", "unknowns"):
            if not isinstance(data[key], list) or not all(
                    isinstance(v, str) and v.strip() for v in data[key]):
                raise RealLLMRefused("REPLY_UNPARSABLE", f"invalid {key}")
        if not isinstance(data["facts"], list):
            raise RealLLMRefused("REPLY_UNPARSABLE", "invalid facts")
        confidence = data["confidence"]
        if type(confidence) not in (int, float):
            raise RealLLMRefused("REPLY_UNPARSABLE", "invalid confidence")
        if not 0.0 <= confidence <= 1.0:
            raise RealLLMRefused(
                "REPLY_UNPARSABLE",
                f"confidence {confidence} outside [0, 1]")
        facts: list[dict[str, str]] = []
        for item in data["facts"]:
            if (not isinstance(item, dict)
                    or not all(isinstance(item.get(k), str) and item[k].strip()
                               for k in ("kind", "statement", "evidence_ref"))
                    or item["kind"] not in _FACT_KINDS):
                raise RealLLMRefused(
                    "REPLY_UNPARSABLE",
                    "a fact item violates the contract "
                    "(statement/kind/evidence_ref required)")
            facts.append({"statement": str(item["statement"]),
                          "kind": str(item["kind"]),
                          "evidence_ref": str(item["evidence_ref"])})

        return RealAnalysisRecord(
            analysis_id=str(data["analysis_id"]),
            event_id=str(event.event_id),
            category=_value_of(event.category),
            facts=tuple(facts),
            inferences=tuple(data["inferences"]),
            rationale=str(data["rationale"]),
            impact_direction=direction,
            impact_targets=tuple(data["impact_targets"]),
            impact_horizon=horizon,
            confidence=float(confidence),
            contradicting_evidence=tuple(
                data["contradicting_evidence"]),
            unknowns=tuple(data["unknowns"]),
            aftermath_horizon_minutes=30,
            analysis_generated_at=self._now(),
            dataset_class=_value_of(event.dataset_class),
            model=self._client.model,
        )


def _value_of(value: Any) -> str:
    return str(getattr(value, "value", value))
