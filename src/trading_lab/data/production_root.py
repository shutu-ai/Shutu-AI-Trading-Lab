r"""ProductionStateRoot — the R10 production runtime's dedicated write
gate (directive 2026-12-10 §2: 最小正式运行模式及专属目录授权).

The dev gate (``trading_lab.data.dev_root.DevStateRoot``) refuses every
path under the production roots and stays untouched. The production
runtime needs the OPPOSITE grant: write exactly its own state root
(``C:\shutu\state\r10``) and nothing else. This module is that grant —
a minimal production authorization, NOT an opening of the isolation
gate:

- the authorized root is a FIXED literal compiled into this module —
  environment variables, config files and operator arguments can never
  point it anywhere else (``PRODUCTION_ROOT_NOT_AUTHORIZED``);
- ``bind()`` refuses entirely under pytest (``PRODUCTION_BIND_UNDER_
  PYTEST``) — a test never holds a production-rooted gate; the
  writer-level interlock (``refuse_production_write_under_pytest``)
  remains the sink-level backstop;
- a redirected root (junction/symlink) refuses (``ROOT_IS_REDIRECTED``);
- every ``resolve()`` is containment-checked on the FULLY RESOLVED path
  (``OUTSIDE_AUTHORIZED_ROOT``) — traversal escapes and mid-path
  redirection cannot leave the authorized tree;
- resolution failures refuse (fail-closed, same discipline as the dev
  gate — technicalities never open this one either).

``R10_PRODUCTION_WRITES`` and ``SHARED_LEDGER_FILES`` are the module's
public constants: the complete set of paths the live production runtime
legitimately writes (its state/evidence roots plus the ONE shared
DeepSeek budget ledger files). The pytest production guard
(``tests/helpers_production_guard.py``) keys its snapshot exclusion on
exactly these constants — a pinning test fails the suite if the two
lists ever drift.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from trading_lab.data.dev_root import (
    DevRootError,
    _is_reparse_point,
    _resolve_fail_closed,
    _under,
)
from trading_lab.strategy_learning.runtime_isolation import (
    PRODUCTION_STATE_ROOTS,
)

__all__ = [
    "DevRootError",
    "ProductionStateRoot",
    "R10_PRODUCTION_STATE_ROOT",
    "R10_PRODUCTION_EVIDENCE_ROOT",
    "R10_PRODUCTION_WRITES",
    "SHARED_LEDGER_FILES",
]

#: the ONLY state root the R10 production runtime may write (directive
#: §2 专属目录授权; scheduling package §2 写入范围)
R10_PRODUCTION_STATE_ROOT = Path(r"C:\shutu\state\r10")

#: per-firing evidence lands OUTSIDE the frozen tree, here
#: (scheduling package §2; the PS wrapper writes this one, not python)
R10_PRODUCTION_EVIDENCE_ROOT = Path(r"C:\shutu\runs\r10")

#: everything the live production runtime legitimately writes: its
#: state/evidence roots. Subtree-level — the pytest guard excludes
#: these WHOLE subtrees from its before/after diff.
R10_PRODUCTION_WRITES = (R10_PRODUCTION_STATE_ROOT,
                         R10_PRODUCTION_EVIDENCE_ROOT)

#: the ONE shared DeepSeek budget ledger (directive §4 — R5/R6/R7/R10
#: book into the same files). The live runtime appends here outside
#: nightly windows; the pytest guard excludes exactly these FILES
#: (file-level, narrower than a subtree) from its diff.
SHARED_LEDGER_FILES = (
    Path(r"C:\shutu\state\llm\budget.sqlite3"),
    Path(r"C:\shutu\state\llm\llm_calls.jsonl"),
    Path(r"C:\shutu\state\llm\assessment_cache.jsonl"),
)


def _norm_production_path(path: Path) -> str:
    """Platform-independent normalization for containment checks:
    lowercased, backslashes folded to forward slashes, trailing slashes
    stripped (same discipline as the pytest production guard's
    exclusion matcher)."""
    return str(path).lower().replace("\\", "/").rstrip("/")


def _refuse_known_production_roots(candidate: Path) -> None:
    """The ONE containment every construction pathway runs: a target
    under a known production root refuses, fail-closed (final review
    #3 — the session guard is blind to the authorized subtree BY
    DESIGN, so a production-rooted gate instance inside a test would
    have no refusing layer left: not bind, not a sink, not the guard)."""
    try:
        resolved = Path(candidate).resolve()
    except OSError as exc:
        raise DevRootError(
            f"RESOLUTION_FAILED: refusing to evaluate the candidate "
            f"{candidate} — containment is never skipped ({exc})") from exc
    target = _norm_production_path(resolved)
    for prod in PRODUCTION_STATE_ROOTS:
        try:
            prod_resolved = prod.resolve()
        except OSError as exc:
            raise DevRootError(
                f"PRODUCTION_ROOT_RESOLUTION_FAILED: production root "
                f"{prod} could not be resolved — refusing to evaluate "
                f"containment (fail-closed) ({exc})") from exc
        prod_norm = _norm_production_path(prod_resolved)
        # normalized STRING containment, never Path.relative_to: the
        # constants are WINDOWS literals, and on a POSIX host the
        # backslashes are literal filename characters that never nest
        # under Path semantics (the ubuntu CI run 48585416025 caught
        # exactly that — the refusal silently did not fire). Resolving
        # the TARGET first puts both sides in the same frame (on POSIX
        # an unresolved literal would not join cwd and could dodge the
        # comparison entirely).
        if target == prod_norm or target.startswith(prod_norm + "/"):
            raise DevRootError(
                f"PRODUCTION_ROOT_FORBIDDEN: {resolved} resolves under "
                f"production root {prod} — no test or fixture may hold "
                "a gate rooted in the production tree")


def _authorize(candidate: Path) -> Path:
    """Validate a candidate against the FIXED authorized root — the
    only pathway back to a bound instance, reachable solely through
    ``bind()`` (which pytest contexts never pass)."""
    resolved = _resolve_fail_closed(candidate, what="production state root")
    if _is_reparse_point(Path(candidate)):
        raise DevRootError(
            f"ROOT_IS_REDIRECTED: {candidate} is a symlink/junction — "
            "an R10 production state root must be a real directory")
    authorized = _resolve_fail_closed(
        R10_PRODUCTION_STATE_ROOT, what="authorized root")
    if resolved != authorized:
        raise DevRootError(
            f"PRODUCTION_ROOT_NOT_AUTHORIZED: {candidate} is not the "
            f"authorized R10 production state root "
            f"({R10_PRODUCTION_STATE_ROOT}) — the production gate "
            "grants exactly one fixed directory, never a chosen one")
    return resolved


@dataclass(frozen=True)
class ProductionStateRoot:
    """A bound production state root; all writes resolve through
    :meth:`resolve` and are containment-checked against the authorized
    tree. Duck-type compatible with ``DevStateRoot`` (``.root`` +
    ``resolve``) so the runtime takes either gate.

    Construction discipline (final review #3 + the 12-10 directive's
    no-bypass confirmation): ``__post_init__`` refuses production roots
    UNCONDITIONALLY — every ``cls(...)`` pathway, ``authorized=True``
    included, is closed. ``bind()`` is the ONLY production-rooted
    construction (it assembles the instance privately, past
    ``__init__``), so the pytest refusal and the fixed-root check cannot
    be routed around by any caller."""

    root: Path
    authorized: bool = False

    def __post_init__(self) -> None:
        _refuse_known_production_roots(self.root)

    @classmethod
    def bind(cls, root: str | Path | None = None) -> "ProductionStateRoot":
        """Official entry: pytest contexts refuse outright; otherwise the
        candidate is the FIXED authorized root (``None``) or must equal
        it exactly. The instance is assembled privately (``__new__``) —
        past ``__init__``/``__post_init__`` — so this classmethod is the
        single construction pathway to a production-rooted gate; no
        public constructor argument can reproduce it."""
        if os.environ.get("PYTEST_CURRENT_TEST"):
            raise DevRootError(
                "PRODUCTION_BIND_UNDER_PYTEST: a test context never "
                "binds the production state root — use the writer-level "
                "interlocks and sandbox roots; the production gate "
                "exists only for the real runtime process")
        candidate = R10_PRODUCTION_STATE_ROOT if root is None \
            else Path(root)
        authorized_root = _authorize(candidate)
        instance = cls.__new__(cls)
        object.__setattr__(instance, "root", authorized_root)
        object.__setattr__(instance, "authorized", True)
        return instance

    @classmethod
    def _bind_for_tests(cls, root: str | Path) -> "ProductionStateRoot":
        """ISOLATION TESTS ONLY: a containment sandbox for the resolve()
        contract. Refuses production roots like every other pathway
        (tests pass tmp dirs); not part of the public surface (enforced
        by ``__all__``)."""
        return cls(root=_resolve_fail_closed(
            Path(root), what="test state root"))

    def resolve(self, relative: str) -> Path:
        candidate = self.root / relative
        resolved = _resolve_fail_closed(candidate, what="state path")
        if not _under(resolved, self.root):
            raise DevRootError(
                f"OUTSIDE_AUTHORIZED_ROOT: {candidate} resolves outside "
                f"the authorized production state root {self.root} "
                "(traversal or redirection is refused)")
        return resolved
