"""Research evidence registration (§5: 研究证据登记).

Append-only JSONL under the DevStateRoot: every slice stage writes one
receipt binding an evidence id (``EV-`` + digest prefix), the canonical
payload digest and the kind. ``SIM_*`` kinds refuse payloads without the
``OFFLINE_SIMULATION`` marker — un-labeled simulation evidence cannot
exist. Digests are content-derived: the same payload always yields the
same id/digest, so evidence chains are verifiable after the fact.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

from trading_lab.data.dev_root import DevStateRoot
from trading_lab.intel.schema import SIMULATION_LABEL
from trading_lab.security.canonical import canonical_digest

__all__ = ["EvidenceReceipt", "register_evidence"]

_EVIDENCE_FILE = "evidence/evidence.jsonl"


@dataclass(frozen=True)
class EvidenceReceipt:
    evidence_id: str
    digest: str
    path: Path
    kind: str


def register_evidence(root: DevStateRoot, *, kind: str,
                      payload: dict, now_fn=None) -> EvidenceReceipt:
    if kind.startswith("SIM_") and payload.get("simulation") != SIMULATION_LABEL:
        raise ValueError(
            f"SIMULATION_LABEL_REQUIRED: {kind} evidence must carry "
            f"payload['simulation']={SIMULATION_LABEL!r}")
    digest = canonical_digest(payload)
    evidence_id = f"EV-{digest[:12]}"
    now = (now_fn or dt.datetime.now)().astimezone() \
        if now_fn else dt.datetime.now(dt.timezone.utc)
    record = {
        "evidence_id": evidence_id,
        "digest": digest,
        "kind": kind,
        "ts_utc": now.isoformat(),
        "payload": payload,
    }
    path = root.resolve(_EVIDENCE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
    return EvidenceReceipt(evidence_id=evidence_id, digest=digest,
                           path=path, kind=kind)
