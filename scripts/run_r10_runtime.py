"""R10 unified runtime CLI (directive §7) — an INDEPENDENT process:
启动、停止、重启恢复、日志及健康监控 without any agent session.

Windows scheduled task (example, NOT wired to ShutuDailyRun):
  schtasks /Create /TN "R10Runtime" /SC MINUTE /MO 1 ^
    /TR "<python> scripts\\run_r10_runtime.py --state-root artifacts\\r10_state"

Graceful stop:   create <state-root>\\runtime\\STOP
Emergency stop:  create <state-root>\\runtime\\STOP_ALL  (also disables
                 future instances until the operator removes the file)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from apps.r10_runtime.runtime import R10Runtime  # noqa: E402
from apps.market_gateway.alpaca_stream_adapter import (  # noqa: E402
    AdapterAuthorization,
    AdapterRefused,
)
from apps.market_gateway.collection_session import (  # noqa: E402
    parse_stream_authorization_record,
)
from apps.info_gateway.source_authorization import (  # noqa: E402
    parse_source_authorization,
)
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402
from trading_lab.data.historical_calendar import (  # noqa: E402
    VersionedMarketCalendar,
)
from trading_lab.data.historical_calendar_supply import (  # noqa: E402
    load_supply_from_config,
)


def _load_source_authorizations(auth_dir: Path) -> dict:
    """Structured authorization records (JSON) from --auth-dir — never
    bare strings (directive §2). A malformed record refuses that source."""
    authorizations = {}
    if not auth_dir.is_dir():
        return authorizations
    for path in sorted(auth_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        auth = parse_source_authorization(payload)
        authorizations[auth.source_id] = auth
    return authorizations


def _load_stream_authorization(record_path: Path) -> AdapterAuthorization:
    payload = json.loads(record_path.read_text(encoding="utf-8"))
    # schema-dispatching entry: Batch-1 strict records and the Batch-2
    # record schema (auth_a_rt_batch2_record_v1) both load here
    record = parse_stream_authorization_record(payload)
    scope = record.license.scope
    # the strict record schema has NO top-level valid_from/valid_until —
    # the window comes from scope.start/end (same convention as the
    # acceptance harness; found on the first real runtime launch,
    # 2026-12-08 §6)
    return AdapterAuthorization(
        record,
        symbols=tuple(scope.symbols), feed=str(scope.feed),
        valid_from=dt.datetime.combine(scope.start, dt.time.min,
                                       tzinfo=dt.timezone.utc),
        valid_until=dt.datetime.combine(scope.end, dt.time.min,
                                        tzinfo=dt.timezone.utc),
        revoked=False)


def _parse_utc(raw: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"NAIVE_TIMESTAMP: {raw!r} carries no UTC offset")
    return parsed.astimezone(dt.timezone.utc)


def _fallback_calendar() -> VersionedMarketCalendar | None:
    """The operator-maintained calendar supply (configs/current_calendar.yaml)
    — honest sourcing; a fixture calendar with example.invalid sources
    never gates a real runtime. None → the runtime runs without session
    lifecycle (sources still poll on their own cadence)."""
    try:
        return VersionedMarketCalendar.from_supply(
            load_supply_from_config(
                REPO_ROOT / "configs" / "current_calendar.yaml"))
    except Exception:
        return None


class _OfflineCalendarStub:
    """A no-op calendar for offline --once runs (the stream module is
    BLOCKED_ENV without credentials; should_poll does not consult it)."""


def _single_instance_guard(state_root: Path) -> None:
    """2026-12-09 directive §2/§3: ONE collection instance per account —
    a pid-file lock; a second launcher exits before any wire.

    Windows liveness probe uses OpenProcess (PROCESS_QUERY_LIMITED_
    INFORMATION) — NEVER os.kill(pid, 0), which on Windows maps to
    TerminateProcess semantics and can kill the probed process or raise
    WinError 87 (both observed 2026-12-09 §6)."""
    lock = state_root / "runtime" / "runtime.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        try:
            old_pid = int(lock.read_text(encoding="utf-8").strip())
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, old_pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                print(json.dumps({"runtime": "ALREADY_RUNNING",
                                  "pid": old_pid}))
                raise SystemExit(3)
        except (ValueError, OSError):
            pass   # stale/garbage lock — take over
    import os
    lock.write_text(str(os.getpid()), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", default=str(
        REPO_ROOT / "artifacts" / "r10_state"))
    parser.add_argument("--auth-dir", default=str(
        REPO_ROOT / "docs" / "auth" / "sources"))
    parser.add_argument("--stream-auth-record", default=None,
                        help="signed AUTH-A-RT JSON record path")
    parser.add_argument("--deepseek-activation", default=str(
        REPO_ROOT / "configs" / "provider_activation_r10.yaml"))
    parser.add_argument("--once", action="store_true",
                        help="one tick then exit (offline verification)")
    parser.add_argument("--interval-s", type=float, default=60.0)
    args = parser.parse_args()

    state_root = DevStateRoot.bind(args.state_root)
    _single_instance_guard(state_root.path if hasattr(state_root, 'path') else Path(args.state_root))
    authorizations = _load_source_authorizations(Path(args.auth_dir))
    calendar = _fallback_calendar()
    stream_authorization = None
    if args.stream_auth_record:
        if calendar is None:
            print(json.dumps({"stream": (
                "BLOCKED_ENV: a trusted operator calendar supply is "
                "required for the session lifecycle (configs/"
                "current_calendar.yaml unreadable)")}))
            stream_authorization = None
        else:
            try:
                stream_authorization = _load_stream_authorization(
                    Path(args.stream_auth_record))
            except (AdapterRefused, ValueError, KeyError) as exc:
                print(json.dumps({"stream": f"BLOCKED_ENV: {exc}"}))
                stream_authorization = None

    runtime = R10Runtime(
        state_root=state_root,
        calendar=calendar if calendar is not None else _OfflineCalendarStub(),
        source_authorizations=authorizations,
        stream_authorization=stream_authorization,
        deepseek_activation_path=Path(args.deepseek_activation),
    )
    if args.once:
        report = runtime.tick()
        print(json.dumps({
            "tick_index": report.tick_index,
            "phase": report.phase,
            "stream_state": report.stream_state,
            "source_results": dict(report.source_results),
            "analyses_triggered": report.analyses_triggered,
            "stops": list(report.stops),
        }, sort_keys=True))
        return 0
    runtime.run_forever(interval_s=args.interval_s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
