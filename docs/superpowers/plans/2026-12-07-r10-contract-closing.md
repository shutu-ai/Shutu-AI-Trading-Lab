# R10 契约收口及首个业务闭环 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the four P0/P1 contract defects in the frozen R10 event layer, then build the first end-to-end OFFLINE_SIMULATION business loop (SPY/QQQ sim bars → Fed sim event → gated sim-LLM analysis → market cross-validation → aftermath → evidence registration → Market Intelligence dashboard), plus per-line progress and the three AUTH packages.

**Architecture:** All fixes stay in the data plane (`data/`) and app plane (`apps/`, `cockpit/`); `src/trading_lab/contracts/**` stays byte-for-byte frozen (M3 identity scope). The vertical slice is a library package `trading_lab.intel` wired by one entry script; every state write goes through a new `DevStateRoot` gate that refuses production roots, traversal, and junction/symlink redirection.

**Tech Stack:** Python 3.13 (worktree `.venv`, parity with CI), pydantic v2 `_Contract` discipline (frozen/strict/closed-world), pytest, existing `EventStore` digest-chain JSONL, existing `cockpit/page.py` render skeleton.

**Spec:** `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` (§4.1/4.3, §9 gate matrix) + the round-2 task book (recorded verbatim in Task 1 as `docs/plans/R10_contract_closing_task_book_20261207.md`; §2 P0 fixes, §5 slice, §8 deliverables govern).

## Global Constraints

- LIVE_TRADING=PROHIBITED; PAPER_WRITE=NOT_AUTHORIZED; Holdout=SEALED. No real broker/budget/production touch, ever, in any task.
- No new real network access: every module is offline/deterministic; "sim" sources never masquerade as real.
- `src/trading_lab/contracts/**` byte-for-byte unchanged (verify `git diff --stat -- src/trading_lab/contracts` is empty before each gate commit). Data layer (`src/trading_lab/data/**`) must not import oms/brokers/risk (checked by `scripts/check_architecture.py`).
- All statuses honest: local BLOCKED_ENV (the 3 known isolated-child tests) never labeled PASS; zero denominators → INCONCLUSIVE; simulation artifacts always carry the literal label `OFFLINE_SIMULATION`.
- Tests run in the worktree venv: `.venv/Scripts/python.exe -m pytest …` (Python 3.13.15; CI runs 3.13). Never install into global Python. Trust pytest exit codes (redirected output loses the "N passed" tail line on this machine).
- Full-suite runs rewrite 3 committed M2 evidence logs (pid churn) — `git checkout --` them before any commit.
- Production freeze `e3cb183` untouched; no push, no merge, no deploy. Each stage gate ends at `USER_PENDING`.
- Commit format `<type>(r10): <description>`; one commit per task.

## Review Focus

The five input classes the spec implies but is silent about; each is pinned by a test in its owning task:

1. **Duplicate revision re-delivery** — the same revision event delivered twice must stay DUPLICATE and must not double-supersede or corrupt the chain (Task 2).
2. **Branching revision** — a second revision targeting an already-superseded original would silently overwrite the superseder mapping; it must be refused, not branched (Task 2).
3. **Timezone-naive datetimes** passed straight into admission/PIT helpers must fail loudly, not compare or sort silently (Tasks 1 and 6).
4. **Empty run** — the dashboard generated from a slice run with zero analyses must render honest NOT_STARTED/EMPTY chips, never fabricated rows (Task 12).
5. **Budget cap exhaustion mid-slice** — a refused reservation must surface as a recorded refusal outcome, never a silent skip or a fabricated analysis (Task 9).

---

### Task 1: Round setup — record task book + plan

**Files:**
- Create: `docs/plans/R10_contract_closing_task_book_20261207.md`
- Create: `docs/superpowers/plans/2026-12-07-r10-contract-closing.md` (this file)

**Interfaces:**
- Produces: the in-repo spec every later task argues from.

- [ ] **Step 1: Write the task book verbatim** into `docs/plans/R10_contract_closing_task_book_20261207.md` with a one-line provenance header ("user adjudication, received 2026-12-07").
- [ ] **Step 2: Commit**

```bash
git add docs/plans/R10_contract_closing_task_book_20261207.md docs/superpowers/plans/2026-12-07-r10-contract-closing.md
git commit -m "docs(r10): record round-2 task book + implementation plan"
```

---

### Task 2: P0-A — `effective_view` visibility-first PIT revision resolution

**Files:**
- Modify: `src/trading_lab/data/event_store.py:144-154` (`effective_view` only; `superseded_by()` audit method and `_superseded_by` map stay)
- Test: `tests/r10_events/test_effective_view_pit.py` (new)

**Interfaces:**
- Consumes: existing `EventStore.append`, `MarketEvent.revision_of`, `actual_available_at`.
- Produces: `effective_view(asof_utc: dt.datetime) -> tuple[MarketEvent, ...]` — same signature, corrected semantics: (1) filter to events with `actual_available_at <= asof` (the visible set); (2) supersede only within the visible set: an event drops out iff some *visible* event has `revision_of == its id`; (3) sort by `(actual_available_at, event_id)`.

- [ ] **Step 1: Write failing tests** (all use `build_event`/`vts` from `tests/r10_events/conftest.py`; BASE=2026-12-04T14:30Z):

