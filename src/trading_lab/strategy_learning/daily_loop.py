"""R6 B线: the daily learning loop — the preregistered trigger evaluated
every business day, and (when DUE) rolling retraining over the
research-window snapshot with a persistent, idempotent version register.

This module is the strategy_learning-side half of the daily flow (the
entry point is ``scripts/run_learning_daily.py``). On every run:

1. read the version register (default
   ``C:\\shutu\\state\\learning\\versions.json``); a missing register
   means "never trained";
2. evaluate the preregistered monthly trigger
   (``trigger.evaluate_trigger``, DUE at >= 28 days since the last
   recorded training cutoff);
3. NOT_DUE: report the real reason (with the real days remaining) and
   write NOTHING — learning is never fabricated;
4. DUE: derive the three library strategies' daily return streams from
   the research-window snapshot (the SAME method as
   ``scripts/run_c_learning_replay.py``: same strategies, same curve
   basis, same causal monthly replay), roll-train, and append every NEW
   version (deduplicated by the version hash) to the register plus one
   standalone JSON per version containing the version hash, train_end,
   weights and data cutoff.

Idempotency: the learner and the replay are deterministic, so the same
snapshot reproduces the same version hashes; a re-run that produces no
new hash appends nothing and reports ``NO_NEW_VERSION`` honestly
(regardless of how many days have passed since — a stale snapshot
cannot mint fresh versions).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from decimal import Decimal
from pathlib import Path
from typing import Mapping

from trading_lab.backtest.engine import BacktestEngine, DEFAULT_COST
from trading_lab.business.basis_contract import build_basis_contract
from trading_lab.business.research import (
    CurveRecorder,
    run_buy_hold,
    run_long_trend,
    run_vol_target,
)
from trading_lab.business.snapshot_source import load_historical_snapshot
from trading_lab.strategy_learning.trigger import evaluate_trigger
from trading_lab.strategy_learning.weight_learner import (
    LEARNING_METHOD,
    replay_causal_learning,
    version_hash,
)

__all__ = [
    "VERSIONS_SCHEMA", "DEFAULT_MIN_GAP_DAYS", "DEFAULT_STATE_DIR",
    "RESEARCH_WINDOW_START", "STRATEGY_NAMES", "VersionsStateError",
    "load_versions_state", "save_versions_state", "last_train_end_of",
    "strategy_daily_returns", "run_daily_learning",
]

VERSIONS_SCHEMA = "learning_versions_v1"
DEFAULT_MIN_GAP_DAYS = 28
DEFAULT_STATE_DIR = Path(r"C:\shutu\state\learning")
#: the research-window start — the SAME fixed window start as
#: scripts/run_c_learning_replay.py (W0); the window end is the
#: snapshot's own data end (whatever has genuinely arrived)
RESEARCH_WINDOW_START = dt.date(2020, 7, 27)

STRATEGY_NAMES = ("B1_buy_hold_50_50", "long_trend_200", "vol_target_10")


class VersionsStateError(RuntimeError):
    """The version register is missing-but-required, corrupt, or the
    snapshot cannot drive training — fail closed, never guess."""


# ---------------------------------------------------------------------------
# version register (versions.json) — atomic, shape-validated
# ---------------------------------------------------------------------------


def load_versions_state(path: Path) -> dict:
    """Read the register. A missing file yields the fresh never-trained
    state; a present-but-corrupt file raises (fail closed)."""
    path = Path(path)
    if not path.is_file():
        return {"schema": VERSIONS_SCHEMA,
                "learning_method": LEARNING_METHOD,
                "versions": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VersionsStateError(
            f"corrupt version register {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise VersionsStateError(
            f"version register {path} must contain a JSON mapping")
    if payload.get("schema") != VERSIONS_SCHEMA:
        raise VersionsStateError(
            f"version register schema drift: {payload.get('schema')!r} != "
            f"{VERSIONS_SCHEMA!r}")
    versions = payload.get("versions")
    if not isinstance(versions, list):
        raise VersionsStateError(
            f"version register {path} must carry a versions list")
    for record in versions:
        if not isinstance(record, dict) \
                or not isinstance(record.get("version"), str) \
                or not isinstance(record.get("train_end"), str) \
                or not isinstance(record.get("weights"), dict):
            raise VersionsStateError(
                f"version register {path} carries a malformed version "
                f"record: {record!r}")
        try:
            dt.date.fromisoformat(record["train_end"])
        except ValueError as exc:
            raise VersionsStateError(
                f"version register {path}: train_end not an ISO date in "
                f"{record!r}") from exc
    return payload


def save_versions_state(state: Mapping, path: Path) -> None:
    """Write the register atomically (tmp + replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False)
        + "\n", encoding="utf-8")
    os.replace(tmp, path)


