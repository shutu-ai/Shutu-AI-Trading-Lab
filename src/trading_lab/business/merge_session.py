"""Minimal real-data merge session (REAL-OPERATION-FIRST-RUN-20261128-R1
B线) — the verified-merge view joining a historical base namespace with
one or more incremental current-window update namespaces into ONE new
``historical_research`` namespace the existing pipeline consumes
unchanged.

Inputs are validated by the EXISTING loader (``load_historical_snapshot``
— hash-checked, shape-validated, per-symbol refusals are input errors
here); this module never re-parses bars itself and never invents a
second admission path. A merge NEVER upgrades evidence: the output
manifest carries the merged facts (window, transport, calendar,
license, PIT, admission, restricted marker) and the downstream loader
recomputes admission truth from those facts exactly as for any
collected snapshot.

Fail-closed rules:

- the output target must be clean (missing or an empty directory);
- every input must load with zero symbol refusals (a hash mismatch or
  a tampered partition refuses the whole merge);
- probe and live transports NEVER merge (cross-protocol contamination
  is refused, matching the feed session rule);
- symbol sets, transport modes, PIT levels and admission statuses must
  agree across inputs; license facts must share one evidence class
  (verified / attested / unsigned) — a mixed unsigned merge records the
  conservative representative (``LICENSE_UNVERIFIED``);
- per symbol, a session carried by more than one input must carry
  IDENTICAL rows: identical rows dedupe (counted in the report,
  never doubled); differing rows refuse the whole merge
  (``MERGE_CONFLICT``) before anything is written;
- sessions present for one symbol but missing for another, inside the
  operator calendar's coverage, are DISCLOSED in the merge report
  (gaps are honest facts, not silent padding); sessions outside the
  calendar supply's coverage are disclosed as not certifiable.

Deterministic bytes: manifests and reports derive only from input
content (no wall clock), so the same inputs produce byte-identical
outputs.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from trading_lab.business.snapshot_source import (
    SNAPSHOT_MANIFEST_NAME,
    SnapshotSourceError,
    load_historical_snapshot,
)
from trading_lab.data.calendar import ET
from trading_lab.security.canonical import canonical_json_bytes

__all__ = [
    "MERGE_TOOL_VERSION", "MERGE_REPORT_NAME", "MergeConflict",
    "MergeRefused", "MergeOutcome", "run_merge",
]

MERGE_TOOL_VERSION = "merge-session-v1"
MERGE_REPORT_NAME = "merge-report.json"

_CALENDAR_LOAD_ERROR = "calendar supply not certifiable for this window"


class MergeRefused(ValueError):
    """The merge entry refused — reason is a stable code, nothing is
    written for refused runs."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class MergeConflict:
    symbol: str
    session: dt.date
    differing_fields: tuple[str, ...]


@dataclass(frozen=True)
class MergeOutcome:
    output_dir: Path
    manifest_path: Path
    report_path: Path
    report: Mapping[str, object]


def _load_bundle(role: str, path: Path):
    if not path.is_dir():
        raise MergeRefused("INPUT_INVALID", f"{role} dir missing: {path}")
    try:
        bundle = load_historical_snapshot(path)
    except SnapshotSourceError as exc:
        raise MergeRefused("INPUT_INVALID", f"{role}: {exc}") from exc
    if bundle.refusals:
        detail = "; ".join(f"{r.symbol}:{r.reason}" for r in bundle.refusals)
        raise MergeRefused("INPUT_INVALID", f"{role} symbol refusals: {detail}")
    return bundle


def _manifest_digest(path: Path) -> str:
    from trading_lab.business.snapshot_source import UPDATE_MANIFEST_NAME

    name = (SNAPSHOT_MANIFEST_NAME
            if (path / SNAPSHOT_MANIFEST_NAME).is_file()
            else UPDATE_MANIFEST_NAME)
    return hashlib.sha256((path / name).read_bytes()).hexdigest()


