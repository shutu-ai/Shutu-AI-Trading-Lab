#!/usr/bin/env python3
"""R5 multi-strategy shadow accounts: run each fixed strategy's CURRENT
target through an INDEPENDENT DailyWorkflow state dir (real SchemaGate ->
RiskEngine -> OMS -> FakeBroker chain; one isolated account per strategy,
no second OMS). Idempotent per session by construction; decisions made at
``--asof`` stay PENDING until the next session's open (deferred, never
same-stamp)."""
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
from trading_lab.business.shadow import SHADOW_STRATEGIES, build_shadow_decision  # noqa: E402

DEFAULT_CONFIG = REPO_ROOT / "configs" / "business_mvp_demo.yaml"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--state-root", default=r"C:\shutu\state\shadow")
    ap.add_argument("--output-root", default=r"C:\shutu\runs\shadow")
    ap.add_argument("--asof", required=True)
    args = ap.parse_args(argv)
    asof = dt.datetime.fromisoformat(
        args.asof.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    config = load_config(DEFAULT_CONFIG)

    from trading_lab.business.data_source import build_snapshot_view
    view = build_snapshot_view(Path(args.snapshot_dir))
    spy_closes = [b.close for b in view.bars.get("SPY", ())
                  if b.ts_available_utc <= asof]

    out: dict[str, object] = {"asof_utc": asof.isoformat(), "accounts": {}}
    failures = 0
    for sid in SHADOW_STRATEGIES:
        state_dir = Path(args.state_root) / sid
        out_dir = Path(args.output_root) / sid / asof.date().isoformat()
        try:
            marks = {sym: b.close for sym, b in
                     ((sym, view.stores[sym].last_available(sym, asof))
                      for sym in view.stores) if b is not None}
            decision = build_shadow_decision(
                sid, marks=marks,
                spy_closes=spy_closes, asof=asof)
            wf = DailyWorkflow.open(config=config,
                                    snapshot_dir=Path(args.snapshot_dir),
                                    state_dir=state_dir)
            result = wf.apply_decision(asof=asof, decision=decision)
            summary = wf.close()
            rec = result.record
            out["accounts"][sid] = {
                "action": rec.get("action"),
                "session": rec.get("session_date"),
                "decision_status": rec.get("decision_status"),
                "target": rec.get("target"),
                "cash": rec.get("cash"), "positions": rec.get("positions"),
                "equity": rec.get("equity"),
                "reasons": rec.get("reasons"),
                "ledger_ok": summary.get("ledger", {}).get("ok"),
            }
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "shadow_summary.json").write_text(
                json.dumps(out["accounts"][sid], indent=2, ensure_ascii=False,
                           sort_keys=True) + "\n", encoding="utf-8")
            print(f"[shadow] {sid}: action={rec.get('action')} "
                  f"equity={rec.get('equity')}")
        except Exception as exc:  # noqa: BLE001 — one account must not kill the rest
            failures += 1
            out["accounts"][sid] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[shadow] {sid}: FAILED {exc}")
    out["failures"] = failures
    Path(args.output_root).mkdir(parents=True, exist_ok=True)
    (Path(args.output_root) / "shadow_accounts.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