```python
class TestPitRevisionVisibility:
    def test_before_revision_effective_returns_original(self, store, event_factory):
        # original available BASE+2s; revision of it available BASE+61s
        ...append original, append revision...
        view = store.effective_view(BASE + dt.timedelta(seconds=30))
        assert [e.event_id for e in view] == ["evt-0001"]

    def test_at_revision_effective_returns_revision(self, ...):
        view = store.effective_view(BASE + dt.timedelta(seconds=61))
        assert [e.event_id for e in view] == ["evt-0001-rev1"]

    def test_multilevel_chain_resolved_by_time(self, ...):
        # chain evt-0001 -> rev1 (avail +61s) -> rev2 (avail +121s, revision_of rev1)
        assert at(+30s) == ["evt-0001"]
        assert at(+90s) == ["evt-0001-rev1"]
        assert at(+150s) == ["evt-0001-rev2"]

    def test_reopened_store_same_result(self, tmp_path, event_factory):
        ...append chain in store A; reopen as EventStore(same path); same asof → same ids...

    def test_unrelated_events_unaffected_by_later_revision(self, ...):
        # a second independent event must remain visible at +30s even though
        # the revision of the FIRST event is already ingested
```

- [ ] **Step 2: Run to verify failure** — `.venv/Scripts/python.exe -m pytest tests/r10_events/test_effective_view_pit.py -q` → FAIL (current global-supersede filter hides originals early).
- [ ] **Step 3: Implement** the visible-first algorithm in `effective_view` (no other method changes; update the docstring to state visibility-first semantics).
- [ ] **Step 4: Run task tests + full existing store suite** — `pytest tests/r10_events -q` → PASS (the existing `test_revision_marks_original_superseded` uses asof AFTER revision availability, so it still passes unchanged).
- [ ] **Step 5: Commit** — `fix(r10): PIT revision resolution in effective_view — visible-first supersede (P0-A)`

---

### Task 3: P0-A — refuse illegal cross-source / cross-group / branching revisions

**Files:**
- Modify: `src/trading_lab/data/event_store.py` (`append`: add revision-relation validation; add `IngestStatus.REFUSED_INVALID_REVISION_RELATION`; refusal record carries mismatch reasons)
- Test: `tests/r10_events/test_revision_relations.py` (new)

**Interfaces:**
- Produces: `IngestStatus.REFUSED_INVALID_REVISION_RELATION`; refusal record gains `"reasons"` list with slugs `SOURCE_MISMATCH` / `GROUP_MISMATCH` / `TARGET_ALREADY_SUPERSEDED`.
- Validation (after the existing target-missing check): resolve `target = self._by_id[event.revision_of]`; refuse unless `target.source_id == event.source_id`, `target.dedup_group_id == event.dedup_group_id`, and `event.revision_of` is not already in `self._superseded_by`.

- [ ] **Step 1: Write failing tests**:

```python
class TestIllegalRevisionRefusal:
    def test_cross_source_revision_refused(self, store, event_factory): ...   # revision_of evt-0001, source_id="gdelt"
    def test_cross_group_revision_refused(self, store, event_factory): ...   # same source, different dedup_group_id
    def test_branching_revision_refused(self, store, event_factory): ...     # rev1 then rev2 both -> evt-0001
    def test_legal_chain_still_ingests(self, store, event_factory): ...      # rev2 -> rev1 (same source+group) INGESTED
    def test_refusals_audited_with_reasons_and_file_untouched(self, ...): ...
```

- [ ] **Step 2: Verify FAIL** (cross-source currently silently ingests and overwrites the superseder mapping).
- [ ] **Step 3: Implement** the three checks collecting all reasons per attempt.
- [ ] **Step 4: Verify PASS** — `pytest tests/r10_events -q`.
- [ ] **Step 5: Commit** — `fix(r10): refuse cross-source/cross-group/branching revisions, fail-closed (P0-A)`

---

### Task 4: P0-B — harden `llm_transmission_verdict` (identity, category, pair scope)

**Files:**
- Modify: `src/trading_lab/data/events_r10.py:218-241` (`llm_transmission_verdict` — signature change)
- Modify: `tests/r10_events/test_llm_transmission_gate.py` (migrate to new scope shape + add counterexamples)

**Interfaces:**
- Produces: new signature

```python
def llm_transmission_verdict(
    event: MarketEvent,
    activation: InfoSourceActivation,
    *,
    scope: frozenset[tuple[str, str]],   # allowed (source_id, category) PAIRS
) -> TransmissionVerdict
```

- New fail-closed reasons: `ACTIVATION_SOURCE_MISMATCH` (activation attests a different source than the event carries — the wrong authorization object never passes), `CATEGORY_NOT_IN_SOURCE_ACTIVATION` (event category outside `activation.data_categories`), `PAIR_OUTSIDE_ATTESTED_SCOPE` ((source, category) pair not in runtime scope — replaces the two separate frozenset checks).
- All existing reason slugs (`SOURCE_ACTIVATION_NOT_ALLOWED`, `SOURCE_LLM_NOT_ALLOWED`, `SOURCE_RESEARCH_USE_NOT_ALLOWED`, `EVENT_DECLARATION_FALSE`) unchanged.

- [ ] **Step 1: Migrate + add failing tests** — replace `FED_SCOPE_SOURCES/CATEGORIES` with `FED_SCOPE = frozenset({("fed_press", "MONETARY"), ("fed_press", "MACRO")})`; update the 7 existing tests mechanically (same verdicts, new kwarg); add:

```python
def test_activation_for_wrong_source_fails_closed(...): ...   # activation(source_id="other_src") + fed event → ACTIVATION_SOURCE_MISMATCH
def test_category_not_in_activation_data_categories_blocks(...): ...  # activation data_categories=("MACRO",) + MONETARY event → CATEGORY_NOT_IN_SOURCE_ACTIVATION
def test_pair_outside_scope_blocks_even_when_parts_exist(...): ...    # scope={("fed_press","MACRO"),} + MONETARY event → PAIR_OUTSIDE_ATTESTED_SCOPE
def test_event_cannot_self_authorize(...): ...                        # event.llm_transmission_allowed=True but every attested layer denies → allowed False
```

