"""Reproduce the runtime's exact BEA/BLS wiring + first fetch in a
SANDBOX state root (D1 discipline — never the live root). One-shot
diagnostic for the 2026-12-09 batch; prints refusal reasons verbatim."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import os

print("BEA_API_KEY present in this shell:",
      bool(os.environ.get("BEA_API_KEY")))

from apps.info_gateway.real_http import HttpGate  # noqa: E402
from apps.info_gateway.source_executor import build_executors  # noqa: E402
from trading_lab.data.dev_root import DevStateRoot  # noqa: E402

from scripts.run_r10_runtime import _load_source_authorizations  # noqa: E402

auths = _load_source_authorizations(
    REPO_ROOT / "artifacts" / "r10_state" / "auth" / "sources")
print("auth sources loaded:", sorted(auths))

tmp = Path(tempfile.mkdtemp())
dev_tree = tmp / "devtree"
(dev_tree / "artifacts").mkdir(parents=True)
(dev_tree / "pyproject.toml").write_text("", encoding="utf-8")
sandbox = DevStateRoot._bind_isolation_fixture(dev_tree=dev_tree)

gate = HttpGate({a.interface_host: (a.interface_path_prefix,)
                 for a in auths.values()})
execs = build_executors(sandbox, authorizations=auths)

try:
    from apps.info_gateway.bls_fetcher import make_bls_fetcher
    make_bls_fetcher(gate, authorization=auths["bls_bd"],
                     series_ids=("CUUR0000SA0",))
    print("bls wire construction: OK")
except Exception as exc:
    print("bls wire REFUSED:", type(exc).__name__, str(exc)[:200])

try:
    from apps.info_gateway.bls_fetcher import make_bls_fetcher
    execs["bls_bd"]._fetch = make_bls_fetcher(
        gate, authorization=auths["bls_bd"],
        series_ids=("CUUR0000SA0", "CES0000000001", "LNS14000000",
                    "CES0500000003"))
    out = execs["bls_bd"].fetch_page({})
    print("bls fetch_page: OK, docs:", len(out.events))
except Exception as exc:
    print("bls fetch REFUSED:", type(exc).__name__, str(exc)[:240])

try:
    from apps.info_gateway.bea_fetcher import make_bea_composite_fetcher
    make_bea_composite_fetcher(gate, authorization=auths["bea_api"])
    print("bea wire construction: OK")
except Exception as exc:
    print("bea wire REFUSED:", type(exc).__name__, str(exc)[:200])

try:
    from apps.info_gateway.bea_fetcher import make_bea_composite_fetcher
    execs["bea_api"]._fetch = make_bea_composite_fetcher(
        gate, authorization=auths["bea_api"])
    out = execs["bea_api"].fetch_page({})
    print("bea fetch_page: OK, docs:",
          [(getattr(d, "series_label", "?"), len(d.get("rows", [])))
           for d in out.events])
except Exception as exc:
    print("bea fetch REFUSED:", type(exc).__name__, str(exc)[:240])
