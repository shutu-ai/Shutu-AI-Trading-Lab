#!/usr/bin/env python3
"""R11 wave-2 §4 — the fair-competition Group B/C books (one command).

Group B (``group_b_ai_fixed``): the SAME DailyWorkflow pipeline as the
production chain — same config, symbols, costs, decision instants,
next-open fills, risk chain — with the R10 fused view wired through the
C3 bridge and NOTHING else (no Fed info file, no LLM analyzer).

Fair-comparison honesty (directive 2026-12-10 §7): B's baseline is the
PLAIN PIPELINE, while the Group A books run FIXED RULES — different
baselines, so **B−A is NOT the AI increment**. The matched no-AI
control is ``group_b_no_ai`` (same runner, no view,
``--b-book-name group_b_no_ai --skip-group-c``), which the nightly
chain runs beside B every session; **B(view) − B_no_ai** isolates the
R10 AI influence alone.

Group C (``group_c_ai_adaptive``): a deterministic blend of the Group B
pipeline target and the Group D learning-blend target at the SAME asof
(alpha recorded, legs quantized at the engine weight quantum, cash as
the exact residual). Research/learning feedback enters through the D
book's blend weights; AI enters through B. Applied via the documented
``apply_decision`` seam — never a bypass of the gate/risk/OMS chain.

Honesty: INTERNAL_SHADOW only (mock accounts, FAKE_BROKER); the books
are never strategy-effectiveness evidence; a missing R10 view degrades
B to the plain pipeline (disclosed); a missing B/D target degrades C
(disclosed, account untouched). Idempotent per session (DailyWorkflow
session idempotency)."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT / "src"), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trading_lab.business.config import load_config  # noqa: E402
from trading_lab.business.daily import DailyWorkflow  # noqa: E402
from trading_lab.business.types import DecisionOutput  # noqa: E402
from trading_lab.contracts import (  # noqa: E402
    AllocationItem,
    TargetPortfolio,
)
from trading_lab.business.mockexec import RISK_BUDGET_ID  # noqa: E402
from trading_lab.strategy_learning.rebalance import WEIGHT_QUANTUM  # noqa: E402

GROUP_B = "group_b_ai_fixed"
GROUP_C = "group_c_ai_adaptive"

DEFAULT_CONFIG = REPO_ROOT / "configs" / "business_mvp_demo.yaml"
DEFAULT_STATE_ROOT = Path(r"C:\shutu\state\shadow")
DEFAULT_OUTPUT_ROOT = Path(r"C:\shutu\runs\shadow")


def _latest_cycle_target(state_dir: Path,
                         session_iso: str) -> dict[str, str] | None:
    """The allocation a book QUEUED for this session (its pending).
    None = the book has no pending for this session; an EMPTY dict is a
    valid all-cash decision and blends as zero legs (review M-8: an
    all-cash B decision is a decision, not a skip)."""
    state_file = state_dir / "daily_state.json"
    if not state_file.is_file():
        return None
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for pending in reversed(state.get("pending") or []):
        if str(pending.get("session_date")) == session_iso:
            return {str(k): str(v)
                    for k, v in dict(pending.get("allocation") or {})
                    .items()}
    return None


def _blend_weights(b: Mapping[str, str], d: Mapping[str, str],
                   alpha: Decimal) -> dict[str, str]:
    """alpha*B + (1-alpha)*D over the symbol union; legs quantized at
    the engine quantum; cash = the EXACT residual (the 2026-12-07
    lesson: never quantize the cash side upward past the leg sum). A
    rescale (only reachable via per-leg rounding at alpha in [0,1])
    re-quantizes ROUND_DOWN so the post-quantization sum can never
    exceed 1 — a negative cash weight would crash the contract
    (review M-3)."""
    from decimal import ROUND_DOWN
    symbols = sorted(set(b) | set(d))
    blended: dict[str, Decimal] = {}
    for sym in symbols:
        wb = Decimal(str(b.get(sym, "0")))
        wd = Decimal(str(d.get(sym, "0")))
        blended[sym] = (alpha * wb + (Decimal(1) - alpha) * wd) \
            .quantize(WEIGHT_QUANTUM)
    total = sum(blended.values(), Decimal(0))
    if total > Decimal(1):
        scale = Decimal(1) / total
        blended = {s: (w * scale).quantize(WEIGHT_QUANTUM,
                                           rounding=ROUND_DOWN)
                   for s, w in blended.items()}
    return {s: str(w) for s, w in blended.items()}


def _decision_from_weights(weights: Mapping[str, str],
                           asof: dt.datetime, account_id: str,
                           decision_hash: str,
                           rationale: str) -> DecisionOutput:
    kept = {s: Decimal(str(w)).quantize(WEIGHT_QUANTUM)
            for s, w in weights.items() if Decimal(str(w)) > 0}
    cash = Decimal(1) - sum(kept.values(), Decimal(0))
    target = TargetPortfolio(
        account_id=account_id,
        allocation=tuple(AllocationItem(symbol=s, weight=w)
                         for s, w in sorted(kept.items())),
        cash_weight=cash, risk_budget_id=RISK_BUDGET_ID, timestamp=asof)
    return DecisionOutput(
        asof_utc=asof, chosen_strategy_id="group_c_ai_adaptive_blend",
        target=target, no_trade_reasons=(), candidate_scores={},
        rationale=rationale, decision_hash=decision_hash)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot-dir", required=True)
    ap.add_argument("--asof", required=True)
    ap.add_argument("--state-root", default=str(DEFAULT_STATE_ROOT))
    ap.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    ap.add_argument("--r10-view-path", default=None,
                    help="R10 fused view for Group B's C3 bridge; a "
                         "missing file degrades B to the plain pipeline "
                         "(disclosed in the summary)")
    ap.add_argument("--alpha", default="0.5",
                    help="Group C blend weight on the Group B target "
                         "(recorded; the rest rides the Group D blend)")
    ap.add_argument("--b-book-name", default=GROUP_B,
                    help="the B book's directory name. The §7 matched "
                         "no-AI control (directive 2026-12-10) invokes "
                         "this runner WITHOUT --r10-view-path and with "
                         "--b-book-name group_b_no_ai --skip-group-c: "
                         "the SAME pipeline with the view as the ONLY "
                         "difference, so B(view) − B_no_ai is the AI "
                         "influence alone (B−A is NOT — Group A runs "
                         "fixed rules, a different baseline)")
    ap.add_argument("--skip-group-c", action="store_true",
                    help="run ONLY the B book (the no-AI twin never "
                         "blends)")
    args = ap.parse_args(argv)
    # review M-2: validate the blend weight at the CLI boundary — a
    # non-numeric or out-of-range alpha must refuse BEFORE any account
    # is touched (NaN would silently yield an all-cash book; >1 would
    # distort the declared blend through renormalization)
    try:
        alpha = Decimal(str(args.alpha))
    except Exception:  # noqa: BLE001 — InvalidOperation and friends
        print(f"REFUSED: --alpha {args.alpha!r} is not a number",
              file=sys.stderr)
        return 2
    if not alpha.is_finite() or not (Decimal("0") <= alpha <= Decimal("1")):
        # is_finite FIRST: an ordered comparison with NaN itself raises
        print(f"REFUSED: --alpha {args.alpha} outside [0, 1]",
              file=sys.stderr)
        return 2
    if args.b_book_name == GROUP_C:
        print(f"REFUSED: --b-book-name {args.b_book_name!r} collides with "
              "Group C's book", file=sys.stderr)
        return 2
    asof = dt.datetime.fromisoformat(
        args.asof.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    session_iso = asof.astimezone(dt.timezone.utc).date().isoformat()
    config = load_config(DEFAULT_CONFIG)
    account_id = config.mock_execution.account_id
    state_root = Path(args.state_root)
    output_root = Path(args.output_root)

    r10_view = Path(args.r10_view_path) \
        if args.r10_view_path and Path(args.r10_view_path).is_file() \
        else None

    summary: dict[str, object] = {
        "schema": "r11_group_books_v1",
        "asof_utc": asof.isoformat(),
        "session_date": session_iso,
        "honesty": "INTERNAL_SHADOW MOCK_ACCOUNTS — never strategy "
                   "effectiveness evidence",
        "accounts": {},
    }

    # ---- Group B: the pipeline + R10 bridge (nothing else) -------------
    b_book = args.b_book_name
    b_state = state_root / b_book
    wf_b = DailyWorkflow.open(
        config=config, snapshot_dir=Path(args.snapshot_dir),
        state_dir=b_state, r10_view_path=r10_view)
    result_b = wf_b.run_daily_cycle(asof=asof)
    close_b = wf_b.close()
    rec_b = result_b.record
    summary["accounts"][b_book] = {
        "replayed": result_b.replayed,
        "action": rec_b.get("action"),
        "decision_status": rec_b.get("decision_status"),
        "chosen_strategy": rec_b.get("chosen_strategy"),
        "target": rec_b.get("target"),
        "equity": rec_b.get("equity"),
        "r10_receipt": rec_b.get("r10_receipt"),
        "r10_view": ("WIRED" if r10_view is not None
                     else "FILE_MISSING_DEGRADED"),
        "ledger_ok": close_b.get("ledger", {}).get("ok"),
    }

    # ---- Group C: alpha-blend of B's target and D's blend target -------
    # (skipped entirely for the §7 no-AI twin — it never blends)
    alpha = Decimal(str(args.alpha))
    c_state = state_root / GROUP_C
    b_target = None if args.skip_group_c \
        else _latest_cycle_target(b_state, session_iso)
    d_target = None if args.skip_group_c \
        else _latest_cycle_target(state_root / "learning_blend", session_iso)
    if args.skip_group_c:
        pass   # the twin invocation carries no Group C book
    elif b_target is None:
        summary["accounts"][GROUP_C] = {
            "status": "SKIPPED_NO_GROUP_B_PENDING",
            "note": "Group C never fabricates a decision: B has no "
                    "pending for this session, so C's account is "
                    "untouched (honest no-op; an all-cash B decision "
                    "would have blended as zero legs, not skipped)",
        }
    else:
        if d_target is None:
            weights, provenance = dict(b_target), {
                "alpha": str(alpha), "group_b": b_target,
                "group_d": None,
                "note": "D blend target absent — C rides B verbatim "
                        "(disclosed)",
            }
        else:
            weights, provenance = _blend_weights(b_target, d_target,
                                                 alpha), {
                "alpha": str(alpha), "group_b": b_target,
                "group_d": d_target,
            }
        decision = _decision_from_weights(
            weights, asof, account_id,
            decision_hash=f"group-c-blend-{session_iso}-{alpha}",
            rationale="deterministic alpha-blend of the Group B pipeline "
                      "target and the Group D learning-blend target")
        wf_c = DailyWorkflow.open(
            config=config, snapshot_dir=Path(args.snapshot_dir),
            state_dir=c_state, r10_view_path=r10_view)
        result_c = wf_c.apply_decision(asof=asof, decision=decision)
        close_c = wf_c.close()
        rec_c = result_c.record
        summary["accounts"][GROUP_C] = {
            "replayed": result_c.replayed,
            "action": rec_c.get("action"),
            "decision_status": rec_c.get("decision_status"),
            "chosen_strategy": rec_c.get("chosen_strategy"),
            "target": rec_c.get("target"),
            "equity": rec_c.get("equity"),
            "r10_receipt": rec_c.get("r10_receipt"),
            "blend_provenance": provenance,
            "r10_view": ("WIRED" if r10_view is not None
                         else "FILE_MISSING_DEGRADED"),
            "ledger_ok": close_c.get("ledger", {}).get("ok"),
        }

    out_dir = output_root / session_iso
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "group_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True)
        + "\n", encoding="utf-8")
    print(json.dumps({"groups": sorted(summary["accounts"]),
                      "session": session_iso}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
