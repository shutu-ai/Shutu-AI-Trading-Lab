"""DevStateRoot — the R10 entry-level state-write gate (T0-R2 P0-C).

Every R10 state path is resolved through a bound root that must live
INSIDE the dev tree. The gate refuses, fail-closed:

- any resolved target under a known production root
  (``PRODUCTION_ROOT_FORBIDDEN`` — reuses the production-roots register
  from ``strategy_learning.runtime_isolation``, whose pytest interlock
  remains the sink-level backstop); a production root that cannot
  itself be resolved refuses the gate (``PRODUCTION_ROOT_RESOLUTION_FAILED``
  — containment is never skipped);
- any resolved target outside the dev tree (``OUTSIDE_DEV_TREE``) —
  which also catches ``..`` traversal escapes and Windows
  junction/symlink redirection, because containment is checked on the
  FULLY RESOLVED path;
- a root that is itself a reparse point (``ROOT_IS_REDIRECTED``);
- resolution errors (``RESOLUTION_FAILED``) and an undiscoverable repo
  root (``REPO_ROOT_NOT_FOUND``) — technicalities never open the gate.

``bind(root=None, *, env_var)``: candidate is the explicit ``root``
argument, else the ``env_var`` environment variable, else
``<dev_tree>/artifacts/r10_state``. The dev tree comes from repo
discovery ONLY — the test-only override lives on
``_bind_isolation_fixture(dev_tree=...)``, which is NOT part of the
public signature: no official entry, config or environment pathway can
carry it (round-3 P0-4), and the production-root refusal applies to the
override just the same.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from trading_lab.strategy_learning.runtime_isolation import PRODUCTION_STATE_ROOTS

__all__ = ["DevRootError", "DevStateRoot", "require_sandbox_root"]

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class DevRootError(RuntimeError):
    """A state path could not be confined to the dev tree — refuse."""


def _is_reparse_point(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if hasattr(st, "st_file_attributes"):
        return bool(st.st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
    return path.is_symlink()


def _resolve_fail_closed(path: Path, *, what: str) -> Path:
    try:
        return path.resolve()
    except Exception as exc:   # resolution must never open the gate
        raise DevRootError(
            f"RESOLUTION_FAILED: refusing to use the {what} {path}: "
            f"it could not be resolved safely ({exc})") from exc


def _under(child: Path, ancestor: Path) -> bool:
    try:
        child.relative_to(ancestor)
        return True
    except (ValueError, OSError):
        return False


def _validate(candidate: Path, *, dev_tree: Path, root: Path | None) -> Path:
    for prod in PRODUCTION_STATE_ROOTS:
        try:
            prod_resolved = prod.resolve()
        except OSError as exc:
            raise DevRootError(
                f"PRODUCTION_ROOT_RESOLUTION_FAILED: production root {prod} "
                "could not be resolved — refusing to evaluate containment "
                "(fail-closed: R10 never writes through an unverifiable "
                f"production root) ({exc})") from exc
        if _under(candidate, prod_resolved):
            raise DevRootError(
                f"PRODUCTION_ROOT_FORBIDDEN: {candidate} resolves under "
                f"production root {prod} — R10 never writes there")
    if root is not None and not _under(candidate, root):
        raise DevRootError(
            f"OUTSIDE_DEV_TREE: {candidate} resolves outside the bound "
            f"state root {root} (traversal or redirection is refused)")
    if not _under(candidate, dev_tree):
        raise DevRootError(
            f"OUTSIDE_DEV_TREE: {candidate} resolves outside the dev tree "
            f"{dev_tree}")
    return candidate


@dataclass(frozen=True)
class DevStateRoot:
    """A validated R10 state root; all writes resolve through :meth:`resolve`.

    ``isolation_fixture`` marks roots bound through the TEST-ONLY override
    (``_bind_isolation_fixture``) — the sandbox discipline D1 (2026-12-09)
    keys on: offline simulated-session walks must prove they hold a fixture
    sandbox (or another explicitly non-default root) before writing any
    session state, because the 12-08 acceptance walk wrote simulated
    coverage/checkpoint files into the real dev-tree default root exactly
    through a public default bind."""

    root: Path
    dev_tree: Path
    isolation_fixture: bool = False

    def is_default_root(self) -> bool:
        """True when this root is the dev-tree default
        (``<dev_tree>/artifacts/r10_state``) — the path the production
        runtime owns."""
        return self.root == self.dev_tree / "artifacts" / "r10_state"

    @classmethod
    def bind(cls, root: str | Path | None = None, *,
             env_var: str = "SHUTU_R10_STATE_ROOT") -> "DevStateRoot":
        """Official entry binding (round-3 P0-4): the dev tree comes from
        repo discovery ONLY. The test-only override is not part of this
        public signature, so no official entry, config or environment
        pathway can carry it."""
        return cls._bind(root, env_var=env_var, dev_tree=None)

    @classmethod
    def _bind_isolation_fixture(cls, root: str | Path | None = None, *,
                                env_var: str = "SHUTU_R10_STATE_ROOT",
                                dev_tree: str | Path) -> "DevStateRoot":
        """ISOLATION TESTS ONLY: overrides repo discovery so tests can
        scaffold a fake dev tree. Production containment applies to the
        override exactly as to a discovered tree. The resulting root is
        marked ``isolation_fixture=True`` — the D1 sandbox discipline's
        proof mark."""
        return cls._bind(root, env_var=env_var, dev_tree=dev_tree,
                         isolation_fixture=True)

    @classmethod
    def _bind(cls, root: str | Path | None = None, *,
              env_var: str = "SHUTU_R10_STATE_ROOT",
              dev_tree: str | Path | None,
              isolation_fixture: bool = False) -> "DevStateRoot":
        if dev_tree is not None:
            tree = _resolve_fail_closed(Path(dev_tree), what="dev tree")
        else:
            current = Path(__file__).resolve().parent
            marker = next(
                (c for c in (current, *current.parents)
                 if (c / "pyproject.toml").exists()), None)
            if marker is None:
                raise DevRootError(
                    "REPO_ROOT_NOT_FOUND: no pyproject.toml above this "
                    "module — refusing to guess a dev tree (R10 state is "
                    "repo-anchored, never cwd-anchored)")
            tree = marker
        if root is not None:
            candidate = Path(root)
        else:
            env = os.environ.get(env_var)
            candidate = Path(env) if env else tree / "artifacts" / "r10_state"
        resolved = _resolve_fail_closed(candidate, what="state root")
        if _is_reparse_point(Path(candidate)):
            raise DevRootError(
                f"ROOT_IS_REDIRECTED: {candidate} is a symlink/junction — "
                "an R10 state root must be a real directory inside the "
                "dev tree")
        _validate(resolved, dev_tree=tree, root=None)
        return cls(root=resolved, dev_tree=tree,
                   isolation_fixture=isolation_fixture)

    def resolve(self, relative: str) -> Path:
        candidate = self.root / relative
        resolved = _resolve_fail_closed(candidate, what="state path")
        return _validate(resolved, dev_tree=self.dev_tree, root=self.root)


def require_sandbox_root(root: Any, *, context: str) -> None:
    """D1 (2026-12-09): offline simulated-session walks (injected clocks,
    gate scenarios, dry runs) refuse the dev-tree default state root —
    that path is the production runtime's live state (heartbeat, ledgers,
    coverage, bars). A walk that holds the default root without the
    isolation fixture is refused BEFORE any write, fail-closed. Duck-typed
    on the two DevStateRoot markers so non-DevStateRoot roots (which the
    gate already refuses elsewhere) cannot bypass the check."""
    isolation = bool(getattr(root, "isolation_fixture", False))
    is_default = getattr(root, "is_default_root", None)
    if not isolation and callable(is_default) and is_default():
        raise DevRootError(
            "SANDBOX_REQUIRED: "
            f"{context} simulates sessions with injected clocks and must "
            "never write the real state root (the dev-tree default) — the "
            "2026-12-08 walk corrupted production coverage/checkpoint state "
            "exactly this way. Bind an isolation-fixture sandbox root "
            "(_bind_isolation_fixture) or an explicitly separate directory.")