def _require_equal(reason: str, values: Sequence[object]) -> object:
    first = values[0]
    if any(v != first for v in values[1:]):
        raise MergeRefused(
            reason,
            "inputs disagree: " + ", ".join(sorted({str(v) for v in values})))
    return first


def _license_evidence_class(status: str) -> str:
    """The evidence class a license status belongs to: VERIFIED,
    ATTESTED or UNSIGNED. Mixing classes refuses; within UNSIGNED the
    merged status is the conservative representative (UNVERIFIED)."""
    if status == "LICENSE_VERIFIED":
        return "VERIFIED"
    if status == "LICENSE_VERIFIED_PER_OPERATOR_ATTESTATION":
        return "ATTESTED"
    return "UNSIGNED"


def _merged_license_status(statuses: Sequence[str]) -> str:
    classes = [_license_evidence_class(s) for s in statuses]
    _require_equal("LICENSE_EVIDENCE_CLASS_MISMATCH", classes)
    unique = sorted(set(statuses))
    if len(unique) == 1:
        return unique[0]
    return "LICENSE_UNVERIFIED"   # mixed unsigned labels: conservative


def _session_key(ts_event_utc: dt.datetime) -> dt.date:
    return ts_event_utc.astimezone(ET).date()


def _merge_symbol_rows(
    symbol: str,
    per_input: Sequence[tuple[str, tuple]],
) -> tuple[tuple, list[MergeConflict], int]:
    """Concatenate one symbol's rows across inputs in order, deduping
    identical re-carried sessions and collecting conflicts. Returns
    (merged rows, conflicts, dedup count)."""
    by_session: dict[dt.date, object] = {}
    conflicts: list[MergeConflict] = []
    dedup = 0
    for role, bars in per_input:
        for bar in bars:
            session = _session_key(bar.ts_event_utc)
            existing = by_session.get(session)
            if existing is None:
                by_session[session] = bar
            elif existing == bar:
                dedup += 1
            else:
                differing = tuple(
                    field for field in type(bar).model_fields
                    if getattr(existing, field) != getattr(bar, field))
                conflicts.append(
                    MergeConflict(symbol=symbol, session=session,
                                  differing_fields=differing))
    merged = tuple(sorted(by_session.values(),
                          key=lambda b: b.ts_event_utc))
    return merged, conflicts, dedup


def _calendar_gap_disclosure(
    calendar_config: Path | None,
    window: tuple[dt.date, dt.date],
    sessions_by_symbol: Mapping[str, set[dt.date]],
) -> dict[str, object]:
    """Per-symbol missing-session disclosure inside the calendar supply's
    coverage; everything outside coverage is disclosed as not
    certifiable (never assumed)."""
    if calendar_config is None:
        return {"calendar_config": None,
                "note": "no calendar config supplied — gaps not assessed"}
    from trading_lab.data.historical_calendar import (
        VersionedMarketCalendar,
    )
    from trading_lab.data.historical_calendar_supply import (
        CalendarConfigError,
        CalendarSupplyDriftError,
        load_supply_from_config,
    )
    try:
        supply = load_supply_from_config(calendar_config)
    except (CalendarConfigError, CalendarSupplyDriftError, OSError) as exc:
        return {"calendar_config": str(calendar_config),
                "error": f"CALENDAR_CONFIG_UNUSABLE:{exc}"}
    calendar = VersionedMarketCalendar.from_supply(supply)
    overlap_start = max(window[0], supply.valid_from)
    overlap_end = min(window[1], supply.valid_until)
    if overlap_start > overlap_end:
        return {"calendar_config": str(calendar_config),
                "version": supply.version,
                "note": _CALENDAR_LOAD_ERROR,
                "covered_range": None}
    try:
        expected = set(calendar.expected_sessions(overlap_start, overlap_end))
    except Exception as exc:   # noqa: BLE001 — disclosure, never refusal
        return {"calendar_config": str(calendar_config),
                "version": supply.version,
                "error": f"CALENDAR_EXPECTED_SESSIONS_REFUSED:{exc}",
                "covered_range": [overlap_start.isoformat(),
                                  overlap_end.isoformat()]}
    per_symbol: dict[str, object] = {}
    for symbol, sessions in sorted(sessions_by_symbol.items()):
        missing = sorted(expected - sessions)
        per_symbol[symbol] = {
            "missing_sessions_within_calendar_coverage": [
                d.isoformat() for d in missing],
        }
    return {
        "calendar_config": str(calendar_config),
        "version": supply.version,
        "covered_range": [overlap_start.isoformat(), overlap_end.isoformat()],
        "outside_coverage_note": (
            "sessions outside the supply coverage are not certified by "
            "this disclosure"),
        "per_symbol": per_symbol,
    }


