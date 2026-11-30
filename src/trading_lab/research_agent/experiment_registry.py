"""R7 C线 Phase 1 — 实验登记簿（append-only JSONL + 哈希链）.

设计权威：``docs/plans/R7_research_agent_design.md`` §3 S4。

登记簿记录自主研究闭环的每一次验证结论（假设ID、因子、判定、证据
路径）。规则：

- **append-only**：API 只有 ``append`` 与 ``read_all``——不存在任何
  update/delete/覆盖方法。失败（FAIL/INCONCLUSIVE）与成功一样是
  一等公民记录，API 层不可能删除或改写它们。
- **verify-before-append / verify-before-read**：写入与读取都先全链
  验证（行格式、verdict 三值、seq 连续、prev 指针、digest 重算）。
  任何一行被篡改/删除，整个登记簿以 ``RegistryIntegrityError`` 拒绝
  服务——实验永远不在未验证历史上继续（对齐
  ``trading_lab.validation.ledger`` 的纪律）。
- **哈希链**：每行携带 ``seq``（1..n 连续）、``ts_utc``、
  ``prev_digest``（前一行摘要；首行 ``GENESIS``）、``digest``（对
  内容字段 + 链字段的 canonical digest）。链字段由登记簿分配，调用
  方不得伪造。
- **诚实能力边界**（照搬 ledger.py 的披露口径，不伪称防篡改）：
  哈希链只检测"保留头尾"的中间删除/篡改。整文件替换与尾部截断在
  链内不可检测——需要把头尾摘要 + 条目数作为外部 anchor 存放在登记
  簿之外（Phase 2 项，见设计文档 §5）。
- **判定三值强制**：verdict ∈ {PASS, FAIL, INCONCLUSIVE}；绕过 API
  直写文件的非法 verdict 在读取时被拒。
- 零分母实验如实登记 INCONCLUSIVE——登记簿永远不收 100% 这类数字。

同一 hypothesis_id 可以出现多行（新证据下的复检是新实验）；去重不是
登记簿的职责，判定合并是 S5 进化环（Phase 2）的职责。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from pathlib import Path
from typing import Any, Mapping

from trading_lab.security.canonical import canonical_digest

__all__ = [
    "GENESIS",
    "VERDICTS",
    "ExperimentRecord",
    "ExperimentRegistry",
    "RegistryIntegrityError",
]

GENESIS = "GENESIS"
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")

_CONTENT_FIELDS = ("hypothesis_id", "factor_name", "verdict",
                   "evidence_path", "note")
_CHAIN_FIELDS = ("seq", "ts_utc", "prev_digest", "digest")
_ALL_FIELDS = _CONTENT_FIELDS + _CHAIN_FIELDS


class RegistryIntegrityError(RuntimeError):
    """The registry file failed chain verification — refused entirely."""


@dataclasses.dataclass(frozen=True)
class ExperimentRecord:
    """One archived experiment verdict. Immutable by construction."""

    hypothesis_id: str
    factor_name: str
    verdict: str                 # exactly one of VERDICTS
    evidence_path: str
    note: str = ""
    # registry-assigned chain fields (callers must leave them None)
    seq: int | None = None
    ts_utc: str | None = None
    prev_digest: str | None = None
    digest: str | None = None


def _entry_digest(seq: int, ts_utc: str, prev_digest: str,
                  content: Mapping[str, Any]) -> str:
    payload = {
        "hypothesis_id": content["hypothesis_id"],
        "factor_name": content["factor_name"],
        "verdict": content["verdict"],
        "evidence_path": content["evidence_path"],
        "note": content["note"],
        "seq": seq,
        "ts_utc": ts_utc,
        "prev_digest": prev_digest,
    }
    return canonical_digest(payload)


class ExperimentRegistry:
    """Append-only experiment registry over one JSONL file.

    Single-writer by convention (like the repo's ledgers); every append
    and every read verifies the full chain first.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def append(self, record: ExperimentRecord) -> ExperimentRecord:
        """Verify history, then append ONE completed record. Returns the
        completed record (with registry-assigned chain fields)."""
        for field in _CHAIN_FIELDS:
            if getattr(record, field) is not None:
                raise ValueError(
                    f"{field} is a registry-assigned chain field — "
                    "callers must not set it (append-only integrity)")
        if record.verdict not in VERDICTS:
            raise ValueError(
                f"verdict must be exactly one of {VERDICTS}, "
                f"got {record.verdict!r}")
        for field in ("hypothesis_id", "factor_name", "evidence_path"):
            value = getattr(record, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be a non-empty string")
        if not isinstance(record.note, str):
            raise ValueError("note must be a string")

        entries = self.read_all()          # verify-before-append
        seq = len(entries) + 1
        prev = entries[-1].digest if entries else GENESIS
        ts = dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="microseconds")
        digest = _entry_digest(
            seq, ts, prev,
            {f: getattr(record, f) for f in _CONTENT_FIELDS})
        completed = dataclasses.replace(
            record, seq=seq, ts_utc=ts, prev_digest=prev, digest=digest)
        line = json.dumps(
            {f: getattr(completed, f) for f in _ALL_FIELDS},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
        return completed

    def read_all(self) -> list[ExperimentRecord]:
        """All records, in archival order — after full-chain verification.
        A missing file is an empty registry; a tampered one is an error."""
        return self._parse_verified()

    def _parse_verified(self) -> list[ExperimentRecord]:
        if not self._path.exists():
            return []
        text = self._path.read_text(encoding="utf-8")
        raw_lines = [line for line in text.splitlines() if line.strip()]
        out: list[ExperimentRecord] = []
        prev = GENESIS
        for i, raw in enumerate(raw_lines, start=1):
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RegistryIntegrityError(
                    f"line {i}: malformed JSON ({exc})") from exc
            if not isinstance(row, dict) or set(row) != set(_ALL_FIELDS):
                raise RegistryIntegrityError(
                    f"line {i}: record fields do not match the schema "
                    f"{list(_ALL_FIELDS)}")
            if row["verdict"] not in VERDICTS:
                raise RegistryIntegrityError(
                    f"line {i}: verdict {row['verdict']!r} is outside "
                    f"{VERDICTS} (file written around the API?)")
            if row["seq"] != i:
                raise RegistryIntegrityError(
                    f"line {i}: seq chain broken — expected {i}, "
                    f"got {row['seq']!r} (a line was deleted or reordered)")
            if row["prev_digest"] != prev:
                raise RegistryIntegrityError(
                    f"line {i}: prev pointer broken — chain diverges "
                    f"(expected {prev!r}, got {row['prev_digest']!r})")
            recomputed = _entry_digest(row["seq"], row["ts_utc"],
                                       row["prev_digest"], row)
            if recomputed != row["digest"]:
                raise RegistryIntegrityError(
                    f"line {i}: digest mismatch — content was edited "
                    "after archival")
            prev = row["digest"]
            out.append(ExperimentRecord(**row))
        return out