def last_train_end_of(state: Mapping) -> dt.date | None:
    """The newest recorded training cutoff (derived from the version
    records themselves — the single source of truth)."""
    train_ends = [dt.date.fromisoformat(v["train_end"])
                  for v in state.get("versions", [])]
    return max(train_ends) if train_ends else None


# ---------------------------------------------------------------------------
# strategy daily returns — the SAME method as run_c_learning_replay.py
# ---------------------------------------------------------------------------


def curve_daily_returns(stamps) -> list[tuple[dt.date, float]]:
    """Contemporaneous equity stamps -> daily log returns.

    Byte-equivalent with ``scripts/run_c_learning_replay.py``'s helper
    of the same name (kept intentionally identical — it is the
    preregistered curve basis; changing one means changing both).
    """
    out: list[tuple[dt.date, float]] = []
    for (ts0, e0, *_), (ts1, e1, *_) in zip(stamps, stamps[1:]):
        if e0 > 0 and e1 > 0 and (ts1.date() - ts0.date()).days <= 31:
            out.append((ts1.date(), math.log(float(e1) / float(e0))))
    return out


def strategy_daily_returns(
    snapshot_dir: Path, *, repo_root: Path,
    window_start: dt.date = RESEARCH_WINDOW_START,
) -> tuple[dict[str, list[tuple[dt.date, float]]], dict[str, str],
           dt.date]:
    """Run the three library strategies over the research-window
    snapshot and derive each one's daily log-return stream — the exact
    method of ``scripts/run_c_learning_replay.py`` (same drivers, same
    engine configuration, same equal-basis contract), with the window
    end taken from the snapshot's own data end."""
    snapshot_dir = Path(snapshot_dir)
    bundle = load_historical_snapshot(snapshot_dir)
    window_end = dt.date.fromisoformat(
        bundle.manifest_summary["window"]["end"])
    if window_end < window_start:
        raise VersionsStateError(
            f"snapshot window ends {window_end.isoformat()} before the "
            f"research-window start {window_start.isoformat()} — nothing "
            "to train on")
    w0 = dt.datetime(window_start.year, window_start.month,
                     window_start.day, tzinfo=dt.timezone.utc)
    w1 = dt.datetime(window_end.year, window_end.month, window_end.day,
                     23, 59, tzinfo=dt.timezone.utc)
    bars = {s: [b for b in v if w0 <= b.ts_event_utc <= w1]
            for s, v in dict(bundle.bars).items()}
    if not bars.get("SPY"):
        raise VersionsStateError(
            "snapshot carries no SPY bars in the research window — the "
            "library strategies cannot be driven (fail closed)")
    spy_closes = [(b.ts_event_utc, b.close) for b in bars["SPY"]]
    contract = build_basis_contract(
        snapshot_dir=snapshot_dir, repo=Path(repo_root),
        window_start=window_start, window_end=window_end,
        initial_cash=Decimal("100000"))

    streams: dict[str, list[tuple[dt.date, float]]] = {}
    for name, driver in (
            ("B1_buy_hold_50_50",
             lambda eng, rec: run_buy_hold(
                 eng, symbols=("SPY", "QQQ"), record=rec)),
            ("long_trend_200",
             lambda eng, rec: run_long_trend(
                 eng, symbol="SPY", ma_n=200, record=rec)),
            ("vol_target_10",
             lambda eng, rec: run_vol_target(
                 eng, symbol="SPY", record=rec, spy_closes=spy_closes))):
        eng = BacktestEngine(bars=bars, initial_cash=Decimal("100000"),
                             seed=0, dataset_hash=contract["dataset_hash"],
                             code_hash=contract["code_sha"])
        eng.cost = DEFAULT_COST
        rec = CurveRecorder(eng)
        driver(eng, rec)
        streams[name] = curve_daily_returns(rec.stamps)
    return streams, contract, window_end


# ---------------------------------------------------------------------------
# the daily entry
# ---------------------------------------------------------------------------