- [ ] **Step 2: Verify FAIL** (new tests fail: mismatch/category/pair checks don't exist).
- [ ] **Step 3: Implement** the reason collection in `llm_transmission_verdict`.
- [ ] **Step 4: Verify PASS** — `pytest tests/r10_events -q` (no other caller exists yet; sim_stream fixture unaffected).
- [ ] **Step 5: Commit** — `fix(r10): transmission verdict binds activation identity, activation categories, pair scope (P0-B)`

---

### Task 5: P0-B — EventStore validates category authorization at ingestion

**Files:**
- Modify: `src/trading_lab/data/event_store.py` (`append`: new category check after `storage_allowed`; add `IngestStatus.REFUSED_CATEGORY_NOT_AUTHORIZED`; refusal record includes the offending category)
- Test: `tests/r10_events/test_storage_category_authorization.py` (new)

**Interfaces:**
- Produces: `IngestStatus.REFUSED_CATEGORY_NOT_AUTHORIZED` — an activation may be `allowed`+`storage_allowed` yet only for its declared `data_categories`; events outside them never enter the store.

- [ ] **Step 1: Write failing tests**:

```python
def test_event_category_outside_activation_refused(...)      # data_categories=("MACRO",), MONETARY event → refused, not stored
def test_category_check_runs_after_source_activation(...)    # unactivated source → REFUSED_SOURCE_NOT_AUTHORIZED still wins
def test_refused_category_audited_and_chain_intact(...)      # refusals() row carries category; verify() still True
def test_multi_category_activation_admits_declared_only(...) # ("MONETARY","MACRO") admits MONETARY, refuses CORPORATE
```

- [ ] **Step 2: Verify FAIL. Step 3: Implement. Step 4: Verify PASS** (`pytest tests/r10_events -q`; update the fixture-ingest test only if a fixture event violates its activation — the conftest `fed_press` activation already declares MONETARY, and `test_fixture_events_ingest_cleanly` registers `gdelt_sim` with `INTERNATIONAL`, so both stay green).
- [ ] **Step 5: Commit** — `fix(r10): EventStore enforces per-category collection/storage authorization (P0-B)`

---

### Task 6: P0-C — `DevStateRoot`: the R10 entry-level write gate

**Files:**
- Create: `src/trading_lab/data/dev_root.py`
- Test: `tests/r10_events/test_dev_root_isolation.py` (new)

**Interfaces:**
- Consumes: `PRODUCTION_STATE_ROOTS` + the fail-closed resolution discipline from `src/trading_lab/strategy_learning/runtime_isolation.py` (reuse the pattern; the pytest interlock remains the sink-level backstop — do not modify it).
- Produces:

```python
class DevRootError(RuntimeError): ...
@dataclass(frozen=True)
class DevStateRoot:
    root: Path                      # fully resolved, inside the dev tree
    @classmethod
    def bind(cls, root: str | Path | None = None, *,
             env_var: str = "SHUTU_R10_STATE_ROOT") -> "DevStateRoot"
    def resolve(self, relative: str) -> Path   # validated absolute path under root
```

Binding rules (all refusals raise `DevRootError` with a slug):
- Candidate = explicit arg, else env var, else default `<repo_root>/artifacts/r10_state` where repo_root is found by walking up from `__file__` until a `pyproject.toml` marker; no marker → refuse `REPO_ROOT_NOT_FOUND` (installed/foreign layouts never guess).
- `root` after `Path.resolve()`: must not be under any `PRODUCTION_STATE_ROOTS` → `PRODUCTION_ROOT_FORBIDDEN`; must be inside the resolved repo tree → `OUTSIDE_DEV_TREE`; pre-existing root itself must not be a symlink/junction → `ROOT_IS_REDIRRECTED`.
- `resolve(relative)`: join, `resolve()`, then the same containment + production-root checks; `..` escapes and redirection through a junction/symlink that lands outside root (or under production) raise; resolution errors fail closed (`RESOLUTION_FAILED`).

- [ ] **Step 1: Write failing tests**:

```python
class TestBindRefusals:
    def test_default_binds_to_artifacts_r10_state_in_repo(...): ...   # under tmp repo scaffold (monkeypatch __file__ parent chain) — or assert .root endswith artifacts/r10_state
    def test_env_var_root_inside_repo_accepted(...)  # env → tmp dir INSIDE repo scaffold
    def test_explicit_production_root_refused(...)   # Path(r"C:\shutu\state_r10_dev") → PRODUCTION_ROOT_FORBIDDEN
    def test_root_outside_repo_refused(...)          # tmp_path (not in repo) → OUTSIDE_DEV_TREE
class TestResolveRefusals:
    def test_traversal_escape_refused(...)           # "…..\..\outside.txt" resolves outside → DevRootError
    def test_junction_redirection_to_production_refused(...):
        # create a junction/symlink inside tmp repo scaffold pointing at the
        # PRODUCTION_STATE_ROOTS[0] tree; bind succeeds, resolve through it refuses
        # (junction via _winapi.CreateJunction on Windows, os.symlink on POSIX; if the OS refuses creation, use a symlink to a production-like sibling path — the containment check is what's pinned)
    def test_resolution_failure_fails_closed(...)    # monkeypatch Path.resolve to raise → DevRootError, never a pass-through
    def test_valid_relative_paths_return_absolute_inside_root(...)
```

- [ ] **Step 2: Verify FAIL** (module missing). **Step 3: Implement.** **Step 4: Verify PASS** — `pytest tests/r10_events -q`.
- [ ] **Step 5: Commit** — `feat(r10): DevStateRoot entry gate — dev-tree confinement, traversal/junction/production refusal (P0-C)`

---

### Task 7: P1-D — minute-bar admission semantics + honest sim fixture availability

**Files:**
- Create: `src/trading_lab/data/bars_r10.py`
- Modify: `apps/market_gateway/sim_stream.py:118-132` (default fixture bars: `ts_available_utc = ts + 1m` — a 1m bar is complete at minute close; docstring states the admission semantics)
- Test: `tests/r10_bars/test_bar_admission.py`, `tests/r10_bars/test_minute_bar_store.py` (new)

**Interfaces:**
- Consumes: frozen `MarketBar` (unchanged; `interval="1m"`, tz-aware `ts_event_utc`/`ts_available_utc`).
- Produces:

```python
class BarSemanticsError(ValueError): ...                       # naive datetime / unsupported interval
INTERVAL_DURATION = {"1m": dt.timedelta(minutes=1)}
def bar_close_utc(bar: MarketBar) -> dt.datetime               # ts_event_utc + duration; naive ts → BarSemanticsError
@dataclass(frozen=True)
class AdmissionDecision:
    bar_key: str                    # f"{asset_id}|{ts_event_utc.isoformat()}|{interval}"
    complete: bool                  # ts_available_utc >= bar_close_utc
    admissible_at: dt.datetime      # = bar_close_utc
def admit(bar: MarketBar) -> AdmissionDecision
class BarIngestStatus(StrEnum): INGESTED, DUPLICATE, REVISED
class MinuteBarStore:                # in-memory append-only audit + PIT view
    def append(self, bar: MarketBar) -> BarIngestResult(status, bar_key, superseded_key: str | None)
        # same (asset_id, ts_event_utc, interval) later-fingerprint bar = revision: original retained, marked superseded by the NEWER-AVAILABLE bar
    def history_view(self, asof_utc: dt.datetime) -> tuple[MarketBar, ...]
        # only bars with bar_close_utc <= asof, whose superseder (if any) is not yet admissible
        # a PREMATURE bar (available before its own minute closed) NEVER enters history_view
```

- [ ] **Step 1: Write failing tests** — admission (complete vs premature: `ts_available=close-1s` → `complete=False`; naive dt → `BarSemanticsError`; unsupported interval `"5t"` → `BarSemanticsError`) and store (history_view hides the 14:32 bar at asof 14:32:30 because it closes 14:33; shows it at 14:33:00; duplicate key+same fingerprint → DUPLICATE; revision supersedes only after the reviser is admissible; premature bar invisible in every history_view while audit `load_all()` keeps it).
- [ ] **Step 2: Verify FAIL. Step 3: Implement.**
- [ ] **Step 4: Fixture honesty** — change the 6 default fixture bars to `ts_available_utc=ts+dt.timedelta(minutes=1)`; verify `pytest tests/r10_events/test_sim_stream_fixture.py tests/r10_bars -q` PASS (`test_bars_available_at_or_after_event_time` still holds).
- [ ] **Step 5: Commit** — `feat(r10): minute-bar admission semantics + complete-at-close sim fixture (P1-D)`

---

### Task 8: C-line — six-category analysis schema

**Files:**
- Create: `src/trading_lab/intel/__init__.py`, `src/trading_lab/intel/schema.py`
- Test: `tests/r10_intel/test_analysis_schema.py` (new)

**Interfaces:**
- Consumes: `_Contract` base, `EventCategory`, `DatasetClass`, `UtcDatetime` from the frozen contracts module (read-only import).
- Produces (all `_Contract`-frozen):

```python
class ImpactDirection(StrEnum): BULLISH, BEARISH, NEUTRAL, UNCERTAIN
class ImpactHorizon(StrEnum): INTRADAY, DAYS, WEEKS
class EvidenceKind(StrEnum): OBSERVED_EVENT, OBSERVED_BAR, DERIVED
class AnalysisFact(_Contract):
    statement: NonEmptyStr
    kind: EvidenceKind
    evidence_ref: NonEmptyStr       # event_id or bar_key — every fact cites its source
class AnalysisOutcome(_Contract):   # the structured analysis record (one per event)
    analysis_id: NonEmptyStr
    event_id: NonEmptyStr
    category: EventCategory                     # six categories — the "six-class" schema
    facts: tuple[AnalysisFact, ...]             # min length 1
    inferences: tuple[NonEmptyStr, ...]
    rationale: NonEmptyStr
    impact_direction: ImpactDirection
    impact_targets: tuple[NonEmptyStr, ...]     # assets/indices affected
    impact_horizon: ImpactHorizon
    confidence: UnitIntervalDecimal
    contradicting_evidence: tuple[NonEmptyStr, ...]   # declared, may be empty
    unknowns: tuple[NonEmptyStr, ...]
    aftermath_horizon_minutes: PositiveInt
    analysis_generated_at: UtcDatetime
    dataset_class: DatasetClass
    simulation_label: str                        # validator FORCES "OFFLINE_SIMULATION"
    verdict_reasons: tuple[NonEmptyStr, ...]     # transmission verdict snapshot
    budget_row_id: int
```

- Validator: `simulation_label != "OFFLINE_SIMULATION"` → ValueError `SIMULATION_LABEL_REQUIRED`; facts and rationale separated from inferences (schema-level separation per plan C1).

- [ ] **Step 1: Failing tests** — valid record round-trips; wrong label refused; empty facts refused; confidence out of range refused; all six `EventCategory` values accepted. **Step 2: FAIL → Step 3: implement → Step 4: PASS.**
- [ ] **Step 5: Commit** — `feat(r10): six-category structured analysis schema with forced OFFLINE_SIMULATION label (C线)`

---

### Task 9: C-line — isolated simulated budget ledger

**Files:**
- Create: `src/trading_lab/intel/sim_budget.py`
- Test: `tests/r10_intel/test_sim_budget.py` (new)

**Interfaces:**
- NOT the real `BudgetLedger` (no SQLite, no global paths, no real-call semantics): a JSONL ledger under a DevStateRoot-provided path, every line carrying `"simulation": "OFFLINE_SIMULATION"`. Mirrors reserve/commit discipline so the money-shape is honest without creating a second real-ledger bypass.
- Produces:

```python
class SimBudgetExceeded(RuntimeError):
    def __init__(self, message: str, *, spent: Decimal, cap: Decimal): ...
@dataclass(frozen=True)
class SimBudgetCaps: total_usd: Decimal | None; max_calls: int
class SimBudgetLedger:
    def __init__(self, path: Path, caps: SimBudgetCaps) -> None   # path.parent.mkdir allowed
    def reserve(self, *, model: str, est_cost: Decimal) -> int    # raises SimBudgetExceeded on caps; appends PENDING line
    def commit_actual(self, row_id: int, *, actual_cost: Decimal, tokens: tuple[int, int]) -> None
    def occupied_usd(self) -> Decimal
    def rows(self) -> tuple[dict, ...]
```

- [ ] **Step 1: Failing tests** — reserve/commit round-trip; total-cap refusal mid-sequence (2nd reserve of cap 1 call / $0.01 cap) raises with spent+cap exposed; refused reserve writes NO line; every persisted line contains `OFFLINE_SIMULATION`; empty ledger occupied = Decimal 0. **Step 2 FAIL → Step 3 implement → Step 4 PASS.**
- [ ] **Step 5: Commit** — `feat(r10): isolated OFFLINE_SIMULATION budget ledger for R10 analysis (C线)`

---

### Task 10: C-line — analysis pipeline with the transmission gate IN the call path

**Files:**
- Create: `src/trading_lab/intel/sim_llm.py`, `src/trading_lab/intel/analyze.py`
- Test: `tests/r10_intel/test_analysis_pipeline.py` (new)

**Interfaces:**
- Consumes: `llm_transmission_verdict` (Task 4 shape), `SimBudgetLedger`, `AnalysisOutcome`, `MinuteBarStore.history_view` (pre-event context only).
- Produces:

```python
@dataclass(frozen=True)
class SimLLMResponse:
    payload: AnalysisOutcome        # structured content the "model" returned
    actual_cost: Decimal
    tokens: tuple[int, int]
class SimLLM:                        # deterministic, offline, no network
    def analyze(self, event: MarketEvent, *, pre_context_bars: tuple[MarketBar, ...]) -> SimLLMResponse
        # per-category deterministic template (MONETARY → rate-path reasoning, INTERNATIONAL → risk-sentiment, …);
        # facts cite event_id / bar_keys from pre-event bars ONLY (no post-event peek); price facts in bps as Decimal
@dataclass(frozen=True)
class PipelineOutcome:
    event_id: str
    verdict: TransmissionVerdict
    record: AnalysisOutcome | None      # None ⇔ refusal; reasons always populated
    refusal_kind: str                   # "" or TRANSMISSION_REFUSED / BUDGET_EXCEEDED
def run_event_analysis(
    event: MarketEvent, activation: InfoSourceActivation, *,
    scope: frozenset[tuple[str, str]],
    budget: SimBudgetLedger, llm: SimLLM,
    pre_context_bars: tuple[MarketBar, ...], now_fn,
) -> PipelineOutcome
```

- Semantics: verdict runs FIRST inside the call path (the "not just a test tool" requirement); a refusal books NO budget row; a `SimBudgetExceeded` surfaces as `refusal_kind="BUDGET_EXCEEDED"` with `verdict.allowed=True` and no fabricated record.

- [ ] **Step 1: Failing tests**:

```python
def test_allowed_event_produces_record_with_sim_label_and_budget_row(...)
def test_unauthorized_event_refused_before_any_llm_or_budget_write(...)
    # gdelt_sim activation (llm_allowed=False): record None, TRANSMISSION_REFUSED, budget.rows() empty
def test_budget_exhaustion_recorded_not_silent(...)        # caps max_calls=1; 2nd event → BUDGET_EXCEEDED
def test_pre_context_excludes_post_event_bars(...)         # llm received only bars closing <= event actual_available
def test_analysis_generated_at_from_now_fn_and_facts_cite_evidence(...)
```

- [ ] **Step 2 FAIL → Step 3 implement → Step 4 PASS** (`pytest tests/r10_intel -q`).
- [ ] **Step 5: Commit** — `feat(r10): gated sim-LLM analysis pipeline — verdict in the call path, sim budget in the loop (C线)`

---

### Task 11: C-line — market cross-validation + aftermath tracking

**Files:**
- Create: `src/trading_lab/intel/corroboration.py`
- Test: `tests/r10_intel/test_corroboration.py` (new)

**Interfaces:**
- Consumes: `AnalysisOutcome`, `MinuteBarStore.history_view` (post-event bars only), `bar_close_utc`.
- Produces:

```python
class Agreement(StrEnum): AGREE, CONTRADICT, INCONCLUSIVE
@dataclass(frozen=True)
class CorroborationRecord:
    event_id: str; analysis_id: str
    predicted: ImpactDirection
    realized_direction: ImpactDirection      # derived from admitted post-event bars vs pre-event close
    agreement: Agreement
    window_minutes: int
    note: str                                # correlation language only, never causation
@dataclass(frozen=True)
class AftermathRecord:
    event_id: str
    horizon_minutes: int
    realized_move_bps: Decimal | None        # None while the window is incomplete
    window_complete: bool                    # honest PENDING when bars don't cover the horizon
def cross_validate(analysis: AnalysisOutcome, post_bars: tuple[MarketBar, ...], *,
                   baseline_close: Decimal) -> CorroborationRecord
def track_aftermath(event: MarketEvent, post_bars: tuple[MarketBar, ...], *,
                    horizon_minutes: int) -> AftermathRecord
```

- [ ] **Step 1: Failing tests** — bullish prediction + up-moves → AGREE; down-moves → CONTRADICT; empty/short window → INCONCLUSIVE + `window_complete=False` + `realized_move_bps=None` (zero denominator honesty); bps math pinned on a known pair (e.g. 600→601.5 = 25 bps). **Step 2 FAIL → Step 3 implement → Step 4 PASS.**
- [ ] **Step 5: Commit** — `feat(r10): market cross-validation + honest aftermath tracking (C线)`

---

### Task 12: OFFLINE vertical slice — orchestrator + evidence registration

**Files:**
- Create: `src/trading_lab/intel/evidence.py`, `src/trading_lab/intel/slice_pipeline.py`
- Create: `scripts/run_r10_vertical_slice.py` (thin entry: `DevStateRoot.bind()` → `run_vertical_slice(root=…)`)
- Test: `tests/r10_intel/test_slice_pipeline.py` (new)

**Interfaces:**
- Consumes: everything above — `ScriptedEventStream.default_spy_qqq()`, `EventStore` + activations (fed_press allowed; gdelt_sim llm-denied — from `tests/r10_events/conftest.py` shapes, moved into a slice-owned factory), `MinuteBarStore`, `run_event_analysis`, `cross_validate`, `track_aftermath`, `SimBudgetLedger`, `DevStateRoot`.
- Produces:

```python
@dataclass(frozen=True)
class EvidenceReceipt:
    evidence_id: str            # "EV-" + sha256(payload)[:12]
    digest: str                 # sha256 of canonical JSON
    path: Path
    kind: str
def register_evidence(root: DevStateRoot, *, kind: str, payload: dict) -> EvidenceReceipt
    # appends JSONL under root/evidence/; validator refuses payloads lacking
    # simulation label when kind startswith "SIM_" — registration itself is the audit trail
@dataclass(frozen=True)
class SliceResult:
    events_ingested: int; events_refused: int
    analyses: tuple[AnalysisOutcome, ...]; refusals: tuple[PipelineOutcome, ...]
    corroborations: tuple[CorroborationRecord, ...]; aftermaths: tuple[AftermathRecord, ...]
    evidence: tuple[EvidenceReceipt, ...]
    dashboard_path: Path | None
    budget_occupied_usd: Decimal
def run_vertical_slice(*, root: DevStateRoot, now_fn=None) -> SliceResult
```

- Flow (the §5 chain, one walk, no fabricated boundaries): build stream → ingest bars into `MinuteBarStore`, events into `EventStore` (state under `root/state/`) → for each event: gate+analyze with pre-event bars → cross-validate + aftermath with post-event bars → register one evidence record per stage (ingest/analysis/refusal/corroboration/aftermath/budget summary).
- The entry script writes nothing outside `root`; it prints an honest summary (ingested/refused/analyses/evidence paths) and the OFFLINE_SIMULATION banner line.

- [ ] **Step 1: Failing tests** (tmp DevStateRoot built on a tmp repo scaffold helper from Task 6's tests):

```python
def test_slice_end_to_end_walks_every_module(...)
    # ≥1 analysis with OFFLINE_SIMULATION label; ≥1 transmission refusal (gdelt sim);
    # corroboration + aftermath records exist; evidence receipts ≥5; digests verify
def test_slice_state_confined_to_root(...)          # nothing written outside root (rglob audit)
def test_evidence_digests_stable_on_rerun_of_same_payload(...)
def test_entry_script_rejects_production_root(...)  # runpy with SHUTU_R10_STATE_ROOT=C:\shutu\... → nonzero exit / DevRootError before any write
```

- [ ] **Step 2 FAIL → Step 3 implement (library first, then the thin entry) → Step 4 PASS.**
- [ ] **Step 5: Run the real slice once**: `.venv/Scripts/python.exe scripts/run_r10_vertical_slice.py` with the repo default root `artifacts/r10_state/` — this is DEV state (never `C:\shutu`); keep the generated evidence + dashboard outputs out of git unless Task 14 decides otherwise (add `artifacts/r10_state/` to `.gitignore`; committed evidence goes through `artifacts/evidence/r10/` in Task 15). **Step 6: Commit** — `feat(r10): OFFLINE_SIMULATION vertical slice — gated analysis, cross-validation, aftermath, evidence (§5)`

---

### Task 13: D-line — Market Intelligence dashboard blocks + page + anti-forgery

**Files:**
- Create: `cockpit/blocks_market_intel.py`
- Modify: `src/trading_lab/intel/slice_pipeline.py` (write `dashboard/index.html` via the new renderer; copy nothing external — inline CSS/JS from `page.py` skeleton, charts as inline SVG sparklines; ECharts deliberately deferred to avoid infra churn)
- Test: `tests/r10_intel/test_market_intel_dashboard.py` (new)

**Interfaces:**
- Consumes: `cockpit/page.py` primitives (`esc`, `chip`, `state_trio`, `kpi_card`, `block_html`, `render_page` — pure string builders, read-only reuse), `SliceResult`.
- Produces: `render_market_intel_page(result: SliceResult, *, generated_at: dt.datetime) -> str` — banner `OFFLINE_SIMULATION — 合成行情 + 模拟LLM，非真实数据`; blocks: pipeline status (EXISTS/LATEST/SUCCESS trio per three-state discipline), event stream table, per-analysis cards (facts/inferences/rationale/direction/horizon/confidence/contradictions/unknowns separated), refusals block (transmission gate visible), corroboration + aftermath tables, sim-budget table, data-quality block labeled SIM sources.

- [ ] **Step 1: Failing anti-forgery tests**:

```python
def test_page_carries_offline_simulation_banner(...)
def test_no_real_data_claims(...)      # page text must not contain "real-time run" claims / "LIVE_FORWARD as real" — assert the banner + SIM source chips present, assert "alpaca_iex" never appears without "_sim"
def test_empty_result_renders_honest_empty_states(...)   # zero-analyses SliceResult → NOT_STARTED chips, no fabricated rows
def test_refusals_visible(...)         # the gdelt refusal appears with its reasons
def test_analysis_card_fields_separated(...)             # facts/inferences/unknowns render as distinct sections
```

- [ ] **Step 2 FAIL → Step 3 implement → Step 4 PASS.** **Step 5: re-run the slice** so `dashboard/index.html` materializes under `artifacts/r10_state/`.
- [ ] **Step 6: Commit** — `feat(r10): market intelligence dashboard — three-state honest blocks, anti-forgery tests (D线)`

---

### Task 14: A-line — 1m→5/15/30/60m aggregation + completeness on admitted bars

**Files:**
- Create: `apps/market_gateway/aggregate.py`
- Test: `tests/r10_bars/test_aggregation.py` (new)

**Interfaces:**
- Consumes: `MinuteBarStore.history_view` output (admitted 1m bars only).
- Produces:

```python
@dataclass(frozen=True)
class AggregatedBar:
    bar: MarketBar                        # interval="5m"/"15m"/"30m"/"60m", OHLCV rolled up
    source_bar_keys: tuple[str, ...]      # traceability: exactly the contributing 1m keys
    source_digest: str                    # sha256 over sorted source keys
def aggregate(store_bars: tuple[MarketBar, ...], *, to_interval: str,
              session_minutes: int = 390) -> tuple[AggregatedBar, ...]
    # bucket = floor(ts_event_utc to to_interval); a bucket is EMITTED only when
    # every constituent 1m slot is present (completeness over fabrication)
@dataclass(frozen=True)
class CompletenessReport:
    expected_slots: int; present_slots: int; missing_keys: tuple[str, ...]
def completeness(bars: tuple[MarketBar, ...], *, window_start, window_end) -> CompletenessReport
```

- [ ] **Step 1: Failing tests** — 3 sim minutes → one complete 5m bucket refused… wait: completeness rule means a 5m bucket with 3/5 slots is NOT emitted (`missing` honest); full synthetic 5-slot bucket aggregates OHLCV correctly and carries source keys+digest; gap detection lists exact missing minutes; interval mismatch refused. **Step 2 FAIL → Step 3 implement → Step 4 PASS** (`pytest tests/r10_bars -q`).
- [ ] **Step 5: Commit** — `feat(r10): minute aggregation with source traceability + completeness honesty (A线)`

---

### Task 15: B-line — offline thin adapters (Fed/GDELT/SEC → `MarketEvent`)

**Files:**
- Create: `apps/info_gateway/adapters_r10.py` (three pure mapping functions; NO network)
- Test: `tests/r10_events/test_adapters_r10.py` + fixture JSONs under `tests/r10_events/fixtures/` (new)

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class AdapterStatus: source_id: str; api_status: str   # from master plan §7 vocabulary, honest
def fed_press_to_market_event(item: Mapping[str, str]) -> MarketEvent       # pubDate → published_at (VENDOR_FACT), available==published declared as DERIVED assumption per existing fed discipline
def gdelt_doc_to_market_event(record: Mapping[str, str]) -> MarketEvent     # DATEADDED → observed/available PIT anchor; EventDate FORBIDDEN as PIT (occurred UNKNOWN); llm_transmission_allowed=False hard-coded
def edgar_filing_to_market_event(filing: Mapping[str, str]) -> MarketEvent  # acceptanceDateTime → published/available anchor (VENDOR_FACT); filingDate never used as availability
```

- Fixture JSONs: one recorded-shaped sample per source (hand-built from documented API schemas, marked `"_provenance": "schema-derived fixture, not a capture"`).

- [ ] **Step 1: Failing tests** — each mapping produces a contract-valid `MarketEvent` ingested by a real `EventStore` (with matching activation); GDELT output refuses LLM transmission through `llm_transmission_verdict` (pair scope with gdelt absent → blocked); SEC amendment (new accession) maps as `revision_of`-shaped second event with same source+group (Task 3's rules accept it); every event's `dataset_class=HISTORICAL_REPLAY` fixture honesty. **Step 2 FAIL → Step 3 implement → Step 4 PASS.**
- [ ] **Step 5: Commit** — `feat(r10): offline thin adapters Fed/GDELT/SEC — PIT-correct MarketEvent mapping (B线)`

---

### Task 16: Full regression + M3 identity verification + four gate records

**Files:**
- Create: `artifacts/evidence/r10/regression_2026-12-07.md`, `artifacts/evidence/r10/gates/{MARKET_EVENT_CONTRACT_GATE,PIT_CONTRACT_GATE,DEV_PRODUCTION_ISOLATION_GATE,OFFLINE_VERTICAL_SLICE_GATE}_evidence_2026-12-07.md`
- Verify only: everything else

**Interfaces:**
- Produces: the four gate evidence records with honest statuses (`PASS_WITH_SCOPE` where local BLOCKED_ENV applies; final sign-off stays USER_PENDING per repo rules).

- [ ] **Step 1: Architecture + identity checks**:

```bash
.venv/Scripts/python.exe scripts/check_architecture.py          # expect exit 0
git diff --stat 0847761 -- src/trading_lab/contracts            # expect empty (identity scope untouched)
git diff --stat HEAD -- apps/market_gateway/sim_stream.py       # expected: availability fix only
```

- [ ] **Step 2: Full regression** — `.venv/Scripts/python.exe -m pytest -q` (worktree venv, PYTHONPATH as needed per existing discipline); expect: everything green EXCEPT the 3 pre-existing isolated-child BLOCKED_ENV failures — if anything else fails, fix before proceeding (do not reclassify). Restore any rewritten M2 evidence logs (`git checkout -- <paths>` per the known pid-churn list) before Step 5.
- [ ] **Step 3: Write `regression_2026-12-07.md`** — commands, exit codes, the BLOCKED_ENV trio named with their pre-existing provenance, venv provenance (Python 3.13.15, `.venv`, no global installs).
- [ ] **Step 4: Write the four gate records** — each: criteria (verbatim from master plan §9 rows), the test list satisfying it (task numbers + test file paths), command + exit code evidence, status line; slice gate additionally links the dashboard HTML path and the screenshot from Step 5.
- [ ] **Step 5: Dashboard screenshot** — render `artifacts/r10_state/dashboard/index.html` in a headless browser (Playwright via the webapp-testing skill; file:// URL, no network) → save `artifacts/evidence/r10/dashboard_screenshot_2026-12-07.png`; if Playwright is unavailable on this machine, record the deliverable as BLOCKED_ENV in the slice gate record instead of shipping a substitute.
- [ ] **Step 6: Commit evidence** — `docs(r10): regression evidence + four gate records (scope: local venv 3.13, CI pending)`

---

### Task 17: Research line G0–G4 protocol + data interface

**Files:**
- Create: `docs/research/R10_G0-G4_protocol_v2.md`, `src/trading_lab/validation/protocol_r10.py`
- Test: `tests/validation/test_protocol_r10.py` (new)

**Interfaces:**
- Consumes: existing `src/trading_lab/validation/protocol.py` (reuse its register/verify discipline — read it before writing).
- Produces: frozen dataclasses

```python
class ResearchGroup(StrEnum): G0, G1, G2, G3, G4
@dataclass(frozen=True)
class GroupSpec:
    group: ResearchGroup
    data_composition: str          # e.g. G4 = daily baseline + realtime bars + multi-source events + LLM synthesis
    data_available_at: str         # availability rule per arm (PIT wording from the round task book)
    baseline: str                  # all groups share the SAME daily baseline (T0-R1 P0-A)
@dataclass(frozen=True)
class IncrementDefinition:
    comparison: str                # "G4 - G3 = LLM independent increment"
    admissible_results: tuple[str, ...]   # ("INCREMENT", "NO_INCREMENT", "INCONCLUSIVE")
GROUP_SPECS: tuple[GroupSpec, ...]   # the five, exactly per master plan §6 R1
```

- [ ] **Step 1: Failing tests** — five specs present, G0..G4 order, each names the shared daily baseline; increment definition carries the three admissible results and no "effectiveness improvement" claims; holdout untouched (no field can reference holdout access). **Step 2 FAIL → Step 3 implement (specs + protocol doc) → Step 4 PASS.**
- [ ] **Step 5: Commit** — `docs(r10): G0–G4 unified experiment protocol v2 + group spec interface (研究线)`

---

### Task 18: AUTH packages + per-line progress report

**Files:**
- Create: `docs/auth/AUTH-A-RT_application_draft_2026-12-07.md`
- Create: `docs/auth/AUTH-INFO-SOURCES_batch1_draft_2026-12-07.md`
- Create: `docs/auth/AUTH-B-SCOPE_gdelt_metadata_draft_2026-12-07.md`
- Create: `artifacts/evidence/r10/progress/lines_report_2026-12-07.md`

**Interfaces:**
- Produces: three draft packages (explicit `DRAFT — 未签批` status; scope split per master plan §8: A-RT = IEX stream pools/key plan; INFO-SOURCES = per-source records for fed_press + gdelt_sim, each carrying access/category/frequency/storage/research/retention/prohibited; B-SCOPE = GDELT-metadata-only extension path, News 正文 and FRED excluded) + the lines report (A/B/C/D/研究线 status, evidence links, honest NOT_STARTED items).

- [ ] **Step 1: Write the four documents** (all facts sourced from this round's code/tests; no claimed approvals; no new network).
- [ ] **Step 2: Self-check** — grep the three AUTH drafts for "已批准|approved|签名" → only in negations/DRAFT headers.
- [ ] **Step 3: Commit** — `docs(r10): AUTH package drafts (A-RT / INFO-SOURCES / B-SCOPE) + per-line progress report`

---

## Self-review notes

- Spec coverage: task book §2 → Tasks 2–7; §3 → Task 16 (+ every task's TDD); §4 lines → Tasks 13 (D), 14 (A), 15 (B), 8–11 (C), 17 (研究); §5 slice → Tasks 8–13; §6 AUTH → Task 18; §7 production untouched → no task writes outside dev tree (Task 6/12 tests pin it); §8 four gates → Task 16 records. ✅
- Type consistency: `scope: frozenset[tuple[str,str]]` consistent across Tasks 4/10/12/15; `DevStateRoot` shape consistent across 6/9/12; `bar_key` string format defined in Task 7 and cited by 8/10/14. ✅
- Review Focus pins: duplicate revision (T3 test), branching (T3), naive dt (T7 BarSemanticsError; T1 relies on strict contract tz-awareness + loud TypeError), empty dashboard (T13), budget exhaustion (T9/T10). ✅
- Proportion: 18 tasks for a ~2000-line round with 4 gates — steps stay at signatures/assertions, no bodies. ✅
