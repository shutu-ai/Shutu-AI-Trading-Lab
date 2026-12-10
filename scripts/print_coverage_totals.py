"""Print the full-session coverage totals (post-verification readout)."""

from __future__ import annotations

import json
import sys

path = (r"C:\dev-projects\Shutu-AI-Trading-Lab\.claude\worktrees"
        r"\business-mvp-v01\artifacts\r10_state\stream"
        r"\coverage_full_session_2026-12-09.json")
doc = json.load(open(path, encoding="utf-8"))
syms = doc["symbols"]
print("symbol | realtime | backfill | merged | missing | missed | vendor_absent")
tot = dict(rt=0, bf=0, mg=0, ms=0, mi=0, va=0)
for s, v in sorted(syms.items()):
    vc = (doc.get("vendor_cross_check") or {}).get(s, {})
    mi = vc.get("missed", "-")
    va = vc.get("vendor_absent", "-")
    print(f"{s} | {v['realtime_minutes']} | {v['backfill_minutes']} | "
          f"{v['merged_minutes']} | {v['missing_minutes']} | {mi} | {va}")
    tot["rt"] += v["realtime_minutes"]
    tot["bf"] += v["backfill_minutes"]
    tot["mg"] += v["merged_minutes"]
    tot["ms"] += v["missing_minutes"]
    if isinstance(mi, int):
        tot["mi"] += mi
    if isinstance(va, int):
        tot["va"] += va
print(f"TOTAL | {tot['rt']} | {tot['bf']} | {tot['mg']} | {tot['ms']} | "
      f"{tot['mi']} | {tot['va']}")
exp = doc["expected_minutes_per_symbol"] * len(syms)
print("expected total:", exp)
print("merged coverage overall:", round(tot["mg"] / exp, 4))
print("realtime coverage overall:", round(tot["rt"] / exp, 4))
