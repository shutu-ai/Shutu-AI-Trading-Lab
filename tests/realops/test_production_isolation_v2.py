"""Readiness-gate §7 interlock hardening (2026-12-05, Task 8).

The 2026-12-04 cleanup incident showed the writer-side interlock must
never pass through on a technicality:

- a write-path RESOLUTION failure must fail CLOSED (v1 returned
  silently on OSError — fail-open);
- ANY resolved target under the production ROOT refuses (not just the
  exact default path — v1 could be bypassed with
  ``C:\\shutu\\state\\learning\\variant.json``);
- a child PROCESS (which inherits the pytest env marker) is refused
  too — proven with a real subprocess, writing nothing;
- tmp targets stay legal; outside pytest the interlock stays a no-op
  (the real nightly entry);
- tests are PROHIBITED while a nightly run looks active
  (``production_run_active`` helper over fresh mtimes; the conftest
  session fixture exits the session when it fires).

Zero writes outside tmp_path — the subprocess child only CALLS the
interlock (no write in either outcome).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.strategy_learning.daily_degradation import (  # noqa: E402
    DegradationStateError,
    DEFAULT_STATE_PATH as DEGRADATION_PRODUCTION_PATH,
)


class TestInterlockV2Hardening:

    def test_resolution_failure_fails_closed(self, monkeypatch):
        from trading_lab.strategy_learning import runtime_isolation as ri

        def _boom(strict=False):
            raise OSError("resolution failed (simulated)")

        monkeypatch.setattr(ri.Path, "resolve", _boom)
        with pytest.raises(DegradationStateError,
                           match="PRODUCTION_PATH_RESOLUTION_FAILED"):
            ri.refuse_production_write_under_pytest(
                Path("anywhere/x.json"),
                default_path=DEGRADATION_PRODUCTION_PATH,
                error=DegradationStateError, label="daily-degradation ledger")

    @pytest.mark.skipif(sys.platform != "win32",
                        reason=r"C:\shutu path grammar is Windows; on "
                               "POSIX the whole string is one filename")
    def test_non_default_path_under_production_root_refuses(self):
        from trading_lab.strategy_learning import runtime_isolation as ri

        variant = DEGRADATION_PRODUCTION_PATH.parent / "variant.json"
        with pytest.raises(DegradationStateError,
                           match="PRODUCTION_PATH_UNDER_PYTEST"):
            ri.refuse_production_write_under_pytest(
                variant, default_path=DEGRADATION_PRODUCTION_PATH,
                error=DegradationStateError, label="daily-degradation ledger")

    @pytest.mark.skipif(sys.platform != "win32",
                        reason=r"targets the production ledger default "
                               "(C:\\shutu) — absent on non-Windows")
    def test_subprocess_writer_interlock_refuses(self):
        """The 2026-12-04 incident ran through a SUBPROCESS whose env
        lacked the pytest marker (built at import time). The interlock
        must refuse in a real child process: the child only CALLS the
        interlock — if it passes silently the child exits 0 and this
        test fails loudly without any production side effect."""
        child_code = (
            "import sys\n"
            f"sys.path.insert(0, r'{REPO_ROOT / 'src'}')\n"
            "from trading_lab.strategy_learning.runtime_isolation import (\n"
            "    refuse_production_write_under_pytest)\n"
            "from trading_lab.strategy_learning.daily_degradation import (\n"
            "    DegradationStateError, DEFAULT_STATE_PATH)\n"
            "try:\n"
            "    refuse_production_write_under_pytest(\n"
            "        DEFAULT_STATE_PATH.parent / 'variant.json',\n"
            "        default_path=DEFAULT_STATE_PATH,\n"
            "        error=DegradationStateError,\n"
            "        label='daily-degradation ledger')\n"
            "except DegradationStateError as exc:\n"
            "    print(exc)\n"
            "    sys.exit(7)\n"
            "print('INTERLOCK_PASSED_SILENTLY')\n"
            "sys.exit(0)\n"
        )
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        assert "PYTEST_CURRENT_TEST" in env
        proc = subprocess.run([sys.executable, "-c", child_code],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              env=env, timeout=120)
        assert proc.returncode == 7, \
            f"child was NOT refused: rc={proc.returncode} {proc.stdout}"
        assert "PRODUCTION_PATH_UNDER_PYTEST" in proc.stdout

    def test_tmp_targets_stay_allowed(self, tmp_path):
        from trading_lab.strategy_learning import runtime_isolation as ri

        ri.refuse_production_write_under_pytest(
            tmp_path / "degradation_daily.json",
            default_path=DEGRADATION_PRODUCTION_PATH,
            error=DegradationStateError, label="daily-degradation ledger")

    def test_outside_pytest_is_noop(self, monkeypatch):
        from trading_lab.strategy_learning import runtime_isolation as ri

        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        ri.refuse_production_write_under_pytest(
            DEGRADATION_PRODUCTION_PATH,
            default_path=DEGRADATION_PRODUCTION_PATH,
            error=DegradationStateError, label="daily-degradation ledger")


class TestProductionRunActiveGuard:

    def _fresh(self, path: Path, age_seconds: int) -> None:
        os.utime(path, (time.time() - age_seconds,) * 2)

    def test_fresh_production_run_output_is_active(self, tmp_path):
        from helpers_production_guard import production_run_active
        run_dir = tmp_path / "runs" / "production" / "daily_cycle_x"
        run_dir.mkdir(parents=True)
        (run_dir / "summary.json").write_text("{}", encoding="utf-8")
        self._fresh(run_dir / "summary.json", age_seconds=60)
        active, reason = production_run_active(tmp_path, now=time.time())
        assert active and "daily_cycle_x" in reason

    def test_hour_old_activity_is_not_active(self, tmp_path):
        from helpers_production_guard import production_run_active
        run_dir = tmp_path / "runs" / "production" / "daily_cycle_old"
        run_dir.mkdir(parents=True)
        f = run_dir / "summary.json"
        f.write_text("{}", encoding="utf-8")
        self._fresh(f, age_seconds=3600)
        active, _ = production_run_active(tmp_path, now=time.time())
        assert not active

    def test_fresh_daily_state_is_active(self, tmp_path):
        from helpers_production_guard import production_run_active
        state = tmp_path / "state" / "daily_r4" / "daily_state.json"
        state.parent.mkdir(parents=True)
        state.write_text("{}", encoding="utf-8")
        self._fresh(state, age_seconds=120)
        active, reason = production_run_active(tmp_path, now=time.time())
        assert active and "daily_state" in reason

    def test_empty_tree_is_not_active(self, tmp_path):
        from helpers_production_guard import production_run_active
        active, _ = production_run_active(tmp_path, now=time.time())
        assert not active
