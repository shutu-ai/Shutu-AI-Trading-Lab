#!/usr/bin/env python3
"""R6 B线: the LEARNING-BLEND shadow account — the registered learning
version's weights (versions.json, newest entry) built into the day's
blend target and applied through an INDEPENDENT DailyWorkflow state dir
(default ``C:\\shutu\\state\\shadow\\learning_blend``; the real
SchemaGate -> RiskEngine -> OMS -> FakeBroker chain, PENDING ->
next-open semantics — nothing fills before the market opens).

Rebalancing is preregistered: only symbols whose target/current weight
gap reaches the band (0.05) move (``strategy_learning.rebalance``);
inside the band the account keeps its current weight. Costs are the
engine's own fees.

Honesty (repo discipline §7): an untrained register (no version yet)
writes NOTHING and exits 0 with the real status — learning is never
fabricated. A corrupt register, unusable snapshot, or refused blend is
an infrastructure failure (exit 5). Each run also updates the
Champion–Challenger state (``strategy_learning.challenger``; status
recording only — no auto-promotion) and drives the DAILY degradation
watchdog (``strategy_learning.daily_degradation``: the account's own
engine-flow stream judged for the active version, appended to
``state\\learning\\degradation_daily.json`` with NOT_EVALUABLE recorded
honestly) — both fail-soft, so a watchdog failure never fails the
shadow account.

Exit codes: 0 = cycle completed (or honestly untrained); 2 = usage
refusal; 5 = infrastructure failure.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from trading_lab.business.config import load_config  # noqa: E402
from trading_lab.business.daily import DailyWorkflow  # noqa: E402
from trading_lab.strategy_learning.blend import (  # noqa: E402
    LEARNING_BLEND_ID,
    blend_exposures,
    build_blend_decision,
    latest_version,
)
from trading_lab.strategy_learning.challenger import (  # noqa: E402
    DEFAULT_STATE_PATH as CHALLENGER_DEFAULT_STATE,
    run_challenger_evaluation,
)
from trading_lab.strategy_learning.daily_degradation import (  # noqa: E402
    DEFAULT_STATE_PATH as DEGRADATION_DEFAULT_STATE,
    run_daily_degradation,
)
from trading_lab.strategy_learning.daily_loop import (  # noqa: E402
    VersionsStateError,
    load_versions_state,
)
from trading_lab.strategy_learning.rebalance import (  # noqa: E402
    band_rebalance_target,
    current_weights,
    rebalance_gaps,
)

DEFAULT_CONFIG = REPO_ROOT / "configs" / "business_mvp_demo.yaml"
DEFAULT_VERSIONS = Path(r"C:\shutu\state\learning\versions.json")
DEFAULT_STATE_ROOT = Path(r"C:\shutu\state\shadow")
DEFAULT_OUTPUT_ROOT = Path(r"C:\shutu\runs\shadow")

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_INFRA = 5


def _parse_asof(raw: str) -> dt.datetime | None:
    """None when unusable (the caller prints the usage refusal)."""
    try:
        asof = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if asof.tzinfo is None or asof.utcoffset() is None:
        return None
    return asof.astimezone(dt.timezone.utc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="R6 B-line learning-blend shadow account")
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--asof", required=True)
    ap.add_argument("--versions-file", default=str(DEFAULT_VERSIONS))
    ap.add_argument("--state-root", default=str(DEFAULT_STATE_ROOT),
                    help="shadow state root (default "
                         r"C:\shutu\state\shadow); the blend account "
                         "lives in <state-root>/learning_blend")
    ap.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    ap.add_argument("--band", type=str, default="0.05",
                    help="rebalance weight band (default 0.05)")
    ap.add_argument("--skip-challenger", action="store_true",
                    help="skip the Champion-Challenger state update")
    ap.add_argument("--challenger-state",
                    default=str(CHALLENGER_DEFAULT_STATE))
    ap.add_argument("--skip-degradation", action="store_true",
                    help="skip the DAILY degradation evaluation")
    ap.add_argument("--degradation-state",
                    default=str(DEGRADATION_DEFAULT_STATE))
    ap.add_argument("--today", default=None,
                    help="ISO date for the challenger clock "
                         "(default the real current date)")
    ap.add_argument("--repo-root", default=None)
    args = ap.parse_args(argv)

    asof = _parse_asof(args.asof)
    if asof is None:
        print(f"[learning-shadow] USAGE: --asof must be a timezone-"
              f"aware ISO datetime, got {args.asof!r}", file=sys.stderr)
        return EXIT_USAGE
    try:
        band = Decimal(args.band)
    except ArithmeticError:
        band = Decimal("-1")
    if band < 0:
        print(f"[learning-shadow] USAGE: --band must be a non-negative "
              f"decimal, got {args.band!r}", file=sys.stderr)
        return EXIT_USAGE
    if args.today:
        try:
            today = dt.date.fromisoformat(args.today)
        except ValueError:
            print(f"[learning-shadow] USAGE: --today must be an ISO "
                  f"date, got {args.today!r}", file=sys.stderr)
            return EXIT_USAGE
    else:
        today = dt.date.today()   # the real clock, at the real entry

    versions_path = Path(args.versions_file)

    # -- the honest untrained answer: nothing written, exit 0 ---------
    try:
        state = load_versions_state(versions_path)
    except VersionsStateError as exc:
        print(f"[learning-shadow] INFRA_FAILURE: {exc}", file=sys.stderr)
        return EXIT_INFRA
    versions = list(state.get("versions", []))
    if not versions:
        print(json.dumps({
            "status": "NO_REGISTERED_VERSION",
            "reason": (f"the learning register "
                       f"({versions_path}) carries no version — the "
                       "learning blend does not exist yet; nothing "
                       "was written (learning is never fabricated)"),
            "asof_utc": asof.isoformat(),
            "wrote": False,
        }, indent=2, sort_keys=True, ensure_ascii=False))
        print("[learning-shadow] NO_REGISTERED_VERSION — exit 0 "
              "(untrained is a normal outcome)")
        return EXIT_OK

    latest = latest_version(versions)
    weights = {k: float(v) for k, v in dict(latest["weights"]).items()}
    source = latest.get("source")
    version_id = str(latest["version"])

    # -- Champion-Challenger status (fail-soft, recording only) ------
    challenger_result: dict[str, object] = {"skipped": True}
    if not args.skip_challenger:
        try:
            challenger_result = run_challenger_evaluation(
                snapshot_dir=Path(args.snapshot_dir),
                versions_path=versions_path,
                state_path=Path(args.challenger_state),
                today=today,
                repo_root=Path(args.repo_root) if args.repo_root
                else REPO_ROOT)
        except Exception as exc:  # noqa: BLE001 — fail-soft by design
            challenger_result = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[learning-shadow] challenger update FAILED: {exc} "
                  "(fail-soft; the shadow account still runs)",
                  file=sys.stderr)

    # -- the blend target through the real engine chain ---------------
    out: dict[str, object] = {"asof_utc": asof.isoformat()}
    try:
        from trading_lab.business.data_source import build_snapshot_view
        view = build_snapshot_view(Path(args.snapshot_dir))
        marks = {sym: b.close for sym, b in
                 ((sym, view.stores[sym].last_available(sym, asof))
                  for sym in view.stores) if b is not None}
        spy_closes = [b.close for b in view.bars.get("SPY", ())
                      if b.ts_available_utc <= asof]

        state_dir = Path(args.state_root) / LEARNING_BLEND_ID
        wf = DailyWorkflow.open(config=load_config(DEFAULT_CONFIG),
                                snapshot_dir=Path(args.snapshot_dir),
                                state_dir=state_dir)

        # preregistered rebalance: only gaps >= the band move
        equity = wf.runner.ledger.equity(marks)
        current = current_weights(wf.runner.ledger.positions, marks,
                                  equity)
        blend_target = blend_exposures(weights, spy_closes=spy_closes,
                                       marks=marks)
        applied = band_rebalance_target(blend_target, current, band=band)
        gaps = rebalance_gaps(blend_target, current)

        decision = build_blend_decision(
            weights, version=version_id, marks=marks,
            spy_closes=spy_closes, asof=asof,
            applied_weights=applied, source=source)
        result = wf.apply_decision(asof=asof, decision=decision)
        rec = result.record
        summary = wf.close()

        # -- DAILY degradation watchdog (fail-soft; the account's own
        # engine-flow stream judged for the active version, decoupled
        # from the learning cycle) ------------------------------------
        degradation_result: dict[str, object] = {"skipped": True}
        if not args.skip_degradation:
            try:
                degradation_result = run_daily_degradation(
                    shadow_state_dir=state_dir,
                    versions_path=versions_path,
                    state_path=Path(args.degradation_state),
                    today=today)
            except Exception as exc:  # noqa: BLE001 — fail-soft by design
                degradation_result = {"error": f"{type(exc).__name__}: {exc}"}
                print(f"[learning-shadow] daily degradation FAILED: {exc} "
                      "(fail-soft; the shadow account still ran)",
                      file=sys.stderr)

        out.update({
            "status": "APPLIED",
            "version": version_id,
            "source": source,
            "train_end": latest.get("train_end"),
            "blend_weights": weights,
            "blend_target": {k: str(v)
                             for k, v in sorted(blend_target.items())},
            "current_weights": {k: str(v)
                                for k, v in sorted(current.items())},
            "gaps": {k: str(v) for k, v in sorted(gaps.items())},
            "applied_weights": {k: str(v)
                                for k, v in sorted(applied.items())},
            "band": str(band),
            "decision": {"strategy_id": LEARNING_BLEND_ID,
                         "rationale": decision.rationale,
                         "decision_hash": decision.decision_hash},
            "action": rec.get("action"),
            "decision_status": rec.get("decision_status"),
            "session": rec.get("session_date"),
            "target": rec.get("target"),
            "cash": rec.get("cash"), "positions": rec.get("positions"),
            "equity": rec.get("equity"),
            "reasons": rec.get("reasons"),
            "ledger_ok": summary.get("ledger", {}).get("ok"),
            "idempotent_replay": result.replayed,
            "challenger": challenger_result,
            "degradation_daily": degradation_result,
            "wrote": True,
        })

        out_dir = (Path(args.output_root) / LEARNING_BLEND_ID
                   / asof.date().isoformat())
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "learning_shadow_summary.json").write_text(
            json.dumps(out, indent=2, ensure_ascii=False, sort_keys=True)
            + "\n", encoding="utf-8")
        agg_path = Path(args.output_root) / "learning_blend.json"
        agg_path.parent.mkdir(parents=True, exist_ok=True)
        agg_path.write_text(
            json.dumps(out, indent=2, ensure_ascii=False, sort_keys=True)
            + "\n", encoding="utf-8")
        print(json.dumps(out, indent=2, sort_keys=True,
                         ensure_ascii=False))
        print(f"[learning-shadow] {LEARNING_BLEND_ID}: "
              f"version={version_id} action={rec.get('action')} "
              f"equity={rec.get('equity')} ledger_ok={out['ledger_ok']}")
        return EXIT_OK
    except Exception as exc:  # noqa: BLE001 — one honest infra failure
        out.update({"status": "INFRA_FAILURE",
                    "error": f"{type(exc).__name__}: {exc}",
                    "challenger": challenger_result,
                    "wrote": False})
        print(json.dumps(out, indent=2, sort_keys=True,
                         ensure_ascii=False), file=sys.stderr)
        print(f"[learning-shadow] INFRA_FAILURE: {exc}", file=sys.stderr)
        return EXIT_INFRA


if __name__ == "__main__":
    sys.exit(main())
