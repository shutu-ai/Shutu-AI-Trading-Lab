"""Experiment Basis Contract (R4 T1.4) — machine-checked equal-basis
facts binding every competitor in one study. A competition verdict may
only be produced when ALL arms carry the SAME contract; the contract's
identifiers are computed from real artifacts (snapshot hash, exact
session list, git SHA) — placeholder strings never satisfy it."""

from __future__ import annotations

import datetime as dt
import hashlib
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Sequence

from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.data.calendar import ET

__all__ = ["build_basis_contract", "assert_equal_basis",
           "BasisMismatch"]

_FIELDS = (
    "snapshot_sha256", "dataset_hash", "sessions_sha256", "window_start",
    "window_end", "session_count", "pit_level", "license_status",
    "initial_cash", "symbols", "cost_model", "execution_rule",
    "curve_basis", "code_sha", "stress_factors",
)


class BasisMismatch(ValueError):
    """Two arms claim the same study but their contracts differ."""


def _git_sha(repo: Path) -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True,
            text=True, timeout=10, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN_GIT_SHA"


def build_basis_contract(
    *,
    snapshot_dir: Path,
    repo: Path,
    window_start: dt.date,
    window_end: dt.date,
    initial_cash: Decimal,
    symbols: Sequence[str] = ("SPY", "QQQ"),
    cost_model: str = "formal-defaults($1/trade+0.1%spread+0.05%slip)",
    execution_rule: str = "research-cash-v2;decision@PIT-available-close;fill@next-open",
    curve_basis: str = "one close per session; full-window initial cash; "
                       "period-start base for segment returns",
    stress_factors: Sequence[int] = (1, 2, 3),
) -> dict[str, str]:
    """Compute the equal-basis contract from REAL artifacts."""
    manifest_path = Path(snapshot_dir) / "collection_manifest.json"
    snapshot_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    bundle = load_historical_snapshot(Path(snapshot_dir))
    sessions = sorted({b.ts_event_utc.astimezone(ET).date()
                       for series in bundle.bars.values()
                       for b in series
                       if window_start <= b.ts_event_utc.date() <= window_end})
    sessions_sha = hashlib.sha256(
        "\n".join(s.isoformat() for s in sessions).encode("utf-8")).hexdigest()
    return {
        "snapshot_sha256": snapshot_sha,
        "dataset_hash": bundle.dataset_hash,
        "sessions_sha256": sessions_sha,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "session_count": str(len(sessions)),
        "pit_level": str(bundle.manifest_summary.get("pit_level")),
        "license_status": str(bundle.manifest_summary.get("license_status")),
        "initial_cash": str(initial_cash),
        "symbols": ",".join(sorted(symbols)),
        "cost_model": cost_model,
        "execution_rule": execution_rule,
        "curve_basis": curve_basis,
        "code_sha": _git_sha(repo),
        "stress_factors": ",".join(str(f) for f in stress_factors),
    }


def assert_equal_basis(contracts: Mapping[str, Mapping[str, str]],
                       *, fields: Sequence[str] = _FIELDS) -> None:
    """Every arm's contract must carry identical values for every bound
    field — otherwise no equal-basis competition verdict is produced."""
    names = sorted(contracts)
    if len(names) < 2:
        return
    ref_name = names[0]
    ref = contracts[ref_name]
    for other_name in names[1:]:
        other = contracts[other_name]
        differing = [f for f in fields if str(ref.get(f)) != str(other.get(f))]
        if differing:
            detail = ", ".join(
                f"{f}: {ref.get(f)!r} != {other.get(f)!r}" for f in differing)
            raise BasisMismatch(
                f"equal-basis violation between {ref_name!r} and "
                f"{other_name!r}: differing fields {differing} ({detail})")
    for name, contract in contracts.items():
        for f in ("dataset_hash", "code_sha"):
            v = str(contract.get(f, ""))
            if not v or v in ("r3", "r4", "NONE", "UNKNOWN_GIT_SHA") or len(v) < 8:
                raise BasisMismatch(
                    f"arm {name!r}: field {f} carries a placeholder "
                    f"({v!r}) — contracts bind REAL hashes only")
