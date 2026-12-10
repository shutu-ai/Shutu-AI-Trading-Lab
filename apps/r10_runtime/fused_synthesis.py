"""One-shot fused market synthesis (2026-12-09 ruling §6 + the §8
headline report): replays the persisted bar jsonl into a real
MinuteBarStore, batches the latest LLM-licensed events from the event
store, runs the unified synthesis, and writes
``runtime/assessment_latest.json`` in the SAME payload shape the
runtime writes (assessment_io) — one disk truth, whatever process
produced it.

The REAL path builds the same DeepSeek wiring as the runtime's
_build_real_llm: the operator activation document + the ONE shared
global budget ledger. Every call is booked there like any other.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from apps.r10_runtime.assessment_io import assessment_payload
from apps.r10_runtime.runtime import _LLM_LICENSED_SOURCES, _DEFAULT_SYMBOLS
from trading_lab.contracts.events import MarketBar
from trading_lab.data.bars_r10 import MinuteBarStore, canonical_interval
from trading_lab.data.event_store import EventStore

__all__ = ["load_bar_store", "load_licensed_texts", "run_fused_synthesis"]


def load_bar_store(state_root: Any) -> tuple[MinuteBarStore, int]:
    """Replay ``stream/bars/<date>.jsonl`` (the runtime's persistence)
    into a fresh in-memory store — the technical context for synthesis
    even in a process where no collector ever ran. Returns the store
    and the count of rows that FAILED contract validation (legacy
    10-field rows written before the writer carried adjustment/quality
    stay audit-only — counted, never silently dropped)."""
    store = MinuteBarStore()
    skipped = 0
    bars_dir = Path(state_root.resolve("stream/bars"))
    if not bars_dir.is_dir():
        return store, skipped
    for path in sorted(bars_dir.glob("*.jsonl")):
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    if isinstance(row, dict) and "interval" in row:
                        row["interval"] = canonical_interval(
                            str(row["interval"]))
                    bar = MarketBar.model_validate_json(json.dumps(row))
                except Exception:
                    skipped += 1
                    continue
                store.append(bar)
    return store, skipped


def load_licensed_texts(state_root: Any) -> dict[tuple[str, str], str]:
    """The runtime's persisted (source_id, url) → licensed-text map —
    empty when the running process never persisted one."""
    path = Path(state_root.resolve("runtime/licensed_texts.json"))
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    out: dict[tuple[str, str], str] = {}
    for key, text in (payload.get("texts") or {}).items():
        sid, _, url = str(key).partition("|")
        if sid and url:
            out[(sid, url)] = str(text)
    return out


class _TextEnriched:
    """Passes the event's persisted licensed text into analyzers that
    accept it (parity with the runtime's enrichment wrapper)."""

    def __init__(self, inner: Any,
                 texts: dict[tuple[str, str], str]) -> None:
        self._inner = inner
        self._texts = texts

    def analyze(self, event: Any, *, pre_context_bars: Any,
                market_context: Any = None) -> Any:
        licensed = self._texts.get(
            (str(event.source_id), str(event.source_url)))
        try:
            return self._inner.analyze(event,
                                       pre_context_bars=pre_context_bars,
                                       licensed_text=licensed,
                                       market_context=market_context)
        except TypeError:
            return self._inner.analyze(event,
                                       pre_context_bars=pre_context_bars)


def load_market_context(state_root: Any,
                        *, max_series: int = 12) -> dict[str, Any] | None:
    """Bounded macro/fundamentals context for the synthesis prompt
    (C4, 2026-12-10: the runtime already collects and persists BLS/BEA
    structured facts + fundamentals, but they never reached the LLM —
    data present in the store is not data consumed by the business).

    Per macro series ONLY the latest row travels (bounded batches
    discipline — macro_latest.json alone is ~12MB on disk), each entry
    carrying its source, series label, retrieved instant and the
    CURRENT_VINTAGE pit restriction so the model cannot mistake a
    revised value for a point-in-time fact. Inputs absent from disk are
    listed under ``absent`` — never padded, never fabricated. Returns
    None when the runtime holds no context at all (no kwarg is then
    passed, keeping existing callers unchanged)."""
    runtime_dir = Path(str(getattr(state_root, "path", state_root))) \
        / "runtime"
    macro_path = runtime_dir / "macro_latest.json"
    fundamentals_path = runtime_dir / "fundamentals_latest.json"
    macro_facts: list[dict[str, Any]] = []
    absent: list[str] = []
    try:
        macro_doc = json.loads(
            macro_path.read_text(encoding="utf-8")) if macro_path.exists() \
            else None
    except (OSError, ValueError):
        macro_doc = None
    if isinstance(macro_doc, dict):
        for source_id, series_map in sorted(macro_doc.items()):
            if not isinstance(series_map, dict):
                continue
            for series_label, doc in sorted(series_map.items()):
                if len(macro_facts) >= max_series:
                    break
                rows = doc.get("rows") if isinstance(doc, dict) else None
                if not rows:
                    continue
                entry: dict[str, Any] = {
                    "source": str(source_id),
                    "series": str(series_label),
                    "retrieved_utc": str(doc.get("retrieved_utc", "")),
                    "pit_restriction": str(doc.get("pit_restriction", "")),
                }
                latest = rows[-1]
                if isinstance(latest, dict):
                    entry["latest_period"] = str(
                        latest.get("TimePeriod",
                                   latest.get("period", "")))
                    entry["latest_values"] = {
                        str(k): str(v)[:60]
                        for k, v in list(latest.items())[:4]
                        if str(k) not in ("TimePeriod", "period")}
                macro_facts.append(entry)
    else:
        absent.append("macro")
    if not fundamentals_path.exists():
        absent.append("fundamentals")
    if not macro_facts:
        return None   # no facts at all → no kwarg, no all-absent noise
    context: dict[str, Any] = {"macro_facts": macro_facts}
    if absent:
        context["absent"] = [a for a in absent if a != "macro"]
    return context


def run_fused_synthesis(*, state_root: Any, now: dt.datetime,
                        llm: Any = None,
                        activation_path: str | None = None,
                        symbols: tuple[str, ...] = _DEFAULT_SYMBOLS,
                        max_events: int = 8) -> Any:
    """One fused synthesis over the current store + bars. ``llm`` is
    injected in tests; the default builds the REAL DeepSeek analyzer on
    the shared global ledger (identical wiring to the runtime)."""
    from src.trading_lab.intel.synthesis import run_unified_synthesis

    store = EventStore(state_root.resolve("sources/events.json"))
    events = store.effective_view(now)
    licensed = [e for e in events
                if getattr(e, "source_id", None) in _LLM_LICENSED_SOURCES
                and hasattr(e, "event_id")]
    batch = sorted(licensed,
                   key=lambda e: e.published_at.value)[-max_events:]
    if not batch:
        raise RuntimeError(
            "NO_LICENSED_EVENTS: the event store holds no LLM-licensed "
            "events — nothing fused, nothing sent, nothing booked")
    bar_store, _legacy_skipped = load_bar_store(state_root)
    analyzer: Any = llm
    if analyzer is None:
        from src.trading_lab.intel.real_llm_adapter import (
            GLOBAL_LLM_STATE_DIR, RealLLMAnalyzer)
        from apps.llm_gateway.deepseek_client import (
            CostedDeepSeekClient, load_activation)
        path = activation_path or str(_DEFAULT_ACTIVATION)
        activation = load_activation(path)
        client = CostedDeepSeekClient(
            activation,
            call_log_path=GLOBAL_LLM_STATE_DIR / "llm_calls.jsonl",
            budget_db_path=GLOBAL_LLM_STATE_DIR / "budget.sqlite3",
            max_output_tokens=1024)
        analyzer = RealLLMAnalyzer(client,
                                   licensed_sources=_LLM_LICENSED_SOURCES)
    enriched = _TextEnriched(analyzer, load_licensed_texts(state_root))
    assessment = run_unified_synthesis(
        events=batch, bar_store=bar_store, llm=enriched, asof_utc=now,
        symbols=symbols, llm_licensed_sources=_LLM_LICENSED_SOURCES,
        market_context=load_market_context(state_root))
    out_path = state_root.resolve("runtime/assessment_latest.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(assessment_payload(assessment),
                              sort_keys=True, default=str),
                   encoding="utf-8")
    tmp.replace(out_path)
    return assessment


_DEFAULT_ACTIVATION = (Path(__file__).resolve().parents[2] / "configs"
                       / "provider_activation_r10.yaml")
