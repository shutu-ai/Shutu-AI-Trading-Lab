"""Shared fixtures for the offline wrapper suites (temporal, semantics,
recovery): sandbox roots, fixture secrets, shim response builders, the
sandboxed runner."""

from __future__ import annotations

import json
from pathlib import Path

from .harness import ShimPython, build_fixture_repo, run_wrapper

VALID_RECORD = {
    "authorization_ref": "AUTH-A-CONTINUOUS-20261130",
    "attested_by": "operator", "attested_at": "2026-11-30T00:00:00Z",
    "kind": "continuous_trading_days",
    "scope": {"symbols": ["SPY", "QQQ"], "start": "2026-11-30",
              "end": "2026-12-31", "budget": 6, "per_trading_day_budget": 6},
}

BOUNDED_1203 = "2026-12-03T14:30:00+00:00"
BOUNDED_1204 = "2026-12-04T14:30:00+00:00"


def make_secrets(tmp_path: Path, record: dict | None = VALID_RECORD) -> Path:
    d = tmp_path / "secrets"
    d.mkdir(parents=True, exist_ok=True)
    (d / "alpaca.env.ps1").write_text(
        # obviously-fake PLACEHOLDER values — the repo secret scanner's
        # placeholder allowlist (^placeholder.*) admits them, so the
        # fixture stays scannable and credential-free
        "$env:APCA_API_KEY_ID = 'placeholder-fixture-key-id'\n"
        "$env:APCA_API_SECRET_KEY = 'placeholder-fixture-secret'\n",
        encoding="utf-8")
    (d / "deepseek.env.ps1").write_text(
        "$env:DEEPSEEK_API_KEY = 'fixture-ds'\n", encoding="utf-8")
    (d / "provider_activation.yaml").write_text(
        "provider: fixture\n", encoding="utf-8")
    if record is not None:
        (d / "continuous_data_authorization_record.json").write_text(
            json.dumps(record), encoding="utf-8")
    return d


def deriv(target: str, bounded: str, last: str = "2026-12-02") -> str:
    return json.dumps({
        "last_session": last, "next_session": target,
        "supply_valid_until": "2026-12-31", "target_session": target,
        "decision_asof_utc": bounded, "information_available_at": bounded,
        "availability_basis": "prev_bar_available_at"})


def cycle_summary(action: str = "PENDING", session: str = "2026-12-03",
                  cut: str = "2026-12-02T21:00:00+00:00",
                  status: str = "PENDING",
                  idempotent_replay: bool = False) -> dict:
    return {"mode": "daily", "workflow_version": "business-daily-v0.3",
            "idempotent_replay": idempotent_replay, "pending_open": 1,
            "record": {"cycle_id": "dcy-fixture", "action": action,
                       "decision_status": status,
                       "session_date": session,
                       "data": {"data_cut_utc": {"SPY": cut, "QQQ": cut}}},
            "timing": {"decision_instant_utc": "x"}}


