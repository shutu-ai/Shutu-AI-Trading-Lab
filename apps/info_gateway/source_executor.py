"""B-line per-source executor framework.

One executor per information source, each carrying its OWN
authorization identity, rate gate and persisted day budget:

- **Identity separation (fail-closed)**: an executor without an
  activation identity refuses (`SOURCE_NOT_AUTHORIZED`); produced events
  whose ``source_id`` differs from the executor's own identity refuse
  the WHOLE batch (`SOURCE_IDENTITY_MISMATCH`) — the real GDELT executor
  can never carry the ``gdelt_sim`` identity, and vice versa.
- **Rate gates**: a source polled sooner than its declared minimum
  interval refuses (`RATE_LIMIT_EXCEEDED`) — callers reschedule.
- **Day budgets**: wire intents are counted per UTC day per source in
  the persisted ledger (reload-before-read); the cap refuses BEFORE the
  wire. Failed fetches consume budget exactly like successes.
- **Converter isolation**: one malformed item is counted
  (``conversion_refused``) and skipped — a batch never crashes on it.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from apps.info_gateway.fetch_ledger import SourceFetchLedger
from apps.info_gateway.source_authorization import SourceAuthorization

__all__ = ["BlockedSource", "FetchStats", "FetchResult", "SourceExecutor",
           "SourceRateGate", "build_executors"]


class ExecutorRefused(RuntimeError):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


@dataclass(frozen=True)
class SourceRateGate:
    min_interval_s: float
    daily_cap: int


@dataclass(frozen=True)
class FetchStats:
    requests_spent: int
    items: int
    converted: int
    conversion_refused: int


@dataclass(frozen=True)
class FetchResult:
    events: tuple[Any, ...]
    stats: FetchStats


class SourceExecutor:
    def __init__(self, source_id: str, *,
                 authorization: SourceAuthorization | None,
                 fetch: Callable[[Mapping[str, Any]], list[Mapping[str, Any]]],
                 convert: Callable[[Mapping[str, Any]], Any],
                 rate: SourceRateGate,
                 clock: Callable[[], dt.datetime],
                 ledger: SourceFetchLedger,
                 sleep: Callable[[float], None] | None = None) -> None:
        self.source_id = source_id
        self._authorization = authorization
        self.authorized = authorization is not None
        self._fetch = fetch
        self._convert = convert
        self._rate = rate
        self._clock = clock
        self._ledger = ledger
        self._sleep = sleep or (lambda s: None)
        self._last_wire: dt.datetime | None = None

    def fetch_page(self, params: Mapping[str, Any]) -> FetchResult:
        auth = self._authorization
        if auth is None:
            raise ExecutorRefused(
                "SOURCE_NOT_AUTHORIZED",
                f"{self.source_id!r} has no authorization record — refusing "
                "(a bare string is never an authorization)")
        if self._fetch is _no_fetcher:
            # a no-fetcher executor CANNOT wire — refuse before any gate
            # consumes budget (2026-12-09 directive §6: yesterday edgar
            # burned its whole day cap on refusal ticks)
            raise ExecutorRefused(
                "NO_FETCHER_WIRED",
                "this executor has no fetch callable wired — a wire intent "
                "must never be spent against a stub")
        if auth.source_id != self.source_id:
            raise ExecutorRefused(
                "SOURCE_IDENTITY_MISMATCH",
                f"authorization binds {auth.source_id!r} but this executor "
                f"is {self.source_id!r} — sim and real provenance must "
                "never mix")
        now = self._clock()
        if now.tzinfo is None:
            raise ExecutorRefused(
                "NAIVE_CLOCK", "executor clock must be timezone-aware")
        auth.validate(now)   # window + revocation, EVERY fetch
        day = now.astimezone(dt.timezone.utc).date()
        if self._ledger.count(day, self.source_id) >= self._rate.daily_cap:
            raise ExecutorRefused(
                "DAILY_BUDGET_EXHAUSTED",
                f"{self._ledger.count(day, self.source_id)} wire intents "
                f"already spent on {day.isoformat()}; cap "
                f"{self._rate.daily_cap}")
        if self._last_wire is not None:
            elapsed = (now - self._last_wire).total_seconds()
            if elapsed < self._rate.min_interval_s:
                raise ExecutorRefused(
                    "RATE_LIMIT_EXCEEDED",
                    f"{self.source_id!r} polled {elapsed:.1f}s after the "
                    f"last wire intent; minimum interval "
                    f"{self._rate.min_interval_s:.0f}s")
        # wire intent: a failed fetch consumes budget like a success
        self._ledger.bump(day, self.source_id)
        self._last_wire = now
        items = self._fetch(params)
        events: list[Any] = []
        refused = 0
        for item in items:
            try:
                events.append(self._convert(item))
            except Exception:
                refused += 1
        for event in events:
            if getattr(event, "source_id", None) != self.source_id:
                raise ExecutorRefused(
                    "SOURCE_IDENTITY_MISMATCH",
                    f"converter produced source_id "
                    f"{getattr(event, 'source_id', None)!r} for executor "
                    f"{self.source_id!r} — sim and real provenance must "
                    "never mix (whole batch refused)")
        return FetchResult(
            events=tuple(events),
            stats=FetchStats(requests_spent=1, items=len(items),
                             converted=len(events),
                             conversion_refused=refused))


class BlockedSource:
    """A source registered but NOT yet authorized: every fetch refuses —
    honest visibility in coverage, zero wire activity."""

    def __init__(self, source_id: str, detail: str) -> None:
        self.source_id = source_id
        self.authorized = False
        self._detail = detail

    def fetch_page(self, params: Mapping[str, Any]) -> FetchResult:
        raise ExecutorRefused("SOURCE_NOT_AUTHORIZED",
                              f"{self.source_id!r}: {self._detail}")


def _no_fetcher(params: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raise ExecutorRefused(
        "NO_FETCHER_WIRED",
        "this executor has no fetch callable wired — a wire intent must "
        "never be spent against a stub (wire the real fetcher or inject "
        "offline items)")


def build_executors(state_root, *,
                    authorizations: Mapping[str, SourceAuthorization],
                    clock: Callable[[], dt.datetime] | None = None,
                    sleep: Callable[[float], None] | None = None,
                    fetchers: Mapping[str, Callable[[Mapping[str, Any]],
                                                    list[Mapping[str, Any]]]]
                    | None = None,
                    ) -> dict[str, Any]:
    """The Round-3 source matrix. Rates per AUTH-INFO-SOURCES draft; DAY
    CAPS per directive §4 (superseding the draft): fed 400, gdelt 100,
    edgar 100 — all wire intents incl. failures. ``clock``/``sleep`` are
    injectable (the runtime injects its own clock; the default is the
    UTC wall clock). ``fetchers`` binds the REAL per-source fetchers;
    without one the executor's fetch REFUSES (NO_FETCHER_WIRED) — never
    a silent stub."""
    ledger = SourceFetchLedger(state_root)
    clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))  # noqa: E731
    sleep = sleep or (lambda s: None)  # noqa: E731
    fetchers = fetchers or {}

    def wired(source_id: str, rate: SourceRateGate, convert):
        return SourceExecutor(
            source_id, authorization=authorizations.get(source_id),
            fetch=fetchers.get(source_id, _no_fetcher),
            convert=convert, rate=rate, clock=clock, ledger=ledger,
            sleep=sleep)

    executors: dict[str, Any] = {
        "fed_press": wired("fed_press", SourceRateGate(60, 400),
                           _fed_convert),
        "gdelt_doc": wired("gdelt_doc", SourceRateGate(5, 100),
                           _gdelt_real_convert),
        "edgar": wired("edgar", SourceRateGate(0.2, 100),
                       _edgar_convert),
        # §5 (2026-12-09): structured XBRL fundamentals — a slow daily
        # cadence; the fetcher binds one pool company's CIK per instance
        "edgar_xbrl": wired("edgar_xbrl", SourceRateGate(60, 100),
                            _edgar_xbrl_passthrough),
        # 2026-12-09 batch §6: BLS public macro series (CPI, payrolls,
        # unemployment, hourly earnings) — structured facts, 12 h poll,
        # 20/day per the BLS authorization record
        "bls_bd": wired("bls_bd", SourceRateGate(60, 20),
                        _macro_facts_passthrough("bls_bd")),
        # BEA NIPA macro series (GDP, PCE, price indexes, personal
        # income, saving rate) — structured facts, daily poll
        "bea_api": wired("bea_api", SourceRateGate(60, 100),
                         _macro_facts_passthrough("bea_api")),
    }
    for source_id, detail in (
            ("alpaca_news", "Alpaca News license check pending "
             "(AUTH-B-SCOPE scope review)"),):
        executors[source_id] = BlockedSource(source_id, detail)
    return executors


def _fed_convert(item: Mapping[str, Any]):
    from apps.info_gateway.adapters_r10 import fed_press_to_market_event

    return fed_press_to_market_event(item)


def _gdelt_real_convert(item: Mapping[str, Any]):
    from apps.info_gateway.adapters_r10 import gdelt_doc_to_market_event

    # REAL gdelt: the sim identity never passes the executor's gate
    return gdelt_doc_to_market_event(item, source_id="gdelt_doc")


def _edgar_convert(item: Mapping[str, Any]):
    from apps.info_gateway.adapters_r10 import edgar_filing_to_market_event

    return edgar_filing_to_market_event(item)


class _XbrlFactsDoc(dict):
    """A structured-facts doc rides the fetch path WITHOUT being a
    MarketEvent: a dict body plus attribute view, so the executor's
    provenance gate (``getattr(event, "source_id")``) can bind it to
    its source (2026-12-09 ruling §3 — found live: the bare dict was
    identity-refused and the fundamentals layer starved)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _edgar_xbrl_passthrough(item: Mapping[str, Any]):
    """The XBRL facts doc is consumed by the fundamentals layer, not
    converted to MarketEvents — pass it through with provenance
    stamped (a NEW doc object; the fetched item is never mutated)."""
    doc = _XbrlFactsDoc(item)
    doc.setdefault("source_id", "edgar_xbrl")
    return doc


def _macro_facts_passthrough(source_id: str):
    """BLS/BEA structured macro-facts docs (2026-12-09 batch §6): the
    same fundamentals-layer path as edgar_xbrl — provenance-stamped
    dicts, never forced into MarketEvents."""
    def convert(item: Mapping[str, Any]):
        doc = _XbrlFactsDoc(item)
        doc.setdefault("source_id", source_id)
        return doc
    return convert
