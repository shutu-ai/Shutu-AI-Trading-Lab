"""Offline harness for the REAL ``scripts/run_production.ps1``.

The wrapper is exercised as a subprocess under a real PowerShell (pwsh
preferred, WinPS 5.1 fallback), with EVERY writable root pointed inside
a pytest tmp sandbox. Its python stage calls are intercepted by a
RECORDING shim (``-Python`` / fixture ``.venv`` path): each invocation
is logged to ``invocations.jsonl`` and answered from a scripted config —
so the wrapper's real orchestration logic (sequencing, argument
construction, exit/status contracts, evidence writing) runs end-to-end
while every leaf is deterministic and offline. An unscripted script
exits 9 loudly — nothing passes silently.

Windows-only by nature: on hosts without PowerShell the suites using
this harness skip (ubuntu CI) or run (windows CI, where pwsh exists).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
WRAPPER = REPO_ROOT / "scripts" / "run_production.ps1"

#: child output is decoded deterministically (ANSI codepage may be GBK)
_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def _shell() -> str | None:
    for name in ("pwsh", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    return None


def available_shell() -> str | None:
    return _shell()


@dataclass
class WrapperRun:
    """One real wrapper subprocess invocation + its sandbox diff."""

    returncode: int
    output: str
    changed: list[str] = field(default_factory=list)
    evidence: dict | None = None


def build_fixture_repo(tmp_path: Path) -> Path:
    """A minimal RepoRoot for the wrapper: a real git repo (the wrapper
    records ``git rev-parse HEAD``), the calendar config path preflight
    expects, and an empty scripts dir. No python inside — python comes
    from the shim."""
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True, exist_ok=True)
    (repo / "scripts").mkdir(exist_ok=True)
    (repo / "cockpit").mkdir(exist_ok=True)
    (repo / "configs" / "current_calendar.yaml").write_text(
        "# fixture calendar (content unused by shimmed runs)\n",
        encoding="utf-8")
    (repo / "cockpit" / "generate.py").write_text(
        "# fixture cockpit entry (existence only)\n", encoding="utf-8")
    # 2026-12-12: run_production also runs cockpit/refresh.ps1 -SnapshotOnly
    # (schedule_snapshot stage, child pwsh — not shimmed). The stub accepts
    # the stage's parameters and exits 0.
    (repo / "cockpit" / "refresh.ps1").write_text(
        "param([switch]$SnapshotOnly, [switch]$NoOpen, [string]$OutDir)\n",
        encoding="utf-8")
    env = {**os.environ,
           "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
           "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid"}
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                   capture_output=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "--allow-empty",
                    "-m", "fixture-root"], check=True, capture_output=True,
                   env=env)
    return repo


def _tree(root: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for path in root.rglob("*"):
        if path.is_file():
            try:
                out[str(path.relative_to(root))] = path.stat().st_size
            except OSError:
                out[str(path.relative_to(root))] = -1
    return out


def _production_shaped(value: str) -> bool:
    v = value.lower().replace("/", "\\")
    return v == "c:\\shutu" or v.startswith("c:\\shutu\\")


#: M6 (release-freeze round): root flags whose values must never point
#: at the official operations tree from a test.
_ROOT_FLAGS = ("-RepoRoot", "-DataRoot", "-StateDir", "-StateRoot",
               "-OutRoot", "-SecretsDir", "-LlmStateDir")


def run_wrapper(fixture_repo: Path, args: list[str], *, sandbox: Path,
                shim: "ShimPython | None" = None,
                allow_production_shaped: bool = False,
                wrapper: Path | None = None) -> WrapperRun:
    """Invoke the canonical wrapper with ``args`` under a real shell,
    then diff the sandbox. ``shim`` (when given) gets ``SHUTU_SHIM_DIR``
    exported so its dispatcher can find config/log. Refuses to run on a
    host without PowerShell (callers pytest.skip on
    ``available_shell()``). M6: production-shaped root args refuse
    before spawning — ``allow_production_shaped=True`` exists ONLY for
    the refusal proofs that must reach the wrapper's own guard."""
    if not allow_production_shaped:
        offenders = [
            f"{flag} {args[args.index(flag) + 1]}"
            for flag in _ROOT_FLAGS
            if flag in args
            and _production_shaped(args[args.index(flag) + 1])]
        assert not offenders, (
            "harness guard (M6): production-shaped roots must never reach "
            f"the wrapper from a test: {offenders} — point every root at "
            "tmp_path (allow_production_shaped=True is reserved for the "
            "M6 refusal proofs)")
    shell = _shell()
    assert shell is not None, "harness requires pwsh/powershell"
    env = dict(_ENV)
    # the pytest marker is set per-test (after this module was imported),
    # so the imported _ENV snapshot never carries it — propagate the LIVE
    # value so the wrapper's M6 test-context guard can see it
    if "PYTEST_CURRENT_TEST" in os.environ:
        env["PYTEST_CURRENT_TEST"] = os.environ["PYTEST_CURRENT_TEST"]
    if shim is not None:
        env["SHUTU_SHIM_DIR"] = str(shim.dir)
    before = _tree(sandbox)
    proc = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
         "Bypass", "-File", str(wrapper or WRAPPER), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=600)
    after = _tree(sandbox)
    changed = sorted({k for k in set(before) | set(after)
                      if before.get(k) != after.get(k)})
    evidence = None
    # args carry -OutRoot <dir>; the compat evidence copy lands at
    # <dir>/acceptance_evidence.json
    if "-OutRoot" in args:
        out_root = Path(args[args.index("-OutRoot") + 1])
        ev_file = out_root / "acceptance_evidence.json"
        if ev_file.is_file():
            try:
                evidence = json.loads(ev_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                evidence = None
    return WrapperRun(proc.returncode,
                      proc.stdout + proc.stderr, changed, evidence)


class ShimPython:
    """The recording python shim the wrapper reaches via ``-Python``.

    ``python.cmd`` forwards every invocation to ``dispatcher.py`` which:
    (1) appends ``{"script", "argv", "seq"}`` to ``invocations.jsonl``;
    (2) answers from ``shim_config.json``'s per-script queue —
        ``{"responses": {"<script.py>": [{"stdout": str, "exit": int}, ...]}}``;
    (3) exits 9 loudly when the script (or its queue position) is
        unscripted — never a silent pass-through.
    """

    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path / "shim"
        self.dir.mkdir(parents=True)
        self.config_path = self.dir / "shim_config.json"
        self.log_path = self.dir / "invocations.jsonl"
        self.config_path.write_text(json.dumps({"responses": {}}),
                                    encoding="utf-8")
        (self.dir / "dispatcher.py").write_text(_DISPATCHER, encoding="utf-8")
        real_python = sys.executable.replace("\\", "\\\\")
        (self.dir / "python.cmd").write_text(
            '@echo off\r\n'
            f'"{sys.executable}" "{self.dir / "dispatcher.py"}" %*\r\n',
            encoding="utf-8")
        self.exe = str(self.dir / "python.cmd")
        del real_python

    def configure(self, responses: dict[str, list[dict]]) -> None:
        """Queue scripted answers: script basename -> list of
        ``{"stdout": ..., "exit": ...}`` consumed in call order."""
        self.config_path.write_text(
            json.dumps({"responses": responses}), encoding="utf-8")

    def invocations(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        return [json.loads(line) for line in
                self.log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()]


_DISPATCHER = '''"""Recording python shim dispatcher (stdlib only, fail loud)."""
import json, os, sys

def main() -> int:
    shim_dir = os.environ["SHUTU_SHIM_DIR"]
    script = sys.argv[1] if len(sys.argv) > 1 else ""
    name = os.path.basename(script)
    argv = sys.argv[2:]
    seq = 0
    log = os.path.join(shim_dir, "invocations.jsonl")
    if os.path.isfile(log):
        with open(log, "r", encoding="utf-8") as fh:
            seq = sum(1 for line in fh if line.strip())
    # env NAMES visible to the stage (authorization facts for tests;
    # secret VALUES never travel through this log)
    env_note = {"CURRENT_DATA_AUTHORIZED":
                os.environ.get("CURRENT_DATA_AUTHORIZED")}
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"script": name, "argv": argv, "seq": seq,
                             "env": env_note}) + "\\n")
    cfg_path = os.path.join(shim_dir, "shim_config.json")
    with open(cfg_path, "r", encoding="utf-8") as fh:
        responses = json.load(fh).get("responses", {})
    queue = responses.get(name)
    if not queue:
        sys.stderr.write("SHIM: unscripted script %r (exit 9)\\n" % name)
        return 9
    entry = queue.pop(0)
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"responses": responses}, fh)
    for key, value in (entry.get("env") or {}).items():
        os.environ[key] = value
    write = entry.get("write")
    if write:
        # write the artifact the wrapper reads back, next to the
        # directory named after the given argv flag (e.g. --output-dir)
        flag = write["argv_flag"]
        target_dir = argv[argv.index(flag) + 1]
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, write["filename"])
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(write.get("text") if "text" in write
                     else json.dumps(write.get("content"), sort_keys=True))
    out = entry.get("stdout", "")
    if out:
        sys.stdout.write(out)
    err = entry.get("stderr", "")
    if err:
        sys.stderr.write(err)
    return int(entry.get("exit", 0))

if __name__ == "__main__":
    sys.exit(main())
'''
