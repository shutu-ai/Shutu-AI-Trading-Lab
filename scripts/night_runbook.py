"""Night runbook (background): wait for the production lock to go stale in
the night window, run the local full regression, auto-merge the authorized
PR on green (standing authorization, directive 2026-12-16), then watch
main CI. The re-freeze deploy itself stays with the interactive session
(Running-task discipline) — this script stops after main CI and writes a
report. Fail-closed: any regression failure or CI failure = NO merge,
report only.

Corrected 2026-12-24: the 2026-12-18 predecessor (``night_runbook_tmp.py``,
untracked session residue) compared CI conclusions against the literal
``"SUCCESS"``. ``gh run list`` returns lowercase ``success``, so a green
main-CI run was mis-flagged ``DEPLOY_BLOCKED`` and the authorized re-freeze
was skipped for four days (evidence:
``artifacts/evidence/ops/2026-12-18_night_runbook_false_block/``). Both
verdict gates now go through :func:`ci_success` (case-insensitive,
fail-closed on missing conclusions). The procedural body runs only under
``__main__`` so the module stays importable (and testable).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK = Path(r"C:\shutu\runs\production\active_run.lock")
PY = REPO / ".venv" / "Scripts" / "python.exe"
LOG = REPO / "night_runbook_report.json"


def ci_success(value: object) -> bool:
    """Case-insensitive CI-verdict gate; missing/pending is never green."""
    return str(value).upper() == "SUCCESS"


def log(report: dict, step: str, **kw) -> None:
    entry = {"ts": datetime.utcnow().isoformat() + "Z", "step": step, **kw}
    report["steps"].append(entry)
    LOG.write_text(json.dumps(report, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    print(entry, flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=REPO, **kw)


def lock_age_s(report: dict) -> float | None:
    try:
        hb = json.loads(LOCK.read_text(encoding="utf-8"))["heartbeat_utc"]
        hb = hb.replace("Z", "+00:00")
        dt = datetime.fromisoformat(hb)
        return (datetime.now(timezone.utc) - dt).total_seconds()
    except Exception as exc:
        log(report, "lock_read_error", error=str(exc))
        return None


def night_window(now: datetime) -> bool:
    return now.hour >= 23 or now.hour < 6


def main() -> None:
    report: dict = {"steps": []}

    # 1. wait for stale lock inside the night window (deadline 06:15 tomorrow)
    deadline = datetime.now() + timedelta(hours=17)
    while True:
        now = datetime.now()
        age = lock_age_s(report)
        if now > deadline:
            log(report, "window_missed",
                detail="deadline passed without a stale lock")
            sys.exit(2)
        if night_window(now) and age is not None and age > 1800:
            log(report, "lock_stale_proceed", age_s=round(age))
            break
        time.sleep(600)

    # 2. local full regression (declared gate, directive 12-16 final ruling)
    proc = run([str(PY), "-m", "pytest", "-q", "--tb=short"])
    log(report, "pytest", exit=proc.returncode,
        tail=proc.stdout[-800:] if proc.stdout else proc.stderr[-800:])
    run(["git", "restore", "."])   # M2 evidence logs rewritten by the suite
    st = run(["git", "status", "--porcelain"])
    log(report, "worktree_restored", dirty=st.stdout.strip() != "")
    if proc.returncode != 0:
        log(report, "ABORT_NO_MERGE", reason="regression failed")
        sys.exit(1)

    # 3. re-verify head CI, then auto-merge (standing authorization)
    chk = run(["gh", "pr", "view", "41", "--json",
               "state,statusCheckRollup,mergeable"])
    pr = json.loads(chk.stdout or "{}")
    conclusions = [c.get("conclusion")
                   for c in pr.get("statusCheckRollup", [])]
    log(report, "pr_state", state=pr.get("state"),
        mergeable=pr.get("mergeable"), conclusions=conclusions)
    if pr.get("state") != "OPEN" or \
            not conclusions or any(not ci_success(c) for c in conclusions):
        log(report, "ABORT_NO_MERGE", reason="pr state or CI not green")
        sys.exit(1)
    mg = run(["gh", "pr", "merge", "41", "--merge"])
    log(report, "merge", exit=mg.returncode,
        out=(mg.stdout + mg.stderr)[-400:])
    if mg.returncode != 0:
        log(report, "ABORT", reason="merge failed")
        sys.exit(1)

    # 4. watch main CI for the merge commit
    run(["git", "fetch", "origin", "main"])
    main_sha = run(["git", "rev-parse", "origin/main"]).stdout.strip()
    log(report, "main_head", sha=main_sha)
    final = None
    for _ in range(60):   # up to ~60 min
        time.sleep(60)
        runs = run(["gh", "run", "list", "--branch", "main", "--limit", "3",
                    "--json", "headSha,status,conclusion,databaseId"])
        try:
            entries = [r for r in json.loads(runs.stdout or "[]")
                       if r.get("headSha", "").startswith(main_sha[:7])]
        except Exception:
            entries = []
        if entries:
            final = entries[0]
            if final.get("status") == "COMPLETED":
                break
    log(report, "main_ci", run=final)
    if not final or not ci_success(final.get("conclusion")):
        log(report, "DEPLOY_BLOCKED", reason="main CI not green")
        sys.exit(1)

    log(report, "READY_FOR_DEPLOY", main_sha=main_sha,
        note="re-freeze + task args + VerifyOnly handled by the interactive "
             "session (Running-task discipline)")


if __name__ == "__main__":
    main()
