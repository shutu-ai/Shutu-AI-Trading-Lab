"""REALTIME_FIRST_CONNECTION_GATE harness (directive §6 首次真实运行验收).

The short-window real-connection acceptance: 15–30 minutes inside a US
equity session, verifying the ACTUAL Alpaca connection, authentication,
subscription and real minute bars — SPY/QQQ source, timestamps, latency,
availability and gaps; request counts, persistence and state isolation;
a clean close at the end.

Precondition chain (ALL before any connection — fail-closed):
  1. stream credentials in the environment (value-blind; names may be
     reported, values never),
  2. a signed AUTH-A-RT authorization record on disk that parses,
  3. the record's validity window + revocation (validated at ``now``),
  4. the alpaca-py 0.45.0 SDK lock,
  5. the market-hours window (15–30 min must fit inside a session;
     off-hours refuses unless ``force_offhours`` with the honest
     ``OFFHOURS_WINDOW`` label).

Status vocabulary (directive §12 honesty):
  ``BLOCKED_ENV``      — a precondition is missing; nothing connected
  ``REFUSED_OFFHOURS`` — the window does not fit a session
  ``DEV_READY``        — the offline wiring walk ran (DEV evidence only)
  ``REAL_CONNECTION_VERIFIED`` — real bars received through the REAL
     factory and verified against the §6 checklist (never claimed from a
     dry run or a mute walk).

Evidence markdown is written from the ACTUAL run under
``<state-root>/evidence/REALTIME_FIRST_CONNECTION_GATE_evidence_<date>.md``.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from apps.market_gateway.alpaca_stream_adapter import (
    AdapterAuthorization,
    AdapterRefused,
)
from apps.market_gateway.collection_session import parse_authorization_record
from apps.market_gateway.stream_sdk_lock import SDKLockError, verify_sdk_lock
from trading_lab.data.dev_root import DevRootError, require_sandbox_root

__all__ = ["AcceptanceReport", "run_acceptance"]

_MIN_MINUTES = 15
_MAX_MINUTES = 30


@dataclass(frozen=True)
class AcceptanceReport:
    status: str
    window_minutes: int
    blocked_items: tuple[str, ...] = ()
    offhours_label: str | None = None
    connect_events: tuple[str, ...] = ()
    bars_per_symbol: Mapping[str, int] = field(default_factory=dict)
    latency_samples_s: Mapping[str, float] = field(default_factory=dict)
    missing_slots: Mapping[str, int] = field(default_factory=dict)
    receipt_symbols: tuple[str, ...] = ()
    close_clean: bool = False
    factory_label: str = ""
    notes: tuple[str, ...] = ()

    @staticmethod
    def clamp_minutes(minutes: int) -> int:
        return max(_MIN_MINUTES, min(_MAX_MINUTES, int(minutes)))


def run_acceptance(
    *,
    minutes: int,
    state_root: Any,
    credentials_env: tuple[str, str] = ("APCA_API_KEY_ID",
                                        "APCA_API_SECRET_KEY"),
    authorization_record_path: Path | None = None,
    force_offhours: bool = False,
    dry_run: bool = False,
    now: dt.datetime | None = None,
    calendar: Any = None,
    wiring: Any = None,
    stream_factory: Callable[[], Any] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    poll_interval_s: float = 1.0,
    max_steps: int | None = None,
    clock_fn: Callable[[], dt.datetime] | None = None,
    evidence_dir: Path | None = None,
) -> AcceptanceReport:
    """Run the §6 acceptance. ``wiring`` injects an offline walk for the
    DEV_READY dry run; ``stream_factory``/``sleep_fn``/``max_steps``/
    ``clock_fn`` inject the REAL-path stream loop for offline
    verification (the operator default constructs the REAL alpaca
    factory and paces the full wall-clock window)."""
    window = AcceptanceReport.clamp_minutes(minutes)
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)

    # ---- precondition chain ----
    blocked: list[str] = []
    missing_creds = [name for name in credentials_env
                     if not _env_get(name)]
    for name in missing_creds:
        blocked.append(f"credentials: {name} is not set in the environment "
                       "(value-blind)")
    if calendar is None:
        blocked.append(
            "calendar: no trusted calendar supply supplied — a market-"
            "hours window judged from a fixture calendar would be fiction")
    authorization: AdapterAuthorization | None = None
    if authorization_record_path is None:
        blocked.append("authorization_record: no signed record supplied")
    else:
        try:
            payload = json.loads(
                Path(authorization_record_path).read_text(encoding="utf-8"))
            record = parse_authorization_record(payload)
            scope = record.license.scope
            authorization = AdapterAuthorization(
                record,
                symbols=tuple(scope.symbols),
                feed=str(scope.feed),
                valid_from=dt.datetime.combine(
                    scope.start, dt.time.min, tzinfo=dt.timezone.utc),
                valid_until=dt.datetime.combine(
                    scope.end, dt.time.min, tzinfo=dt.timezone.utc),
                revoked=False)   # the strict record schema carries no
                # revocation field — revocation happens via scope end or
                # a superseding operator register
            authorization.validate(now)
        except AdapterRefused as exc:
            blocked.append(f"authorization_record: {exc}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            blocked.append(f"authorization_record: unparsable ({exc})")
    if not blocked:
        try:
            verify_sdk_lock()
        except SDKLockError as exc:
            blocked.append(f"sdk_lock: {exc}")

    if blocked:
        report = AcceptanceReport(status="BLOCKED_ENV", window_minutes=window,
                                  blocked_items=tuple(blocked))
        _write_evidence(report, state_root, now, evidence_dir)
        return report

    # ---- market-hours window ----
    offhours_label: str | None = None
    if calendar is not None:
        session = calendar.session(now.astimezone(dt.timezone.utc).date())
        open_utc, close_utc = session.open_utc(), session.close_utc()
        end = now + dt.timedelta(minutes=window)
        fits = open_utc is not None and close_utc is not None and \
            open_utc <= now and end <= close_utc
        if not fits:
            if not force_offhours:
                report = AcceptanceReport(
                    status="REFUSED_OFFHOURS", window_minutes=window,
                    notes=(f"session {open_utc}..{close_utc} does not "
                           f"cover {now}+{window}min",))
                _write_evidence(report, state_root, now, evidence_dir)
                return report
            offhours_label = "OFFHOURS_WINDOW"

    notes: list[str] = [f"window={window}min"] + (
        [offhours_label] if offhours_label else [])
    if offhours_label:
        notes.append("never claim REAL_CONNECTION_VERIFIED from an "
                     "off-hours window")

    # ---- the walk ----
    if wiring is not None or dry_run:
        # D1 (2026-12-09): simulated sessions with injected clocks refuse
        # the dev-tree default state root BEFORE any write — the 12-08
        # walk corrupted the real coverage/checkpoint state exactly this
        # way. Refusal does NOT write evidence into the refused root.
        try:
            require_sandbox_root(
                state_root,
                context="the offline wiring walk (injected-clock "
                        "simulated sessions)")
        except DevRootError as exc:
            return AcceptanceReport(
                status="BLOCKED_ENV", window_minutes=window,
                blocked_items=(str(exc),), notes=tuple(notes))
        walk = (wiring.walk(minutes=window, state_root=state_root, now=now)
                if wiring is not None else {})
        bars = {k: len(v) for k, v in (walk.get("bars") or {}).items()}
        latency = {k: (v[0]["latency_s"] if v else 0.0)
                   for k, v in (walk.get("bars") or {}).items()}
        if sum(bars.values()) == 0:
            status = "DEV_READY"   # a mute walk proves wiring only
            notes.append("OFFLINE_WIRING_WALK — no real bars claimed")
        else:
            status = "DEV_READY"
            notes.append("dry-run wiring walk — offline stand-in, never "
                         "claim REAL_CONNECTION_VERIFIED")
        report = AcceptanceReport(
            status=status, window_minutes=window,
            offhours_label=offhours_label,
            connect_events=tuple(walk.get("connect_events") or ()),
            bars_per_symbol=bars, latency_samples_s=latency,
            missing_slots=dict(walk.get("missing_slots") or {}),
            receipt_symbols=tuple(walk.get("receipt_symbols") or ()),
            close_clean=bool(walk.get("close_clean", False)),
            factory_label=str(walk.get("factory", "OFFLINE_WIRING_WALK")),
            notes=tuple(notes))
        _write_evidence(report, state_root, now, evidence_dir)
        return report

    # ---- REAL path (credentials + signed record verified above) --------
    # paced window: poll_interval sleeps between steps for the FULL
    # window (review fix 4 — the busy-poll fiction is gone); close
    # cleanliness derives from the actual stop reason; missing slots are
    # computed from the received bars; a forced off-hours window can
    # NEVER claim REAL_CONNECTION_VERIFIED (review fix 10).
    import time as _time

    from apps.market_gateway.alpaca_real_factory import real_sdk_stream_factory
    from apps.market_gateway.alpaca_stream_adapter import (
        AlpacaDataStreamAdapter)
    from apps.market_gateway.auth_guard_transport import (
        AuthorizationGuardTransport)
    from apps.market_gateway.stream_transport import ReconnectingStream, \
        StreamConfig

    pacing = sleep_fn if sleep_fn is not None else _time.sleep
    factory_label = "REAL_alpaca-py_0.45.0" if stream_factory is None \
        else "INJECTED_FACTORY"
    if stream_factory is not None:
        inner_factory = stream_factory
    else:
        sdk_factory = real_sdk_stream_factory()

        def inner_factory() -> Any:
            assert authorization is not None
            adapter = AlpacaDataStreamAdapter(
                authorization, state_root, sdk_stream_factory=sdk_factory)
            return AuthorizationGuardTransport(adapter, authorization)

    symbols = tuple(getattr(authorization, "symbols", ("SPY", "QQQ")))
    received: dict[str, list[dict[str, Any]]] = {}
    events: list[str] = []
    stream = ReconnectingStream(
        StreamConfig(symbols=symbols), inner_factory,
        clock=lambda: dt.datetime.now(dt.timezone.utc), sleep=pacing,
        pump=lambda message: _collect(message, received, events))
    # WALL-CLOCK deadline (§6 live-run fix, 2026-12-08): a step-count
    # budget stretches unboundedly when backoff sleeps pile up — the
    # acceptance window is wall-clock minutes, period. clock_fn is the
    # injectable wall clock (tests advance it via sleep_fn); max_steps
    # stays as an extra hard cap.
    now_fn = clock_fn or (lambda: dt.datetime.now(dt.timezone.utc))
    deadline = now_fn() + dt.timedelta(minutes=window)
    steps = 0
    while now_fn() < deadline:
        if max_steps is not None and steps >= max_steps:
            break
        if not stream.step():
            break
        steps += 1
        pacing(min(poll_interval_s, 1.0))
    stream.stop("STOPPED_BY_CALLER")
    clean = stream.stats.stop_reason == "STOPPED_BY_CALLER"
    bars = {symbol: len(frames) for symbol, frames in received.items()}
    latency = {symbol: (sum(f["latency_s"] for f in frames) / len(frames)
                        if frames else 0.0)
               for symbol, frames in received.items()}
    distinct_minutes = {
        symbol: len({f["t"] for f in frames})
        for symbol, frames in received.items()}
    missing = {symbol: max(0, window - distinct_minutes.get(symbol, 0))
               for symbol in symbols}
    verified = (not offhours_label and stream_factory is None
                and all(bars.get(symbol, 0) > 0 for symbol in ("SPY", "QQQ"))
                and clean)
    status = "REAL_CONNECTION_VERIFIED" if verified else "DEV_READY"
    if offhours_label:
        notes.append("off-hours window: REAL_CONNECTION_VERIFIED is not "
                     "claimable even with bars (directive §6)")
    report = AcceptanceReport(
        status=status,
        window_minutes=window, offhours_label=offhours_label,
        connect_events=tuple(events), bars_per_symbol=bars,
        latency_samples_s=latency, missing_slots=missing,
        receipt_symbols=symbols, close_clean=clean,
        factory_label=factory_label, notes=tuple(notes))
    _write_evidence(report, state_root, now, evidence_dir)
    return report


# -- internals ----------------------------------------------------------------

def _env_get(name: str) -> str | None:
    import os
    return os.environ.get(name)


def _collect(message: Any, received: dict[str, list[dict[str, Any]]],
             events: list[str]) -> None:
    if message.kind == "status":
        events.append(str(message.payload.get("state", "status")))
        return
    if message.kind in ("bar", "correction"):
        payload = message.payload
        try:
            ts = dt.datetime.fromisoformat(
                str(payload.get("timestamp", "")).replace("Z", "+00:00"))
            latency = (message.received_at - ts).total_seconds()
        except (ValueError, TypeError):
            latency = -1.0
        received.setdefault(str(payload.get("symbol", "?")), []).append({
            "symbol": str(payload.get("symbol", "?")),
            "t": str(payload.get("timestamp", "")),
            "received_at": message.received_at.isoformat(),
            "latency_s": latency,
            "close": str(payload.get("close", "")),
            "kind": message.kind,
        })


def _parse_utc(raw: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"NAIVE_TIMESTAMP: {raw!r} carries no UTC offset")
    return parsed.astimezone(dt.timezone.utc)


def _write_evidence(report: AcceptanceReport, state_root: Any,
                    now: dt.datetime, evidence_dir: Path | None) -> None:
    base = evidence_dir
    if base is None:
        try:
            base = state_root.resolve("evidence")
        except Exception:
            base = Path("artifacts") / "r10_state" / "evidence"
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    date = now.astimezone(dt.timezone.utc).date().isoformat()
    path = base / f"REALTIME_FIRST_CONNECTION_GATE_evidence_{date}.md"
    lines = [
        f"# REALTIME_FIRST_CONNECTION_GATE evidence — {date}",
        "",
        f"- status: **{report.status}**",
        f"- window: {report.window_minutes} min (directive §6: 15–30)",
        f"- generated_at: {now.isoformat()}",
        f"- factory: {report.factory_label or 'not constructed'}",
    ]
    if report.blocked_items:
        lines += ["", "## BLOCKED_ENV preconditions (no connection attempted)"]
        lines += [f"- {item}" for item in report.blocked_items]
    if report.offhours_label:
        lines += ["", f"- off-hours handling: {report.offhours_label}"]
    if report.connect_events:
        lines += ["", "## connection events",
                  f"- {'; '.join(report.connect_events)}"]
    if report.bars_per_symbol:
        lines += ["", "## real bars per symbol"]
        lines += [f"- {symbol}: {count} bars, mean latency "
                  f"{report.latency_samples_s.get(symbol, 0.0):.1f}s"
                  for symbol, count in report.bars_per_symbol.items()]
        lines += [f"- missing slots: {dict(report.missing_slots)}",
                  f"- receipt symbols: {list(report.receipt_symbols)}",
                  f"- clean close: {report.close_clean}"]
    lines += ["", "## notes"]
    lines += [f"- {note}" for note in report.notes]
    lines += [
        "",
        "## honesty",
        "- DEV_READY ≠ REAL_CONNECTION_VERIFIED (directive §12).",
        "- This file is generated from the ACTUAL run; nothing is claimed "
        "beyond what the run produced.",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