def success_responses(deriv_ans: str, cycle_session: str, cycle_asof: str,
                      list_sessions: list[str] | None = None,
                      session_asofs: dict[str, str] | None = None,
                      summary_overrides: dict | None = None, *,
                      collect_end: str = "2026-12-04",
                      merged_end: str | None = None) -> dict:
    """One full success chain for the shim. ``summary_overrides`` deep-
    merges into the cycle summary payload (e.g. replay variants).
    ``collect_end`` is the --last-session-on-or-before answer (the
    wrapper's collection-range END); ``merged_end`` is the merged
    manifest's window.end the wrapper re-derives the DECISION target
    from (default = ``cycle_session``)."""
    deriv_entries: list[dict] = [{"stdout": deriv_ans, "exit": 0},
                                 {"exit": 0, "stdout": json.dumps(
                                     {"requested": "x", "session": collect_end})}]
    if list_sessions is not None:
        deriv_entries.append({"exit": 0, "stdout": json.dumps(
            {"sessions": list_sessions})})
    for iso, asof in sorted((session_asofs or {}).items()):
        deriv_entries.append({"exit": 0, "stdout": json.dumps({
            "target_session": iso, "decision_asof_utc": asof,
            "information_available_at": asof,
            "availability_basis": "prev_bar_available_at"})})
    # bounded sessions decided by the loop; ``None`` keeps the legacy
    # single-cycle default, ``{}`` means a NORMAL real-clock-only night
    cycle_calls = (len(session_asofs) if session_asofs is not None else 1)
    # a NORMAL-mode target cycle runs at the real clock (no bounded
    # helper answer) — it needs its own shim entry beyond the bounded ones
    target_cycle = 0 if cycle_session in (session_asofs or {}) else 1
    base_summary = cycle_summary(session=cycle_session)
    if summary_overrides:
        for key, value in summary_overrides.items():
            if isinstance(value, dict) and isinstance(base_summary.get(key), dict):
                base_summary[key].update(value)
            else:
                base_summary[key] = value

    def _cycle_entry() -> dict:
        return {"exit": 0, "stdout": "ok",
                "write": {"argv_flag": "--output-dir",
                          "filename": "summary.json",
                          "content": base_summary}}

    # the idempotency replay (the cycle shim's LAST call) serves an
    # actually-idempotent record — the fresh decision cycle does not
    replay_summary = dict(base_summary)
    replay_summary["idempotent_replay"] = True
    cycle_entries = ([_cycle_entry() for _ in range(cycle_calls + target_cycle)]
                     + [{"exit": 0, "stdout": "ok",
                         "write": {"argv_flag": "--output-dir",
                                   "filename": "summary.json",
                                   "content": replay_summary}}])

    # the shadow books run once per DECIDED session (review finding #4):
    # bounded sessions + the target cycle
    decided_sessions = cycle_calls + target_cycle
    return {
        "next_trading_day.py": deriv_entries,
        "update_market_data.py": [
            {"exit": 0, "stdout": '{"status": "COLLECTED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "update_manifest.json",
                       "content": {"status": "COLLECTED", "symbols": {
                           "SPY": {"row_count": 1},
                           "QQQ": {"row_count": 1}}}}}],
        "merge_market_data.py": [
            {"exit": 0, "stdout": '{"status": "MERGED"}',
             "write": {"argv_flag": "--output-dir",
                       "filename": "collection_manifest.json",
                       "content": {"schema": "collection_manifest_v1",
                                   "window": {
                                       "start": "2020-07-27",
                                       "end": merged_end or cycle_session}}}}],
        "fetch_info_events.py": [
            {"exit": 0, "stdout": "", "write": {
                "argv_flag": "--output-dir", "filename": "events.jsonl",
                "content": []}}],
        "run_business_mvp.py": cycle_entries,
        "run_shadow_accounts.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(decided_sessions)],
        "run_learning_daily.py": [
            {"exit": 0,
             "stdout": json.dumps({"verdict": "DUE", "wrote_versions": 2})}],
        "run_learning_shadow.py": [
            {"exit": 0, "stdout": "ok"} for _ in range(decided_sessions)],
        "run_ai_group_books.py": [
            {"exit": 0, "stdout": '{"groups": ["group_b_ai_fixed", '
                                  '"group_c_ai_adaptive"]}'}
            for _ in range(2 * decided_sessions)],
        "run_daily_business_report.py": [
            {"exit": 0, "stdout": '{"status": "OK"}'}],
        "generate.py": [{"exit": 0, "stdout": "ok"}],
    }


def run_sandboxed(tmp_path: Path, shim: ShimPython, secrets: Path,
                  args: list[str], now: str = "2026-12-05T04:30:00Z"):
    repo = build_fixture_repo(tmp_path)
    roots = {"data": tmp_path / "data", "state": tmp_path / "state",
             "runs": tmp_path / "runs"}
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    base_dir = roots["data"] / "merged" / "fixture_base"
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / "collection_manifest.json").write_text(json.dumps({
        "schema": "collection_manifest_v1",
        "window": {"start": "2020-07-27", "end": "2026-12-02"}}),
        encoding="utf-8")
    all_args = ["-RepoRoot", str(repo),
                "-DataRoot", str(roots["data"]),
                "-StateDir", str(roots["state"] / "daily_r4"),
                "-StateRoot", str(roots["state"]),
                "-OutRoot", str(roots["runs"] / "production"),
                "-SecretsDir", str(secrets),
                "-LlmStateDir", str(roots["state"] / "llm"),
                "-Python", shim.exe,
                "-NowUtc", now,
                *args]
    return run_wrapper(repo, all_args, sandbox=tmp_path, shim=shim)


def calls(shim: ShimPython, name: str) -> list[dict]:
    return [c for c in shim.invocations() if c["script"] == name]
