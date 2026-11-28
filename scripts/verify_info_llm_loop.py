#!/usr/bin/env python3
"""Real information->analyzer->LLM loop VERIFICATION (C线, R1).

Exercises the real provider chain end-to-end over an already-fetched
events file:

    load_info_events (strict offline loader)
      -> RuleInformationAnalyzer            (no network, no cost)
      -> LLMInformationAnalyzer(real client) (CostLedger-gated DeepSeek)

HONESTY (printed and written into the report): this is a PIPELINE
VERIFICATION, not a cycle decision. It never enters daily_state, never
produces an order, and never substitutes for the PIT gate of a real
daily cycle — an event fetched after a session's decision cutoff is
correctly NOT usable for that session (the Saturday-window case this
script documents); the next real cycle consumes it through the normal
gate.

Exit codes: 0 verified ( assessments recorded, whatever their status);
2 usage refusal; 3 LLM loop failed (credential/budget/refusal).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from apps.llm_gateway.deepseek_client import (  # noqa: E402
    ActivationRefused,
    CostedDeepSeekClient,
    load_activation,
)
from trading_lab.business.analyzers import (  # noqa: E402
    LLMInformationAnalyzer,
    RuleInformationAnalyzer,
)
from trading_lab.business.information import load_info_events  # noqa: E402

EXIT_OK = 0
EXIT_USAGE_REFUSED = 2
EXIT_LLM_FAILED = 3

_MAX_EVENTS = 3   # keeps real spend within the trial cap (1 LLM call each)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_info_llm_loop",
        description=(
            "PIPELINE VERIFICATION: run RULE + real-LLM analyzers over "
            "fetched information events (cost-gated; never a cycle "
            "decision)."))
    parser.add_argument("--events-file", required=True, metavar="JSONL")
    parser.add_argument("--llm-activation", required=True, metavar="YAML")
    parser.add_argument("--output-dir", required=True, metavar="DIR")
    parser.add_argument("--asof", default=None,
                        help="visibility check instant (default: now UTC)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    asof = (dt.datetime.now(dt.timezone.utc) if not args.asof
            else dt.datetime.fromisoformat(
                args.asof.replace("Z", "+00:00")))
    if asof.tzinfo is None:
        print("REFUSED: --asof must be timezone-aware", file=sys.stderr)
        return EXIT_USAGE_REFUSED
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    bundle = load_info_events([Path(args.events_file)])
    usable = bundle.usable(asof)[: _MAX_EVENTS]
    report: dict[str, object] = {
        "kind": "INFO_LLM_PIPELINE_VERIFICATION_NOT_A_CYCLE_DECISION",
        "asof_utc": asof.isoformat(),
        "events_file": str(args.events_file),
        "events_loaded": len(bundle.events),
        "events_rejected": len(bundle.rejected),
        "events_usable": [e.event_id for e in usable],
        "pit_note": (
            "usable = max(available_at, received_at) <= asof; an event "
            "that arrived after a session's decision cutoff is honestly "
            "not usable for that session — the next real cycle consumes "
            "it through the normal gate"),
        "assessments": [],
    }
    if not usable:
        report["note"] = (
            "NO_USABLE_EVENTS_AT_ASOF — nothing was sent to the model "
            "(never fabricate a call to fill a metric)")
        (output_dir / "llm_loop_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        print("[verify] NO_USABLE_EVENTS_AT_ASOF — no LLM call made "
              "(honest refusal, recorded in the report)")
        return EXIT_OK

    activation = None
    try:
        activation = load_activation(Path(args.llm_activation))
    except ActivationRefused as exc:
        print(f"REFUSED: LLM activation refused: {exc}", file=sys.stderr)
        return EXIT_USAGE_REFUSED
    client = CostedDeepSeekClient(
        activation, call_log_path=output_dir / "llm_calls.jsonl")
    rule = RuleInformationAnalyzer()
    llm = LLMInformationAnalyzer(client, f"deepseek:{activation.model}:v1")

    try:
        for event in usable:
            valid_until = asof + dt.timedelta(days=5)
            for analyzer in (rule, llm):
                assessment = analyzer.assess(event, asof, valid_until)
                report["assessments"].append(json.loads(
                    assessment.model_dump_json()))
    except RuntimeError as exc:
        print(f"LLM_LOOP_FAILED: {exc}", file=sys.stderr)
        print("  quantitative market-data path is NOT affected",
              file=sys.stderr)
        (output_dir / "llm_loop_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        return EXIT_LLM_FAILED

    ledger = client.ledger
    report["llm"] = {
        "provider": f"deepseek:{activation.model}",
        "calls": client.calls_made,
        "spent_usd": str(ledger.spent_usd),
        "budget_usd": str(ledger.budget_usd),
        "remaining_usd": str(ledger.remaining_usd),
        "call_log": str(output_dir / "llm_calls.jsonl"),
    }
    (output_dir / "llm_loop_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print(f"[verify] {len(usable)} event(s) analyzed "
          f"(RULE + real LLM): {', '.join(e.event_id for e in usable)}")
    for assessment in report["assessments"]:
        print(f"  {assessment['analyzer']}: "
              f"{assessment['category']}/{assessment['direction']} "
              f"conf={assessment['confidence']} "
              f"status={assessment['status']}")
    print(f"  llm     : {client.calls_made} call(s), spent "
          f"${ledger.spent_usd} of ${ledger.budget_usd}")
    print("  honesty : PIPELINE VERIFICATION — not a cycle decision, no "
          "orders, daily cycle consumes events only through the PIT gate")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
