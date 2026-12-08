"""P0-C: DevStateRoot — the R10 entry-level write gate.

Every R10 state write must resolve through a root that is bound INSIDE the
dev tree. Misconfiguration, ``..`` traversal and Windows junction/symlink
redirection can never land a write on a production path. The existing
sink-level pytest interlock (strategy_learning.runtime_isolation) remains
the backstop; this gate is the front door.

``bind(root=None, *, env_var=...)``: the OFFICIAL entry signature — the
dev tree is discovered from the repo and nothing else. ``_bind_isolation_fixture``
overrides discovery FOR ISOLATION TESTS ONLY (round-3 P0-4: the override
is not part of the public signature, so no entry/config/env pathway can
carry it); production containment applies to it unchanged.
"""

from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path

import pytest

from trading_lab.data.dev_root import DevRootError, DevStateRoot
from trading_lab.strategy_learning.runtime_isolation import PRODUCTION_STATE_ROOTS


def _scaffold(tmp_path: Path) -> Path:
    """A fake dev-tree root with the repo marker, so bind() containment
    checks run against an isolated tree."""
    tree = tmp_path / "devtree"
    (tree / "state").mkdir(parents=True)
    (tree / "pyproject.toml").write_text("[project]\nname='scaffold'\n", encoding="utf-8")
    return tree


class TestBind:
    def test_explicit_root_inside_dev_tree_accepted(self, tmp_path):
        tree = _scaffold(tmp_path)
        bound = DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)
        assert bound.root == (tree / "state" / "r10").resolve()

    def test_env_var_root_inside_dev_tree_accepted(self, tmp_path, monkeypatch):
        tree = _scaffold(tmp_path)
        monkeypatch.setenv("SHUTU_R10_STATE_ROOT", str(tree / "state" / "r10"))
        bound = DevStateRoot._bind_isolation_fixture(dev_tree=tree)
        assert bound.root == (tree / "state" / "r10").resolve()

    def test_explicit_production_root_refused(self, tmp_path):
        tree = _scaffold(tmp_path)
        production_sub = Path(PRODUCTION_STATE_ROOTS[0]) / "state_r10_dev"
        with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
            DevStateRoot._bind_isolation_fixture(production_sub, dev_tree=tree)

    def test_root_outside_dev_tree_refused(self, tmp_path):
        tree = _scaffold(tmp_path)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        with pytest.raises(DevRootError, match="OUTSIDE_DEV_TREE"):
            DevStateRoot._bind_isolation_fixture(outside, dev_tree=tree)

    def test_missing_env_var_and_no_explicit_uses_default_inside_tree(self, tmp_path, monkeypatch):
        tree = _scaffold(tmp_path)
        monkeypatch.delenv("SHUTU_R10_STATE_ROOT", raising=False)
        bound = DevStateRoot._bind_isolation_fixture(dev_tree=tree)
        assert bound.root == (tree / "artifacts" / "r10_state").resolve()


class TestOfficialEntryBypass:
    """Round-3 P0-4: the test-only dev-tree override cannot reach the
    gate through the official entry, config, or an environment variable."""

    def test_bind_signature_has_no_dev_tree(self):
        """The official ``bind`` cannot carry the override in code: it is
        not in the signature at all."""
        assert "dev_tree" not in inspect.signature(DevStateRoot.bind).parameters

    def test_env_var_production_root_refused_official_path(self, monkeypatch):
        """Real repo, no dev_tree: an env var pointing under a production
        root is refused (read-only validation, nothing written)."""
        monkeypatch.setenv(
            "SHUTU_R10_STATE_ROOT",
            str(Path(PRODUCTION_STATE_ROOTS[0]) / "state_r10_dev_entry"))
        with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
            DevStateRoot.bind()

    def test_fixture_constructor_still_refuses_production(self, tmp_path):
        """The override path keeps the full production containment."""
        tree = _scaffold(tmp_path)
        production_sub = Path(PRODUCTION_STATE_ROOTS[0]) / "state_r10_fixture"
        with pytest.raises(DevRootError, match="PRODUCTION_ROOT_FORBIDDEN"):
            DevStateRoot._bind_isolation_fixture(production_sub, dev_tree=tree)


class TestResolveRefusals:
    def test_valid_relative_paths_return_absolute_inside_root(self, tmp_path):
        tree = _scaffold(tmp_path)
        bound = DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)
        resolved = bound.resolve(os.path.join("events", "ev.jsonl"))
        assert resolved.is_absolute()
        assert bound.root in resolved.parents

    def test_traversal_escape_refused(self, tmp_path):
        tree = _scaffold(tmp_path)
        bound = DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)
        with pytest.raises(DevRootError, match="OUTSIDE_DEV_TREE"):
            bound.resolve(os.path.join("..", "..", "escape.jsonl"))

    def test_junction_redirection_outside_tree_refused(self, tmp_path):
        tree = _scaffold(tmp_path)
        root = tree / "state" / "r10"
        root.mkdir(parents=True)
        bound = DevStateRoot._bind_isolation_fixture(root, dev_tree=tree)
        link = root / "redirect"
        target = tmp_path / "production-like"
        target.mkdir()
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link)
        with pytest.raises(DevRootError, match="OUTSIDE_DEV_TREE"):
            bound.resolve(os.path.join("redirect", "x.jsonl"))

    def test_resolution_failure_fails_closed(self, tmp_path, monkeypatch):
        tree = _scaffold(tmp_path)
        bound = DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)

        def _boom(self, strict=False):
            raise OSError("resolve failed")

        monkeypatch.setattr(Path, "resolve", _boom)
        with pytest.raises(DevRootError, match="RESOLUTION_FAILED"):
            bound.resolve("events.jsonl")


class TestProductionRootResolution:
    def test_production_root_resolution_failure_refused(self, tmp_path, monkeypatch):
        """Round-3 P0-1: a production root that cannot be RESOLVED must
        fail the gate closed — never ``continue`` past it and write."""
        tree = _scaffold(tmp_path)

        class _Unresolvable:
            def resolve(self, strict=False):
                raise OSError("simulated production-root resolution failure")

            def __str__(self):
                return "<unresolvable-production-root>"

        monkeypatch.setattr(
            "trading_lab.data.dev_root.PRODUCTION_STATE_ROOTS",
            (_Unresolvable(),))
        with pytest.raises(DevRootError, match="PRODUCTION_ROOT_RESOLUTION_FAILED"):
            DevStateRoot._bind_isolation_fixture(tree / "state" / "r10", dev_tree=tree)
        assert not (tree / "artifacts").exists(), (
            "a refused bind must not leave any state behind")