def run_merge(
    *,
    base: Path,
    updates: Sequence[Path],
    output_dir: Path,
    calendar_config: Path | None = None,
) -> MergeOutcome:
    """Merge ``base`` + ``updates`` (in order) into a clean ``output_dir``.

    Empty ``updates`` is allowed (re-validate + disclose a base alone).
    Raises :class:`MergeRefused` with a stable reason before any write
    on every refusal path."""
    output_dir = Path(output_dir)
    if output_dir.exists() and any(output_dir.iterdir()):
        raise MergeRefused(
            "MERGE_TARGET_NOT_CLEAN",
            f"{output_dir} exists and is not empty — merging into an "
            "existing snapshot is refused; pass a fresh directory")

    inputs: list[tuple[str, Path, object]] = [
        ("base", Path(base), _load_bundle("base", Path(base)))]
    for index, path in enumerate(updates):
        role = f"update[{index}]"
        inputs.append((role, Path(path), _load_bundle(role, Path(path))))

    bundles = [bundle for _, _, bundle in inputs]
    modes = [b.manifest_summary["transport"]["mode"] for b in bundles]
    _require_equal("CROSS_TRANSPORT_MERGE_REFUSED", modes)
    symbol_sets = [sorted(b.manifest_summary["symbols_declared"])
                   for b in bundles]
    _require_equal("SYMBOL_SET_MISMATCH", symbol_sets)
    licenses = [str(b.manifest_summary["license_status"]) for b in bundles]
    merged_license = _merged_license_status(licenses)
    pits = [b.manifest_summary["pit_level"] for b in bundles]
    _require_equal("PIT_LEVEL_MISMATCH", pits)
    admissions = [b.manifest_summary["admission_status"] for b in bundles]
    _require_equal("ADMISSION_STATUS_MISMATCH", admissions)

    symbols = list(symbol_sets[0])
    merged_rows: dict[str, tuple] = {}
    dedup_by_symbol: dict[str, int] = {}
    conflicts: list[MergeConflict] = []
    for symbol in symbols:
        per_input = [
            (role, bundle.bars.get(symbol, ()))
            for role, _, bundle in inputs
        ]
        rows, symbol_conflicts, dedup = _merge_symbol_rows(symbol, per_input)
        merged_rows[symbol] = rows
        dedup_by_symbol[symbol] = dedup
        conflicts.extend(symbol_conflicts)
    if conflicts:
        detail = "; ".join(
            f"{c.symbol}@{c.session.isoformat()} "
            f"({','.join(c.differing_fields)})" for c in conflicts[:10])
        raise MergeRefused(
            "MERGE_CONFLICT",
            f"{len(conflicts)} conflicting session row(s) across inputs — "
            f"nothing written: {detail}")

    sessions_by_symbol = {
        symbol: {_session_key(bar.ts_event_utc)
                 for bar in merged_rows[symbol]}
        for symbol in symbols
    }
    window_start = min(dt.date.fromisoformat(
        str(b.manifest_summary["window"]["start"])) for b in bundles)
    window_end = max(dt.date.fromisoformat(
        str(b.manifest_summary["window"]["end"])) for b in bundles)
    disclosure = _calendar_gap_disclosure(
        calendar_config, (window_start, window_end), sessions_by_symbol)
    disclosure_rows = disclosure.get("per_symbol") or {}
    missing_by_symbol = {
        symbol: list(disclosure_rows.get(symbol, {})
                     .get("missing_sessions_within_calendar_coverage", ()))
        for symbol in symbols
    }

    # ---- write (only after every refusal path has passed) ----
    output_dir.mkdir(parents=True, exist_ok=True)
    symbols_manifest: dict[str, object] = {}
    for symbol in symbols:
        raw = "".join(
            bar.model_dump_json() + "\n" for bar in merged_rows[symbol]
        ).encode("utf-8")
        sym_dir = output_dir / symbol
        sym_dir.mkdir(parents=True, exist_ok=True)
        (sym_dir / "bars.jsonl").write_bytes(raw)
        symbols_manifest[symbol] = {
            "row_count": len(merged_rows[symbol]),
            "bars_sha256": hashlib.sha256(raw).hexdigest(),
        }

    manifest: dict[str, object] = {
        "schema": "collection_manifest_v1",
        "status": "COLLECTED",
        "namespace": "historical_research",
        "window": {"start": window_start.isoformat(),
                   "end": window_end.isoformat()},
        "transport": {
            "mode": modes[0],
            "label": "merged:" + "+".join(
                str(b.manifest_summary["transport"]["label"])
                for b in bundles),
            "real_network_used": all(
                bool(b.manifest_summary["transport"]["real_network_used"])
                for b in bundles),
        },
        "calendar_supply": {
            "version": "merged(" + "+".join(dict.fromkeys(
                str(b.manifest_summary["calendar_supply"]["version"])
                for b in bundles)) + ")",
            "hash": None,
            "hash_frozen": None,
        },
        "license": {"status": merged_license},
        "pit": {"level": pits[0],
                "rule": "daily_close_available_next_open"},
        "admission": {"status": admissions[0]},
        "restricted_research_permitted": all(
            bool(b.manifest_summary["restricted_research_permitted"])
            for b in bundles),
        "symbols": symbols_manifest,
        "merge": {
            "tool": MERGE_TOOL_VERSION,
            "inputs": [
                {"role": role, "path": str(path),
                 "manifest_sha256": _manifest_digest(path),
                 "rows": sum(len(bundle.bars.get(s, ())) for s in symbols)}
                for role, path, bundle in inputs
            ],
            "dedup_sessions_total": sum(dedup_by_symbol.values()),
            "conflicts": [],
        },
    }
    manifest_path = output_dir / SNAPSHOT_MANIFEST_NAME
    manifest_path.write_bytes(canonical_json_bytes(manifest))

    report: dict[str, object] = {
        "tool": MERGE_TOOL_VERSION,
        "transport_mode": modes[0],
        "window": {"start": window_start.isoformat(),
                   "end": window_end.isoformat()},
        "inputs": manifest["merge"]["inputs"],
        "conflicts": [],
        "restricted_research_permitted": manifest[
            "restricted_research_permitted"],
        "per_symbol": {
            symbol: {
                "rows": len(merged_rows[symbol]),
                "dedup_sessions": dedup_by_symbol[symbol],
                "session_span": [
                    min(sessions_by_symbol[symbol]).isoformat(),
                    max(sessions_by_symbol[symbol]).isoformat()],
                "missing_sessions_within_calendar_coverage":
                    missing_by_symbol[symbol],
                "bars_sha256": symbols_manifest[symbol]["bars_sha256"],
            }
            for symbol in symbols
        },
        "calendar_disclosure": disclosure,
        "output": {
            "manifest": SNAPSHOT_MANIFEST_NAME,
            "manifest_sha256": hashlib.sha256(
                manifest_path.read_bytes()).hexdigest(),
        },
    }
    report_path = output_dir / MERGE_REPORT_NAME
    report_path.write_bytes(canonical_json_bytes(report))
    return MergeOutcome(
        output_dir=output_dir, manifest_path=manifest_path,
        report_path=report_path, report=report)