def run_daily_learning(
    *,
    snapshot_dir: Path,
    versions_path: Path,
    versions_dir: Path | None = None,
    today: dt.date,
    min_gap_days: int = DEFAULT_MIN_GAP_DAYS,
    repo_root: Path | None = None,
) -> dict:
    """One daily-loop iteration: evaluate the trigger; on DUE retrain
    from the snapshot and append new versions to the register.

    Returns a result dict whose ``verdict`` is exactly the trigger's
    verdict; ``wrote_versions`` says whether any artifact was written.
    NOT_DUE writes nothing — the honest daily answer is the answer.
    """
    if today is None:
        raise ValueError("today must be the real current date (explicit "
                         "— the daily loop never uses a hidden clock)")
    versions_path = Path(versions_path)
    versions_dir = (Path(versions_dir) if versions_dir is not None
                    else versions_path.parent / "versions")
    repo_root = Path(repo_root) if repo_root is not None \
        else Path(__file__).resolve().parents[3]

    state = load_versions_state(versions_path)
    last_end = last_train_end_of(state)
    trigger = evaluate_trigger(today, last_end, min_gap_days=min_gap_days)
    if trigger["verdict"] != "DUE":
        return {
            "verdict": "NOT_DUE",
            "today": today.isoformat(),
            "reason": trigger["reason"],
            "versions_recorded": len(state.get("versions", [])),
            "wrote_versions": False,
        }

    streams, contract, window_end = strategy_daily_returns(
        snapshot_dir, repo_root=repo_root)
    if window_end > today:
        raise VersionsStateError(
            f"snapshot window ends {window_end.isoformat()}, after the "
            f"trigger date {today.isoformat()} — refusing to train on "
            "sessions that have not genuinely arrived relative to the "
            "declared clock (fail closed; pass the real current date "
            "or a snapshot that ends no later than it)")
    replay = replay_causal_learning(
        daily_returns=streams,
        baseline_weights={n: 1.0 / len(streams) for n in streams})

    # build candidate records FIRST: the register's version identity is
    # recomputed from the weights exactly as they will be registered
    # (sha256(method|train_end|weights), so the register is verifiable
    # from itself; weight_learner's replay reports its internal hash
    # from unrounded weights — both artifacts stay independently
    # verifiable, the register is the daily chain's authority)
    existing = {v["version"] for v in state.get("versions", [])}
    created_at = dt.datetime.now(dt.timezone.utc).isoformat(
        timespec="seconds")
    records: list[dict] = []
    seen: set[str] = set()
    for v in replay["versions"]:
        train_end = dt.date.fromisoformat(v["train_end"])
        weights = {k: round(float(x), 6) for k, x in v["weights"].items()}
        version = version_hash(LEARNING_METHOD, train_end, weights)
        if version in existing or version in seen:
            continue   # already registered (or a replay month collapsing
            # to the same identity) — one version, never double-register
        seen.add(version)
        records.append({
            "version": version,
            "method": LEARNING_METHOD,
            "train_end": v["train_end"],
            "data_cutoff": v["train_end"],
            "weights": weights,
            "applied_days": v["applied_days"],
            "basis_contract_sha256": contract["sessions_sha256"],
            "created_at": created_at,
        })

    if not records:
        return {
            "verdict": "DUE",
            "today": today.isoformat(),
            "reason": trigger["reason"],
            "outcome": "NO_NEW_VERSION",
            "detail": (
                "retraining on the same data reproduced only "
                "already-recorded version identities (idempotent) — "
                "nothing appended; a stale snapshot cannot mint fresh "
                "versions"),
            "snapshot_window_end": window_end.isoformat(),
            "versions_recorded": len(state.get("versions", [])),
            "wrote_versions": False,
        }

    versions_dir.mkdir(parents=True, exist_ok=True)
    for record in records:
        version_file = versions_dir / f"{record['version']}.json"
        tmp = version_file.with_name(version_file.name + ".tmp")
        tmp.write_text(
            json.dumps(record, indent=2, sort_keys=True,
                       ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, version_file)

    new_state = {
        **state,
        "schema": VERSIONS_SCHEMA,
        "learning_method": LEARNING_METHOD,
        "versions": [*state.get("versions", []), *records],
        "last_train_end": records[-1]["train_end"],
        "last_version": records[-1]["version"],
        "updated_at": created_at,
    }
    save_versions_state(new_state, versions_path)
    return {
        "verdict": "DUE",
        "today": today.isoformat(),
        "reason": trigger["reason"],
        "outcome": "NEW_VERSIONS",
        "new_versions": [{"version": r["version"],
                          "train_end": r["train_end"]} for r in records],
        "last_version": records[-1]["version"],
        "last_train_end": records[-1]["train_end"],
        "snapshot_window_end": window_end.isoformat(),
        "versions_recorded": len(new_state["versions"]),
        "wrote_versions": True,
        "replay_verdict": replay["verdict"],
        "learned_blend_total_return_pct": replay[
            "learned_blend_total_return_pct"],
        "baseline_total_return_pct": replay["baseline_total_return_pct"],
    }
