"""Night-runbook CI-verdict gate (2026-12-18 false DEPLOY_BLOCKED fix):

``gh pr view --json statusCheckRollup`` returns check conclusions
UPPERCASE (``SUCCESS``) while ``gh run list --json conclusion``
returns workflow conclusions lowercase (``success``). The 12-18 night
runbook compared both sites against the literal ``"SUCCESS"``; the
main-CI site therefore mis-flagged a green run as DEPLOY_BLOCKED and
the authorized re-freeze was skipped. The gate helper must be
case-insensitive and must treat a missing/pending conclusion as
not-green (fail-closed, same semantics as before).
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from night_runbook import ci_success  # noqa: E402


def test_lowercase_workflow_conclusion_is_success() -> None:
    # exact shape returned by `gh run list --json conclusion` (the 12-18 bug)
    assert ci_success("success") is True


def test_uppercase_rollup_conclusion_is_success() -> None:
    # exact shape returned by `gh pr view --json statusCheckRollup`
    assert ci_success("SUCCESS") is True


def test_mixed_case_conclusion_is_success() -> None:
    assert ci_success("Success") is True


def test_failure_conclusions_are_not_success() -> None:
    assert ci_success("failure") is False
    assert ci_success("FAILURE") is False
    assert ci_success("timed_out") is False


def test_missing_conclusion_is_not_success() -> None:
    # fail-closed: a pending/absent conclusion never reads as green
    assert ci_success(None) is False
    assert ci_success("") is False
