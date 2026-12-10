r"""run_r10_runtime launch settings — the --production mode (directive
2026-12-10 §2) and the single-instance guard's root accessor fix.

The 12-10 deployment found ``_single_instance_guard`` reading
``state_root.path`` — an attribute that never existed on either gate
(``.root`` is the field) — so the pid lock silently fell back to the
UNRESOLVED CLI argument. These tests pin:

- dev-mode defaults stay byte-identical to the pre-production CLI;
- production mode derives auth paths from the AUTHORIZED root (never
  operator-supplied), and binds the production gate — which refuses
  outright under pytest (a test never constructs production settings);
- ``--production`` together with an explicit ``--state-root`` refuses
  (``CONFLICTING_ROOT_FLAGS``) instead of silently ignoring one flag;
- the guard accessor returns the BOUND root for both gate types.
"""

from __future__ import annotations

import argparse
import functools
import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from trading_lab.data.dev_root import DevRootError, DevStateRoot
from trading_lab.data.production_root import ProductionStateRoot


@functools.lru_cache(maxsize=1)
def _cli():
    spec = importlib.util.spec_from_file_location(
        "run_r10_runtime_cli",
        REPO_ROOT / "scripts" / "run_r10_runtime.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module   # dataclasses resolve annotations
    spec.loader.exec_module(module)
    return module


def _args(**overrides) -> argparse.Namespace:
    base = {
        "state_root": None,
        "auth_dir": None,
        "stream_auth_record": None,
        "deepseek_activation": None,
        "production": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_dev_mode_defaults_unchanged() -> None:
    paths = _cli()._launch_paths(_args())
    assert paths.state_root_arg == str(REPO_ROOT / "artifacts" / "r10_state")
    assert paths.auth_dir == REPO_ROOT / "docs" / "auth" / "sources"
    assert paths.stream_auth_record is None
    assert paths.deepseek_activation == (
        REPO_ROOT / "configs" / "provider_activation_r10.yaml")
    assert paths.production is False


def test_production_mode_derives_paths_from_authorized_root() -> None:
    paths = _cli()._launch_paths(_args(production=True))
    root = Path(r"C:\shutu\state\r10")
    assert paths.state_root_arg == str(root)
    assert paths.auth_dir == root / "auth" / "sources"
    assert paths.stream_auth_record == (
        root / "auth" / "stream_auth_a_rt_batch2_record.json")
    assert paths.production is True


def test_production_with_explicit_state_root_refuses() -> None:
    with pytest.raises(DevRootError, match="CONFLICTING_ROOT_FLAGS"):
        _cli().resolve_launch_settings(
            _args(production=True,
                  state_root=str(REPO_ROOT / "somewhere" / "else")))


def test_production_bind_refuses_under_pytest() -> None:
    with pytest.raises(DevRootError, match="PRODUCTION_BIND_UNDER_PYTEST"):
        _cli().resolve_launch_settings(_args(production=True))


def test_guard_accessor_uses_the_bound_root(tmp_path: Path) -> None:
    dev = DevStateRoot._bind_isolation_fixture(
        tmp_path / "dev", dev_tree=tmp_path)
    prod = ProductionStateRoot._bind_for_tests(tmp_path / "prod")
    assert _cli()._guard_root(dev, Path("fallback")) == (tmp_path / "dev")
    assert _cli()._guard_root(prod, Path("fallback")) == (tmp_path / "prod")
    assert _cli()._guard_root("not-a-gate", Path("fallback")) == Path(
        "fallback")


def test_argparser_production_defaults_do_not_trigger_conflict() -> None:
    """THROUGH THE REAL argparse: `--production` alone must NOT hit
    CONFLICTING_ROOT_FLAGS. The 12-10 live probe caught exactly that —
    an argparse DEFAULT --state-root is not an operator-supplied one,
    so the conflict check must see None unless the operator passed the
    flag. (Hand-built Namespaces in the tests above bypass parser
    defaults; this one does not.)"""
    parser = _cli().build_parser()
    args = parser.parse_args(["--production"])
    # under pytest the BIND itself refuses (Task 1's guard) — reaching
    # THAT refusal (not CONFLICTING_ROOT_FLAGS) proves the conflict
    # check passed for an unparsed-default --state-root
    with pytest.raises(DevRootError,
                       match="PRODUCTION_BIND_UNDER_PYTEST") as no_root:
        _cli().resolve_launch_settings(args)
    assert "CONFLICTING_ROOT_FLAGS" not in str(no_root.value)
    with pytest.raises(DevRootError, match="CONFLICTING_ROOT_FLAGS"):
        _cli().resolve_launch_settings(
            parser.parse_args(["--production", "--state-root", "C:/x"]))
    args_dev = parser.parse_args([])
    paths = _cli()._launch_paths(args_dev)
    assert paths.state_root_arg == str(
        REPO_ROOT / "artifacts" / "r10_state")   # dev default unchanged
    assert paths.production is False


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q"]))
