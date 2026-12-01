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

Phase 2 追加：``HypothesisLedger``——假设生命周期账本（S1/S4）。同一
append-only + 哈希链纪律：HYPOTHESIZED 预注册登记（commit 先于实验）→
终态 VALIDATED（HIST-EXP PASS）/ ARCHIVED（FAIL/INCONCLUSIVE + reasons
负证据）。终态落档后同 id 不可再追加（复检 = 新假设 id）。两个账本
文件配对使用：experiments.jsonl 存判定行，hypotheses.jsonl 存生命周期；
终态记录以 experiment_seq 指回判定行。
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
    "HYPOTHESIZED",
    "HYPOTHESIS_STATUSES",
    "VERDICTS",
    "VALIDATED",
    "ARCHIVED",
    "ExperimentRecord",
    "ExperimentRegistry",
    "HypothesisLedger",
    "HypothesisRecord",
    "RegistryIntegrityError",
]

GENESIS = "GENESIS"
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")

# -- 假设生命周期账本（Phase 2, S1）-----------------------------------------
# HYPOTHESIZED：预注册登记（枚举产出，commit 先于实验）
# VALIDATED   ：HIST-EXP 层 PASS（历史实验通过 ≠ 策略有效性）
# ARCHIVED    ：FAIL/INCONCLUSIVE 归档，reasons 为负证据（S4 失败归档，
#               一等公民——API 层不可删除/改写）
HYPOTHESIZED = "HYPOTHESIZED"
VALIDATED = "VALIDATED"
ARCHIVED = "ARCHIVED"
HYPOTHESIS_STATUSES = (HYPOTHESIZED, VALIDATED, ARCHIVED)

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


# ---------------------------------------------------------------------------
# 假设生命周期账本（Phase 2）— append-only 状态机 + 同款哈希链
# ---------------------------------------------------------------------------

_HYP_CONTENT_FIELDS = ("hypothesis_id", "factor_name", "symbol", "statement",
                       "status", "verdict", "reasons", "experiment_seq",
                       "evidence_path", "note")


@dataclasses.dataclass(frozen=True)
class HypothesisRecord:
    """One lifecycle entry for a preregistered hypothesis.

    append-only 状态机：一个 hypothesis_id 先有 HYPOTHESIZED 登记，之后
    至多一次终态（VALIDATED=HIST-EXP PASS / ARCHIVED=FAIL|INCONCLUSIVE
    + reasons）。历史可追加，已归档条目不可改写——复检是新 id 的新实验
    （statement/prereg 变更 → 新哈希）。"""

    hypothesis_id: str
    factor_name: str
    symbol: str
    statement: str
    status: str                  # exactly one of HYPOTHESIS_STATUSES
    verdict: str | None = None   # set iff status is terminal
    reasons: tuple[str, ...] = ()   # non-empty iff ARCHIVED
    experiment_seq: int | None = None   # 1-based row in experiments.jsonl
    evidence_path: str = ""
    note: str = ""
    # registry-assigned chain fields (callers must leave them None)
    seq: int | None = None
    ts_utc: str | None = None
    prev_digest: str | None = None
    digest: str | None = None


def _hypothesis_digest(seq: int, ts_utc: str, prev_digest: str,
                       content: Mapping[str, Any]) -> str:
    payload = {**content, "seq": seq, "ts_utc": ts_utc,
               "prev_digest": prev_digest}
    return canonical_digest(payload)


class HypothesisLedger:
    """Append-only hypothesis lifecycle ledger over one JSONL file.

    与 ``ExperimentRegistry`` 同一纪律：API 只有 ``append``/``read_all``/
    ``latest_by_id``；每次追加与读取先全链验证；链字段由账本分配；
    终态（VALIDATED/ARCHIVED）一旦落档，同 id 的任何后续条目被拒绝
    （复检 = 新假设 = 新 id）。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def append(self, record: HypothesisRecord) -> HypothesisRecord:
        """Verify history, enforce the lifecycle guards, append ONE
        record. Returns the completed record (chain fields assigned)."""
        for field in ("seq", "ts_utc", "prev_digest", "digest"):
            if getattr(record, field) is not None:
                raise ValueError(
                    f"{field} is a ledger-assigned chain field — callers "
                    "must not set it (append-only integrity)")
        self._validate_content(record)

        rows = self.read_all()         # verify-before-append
        prior = [r for r in rows if r.hypothesis_id == record.hypothesis_id]
        if record.status == HYPOTHESIZED:
            if prior:
                raise ValueError(
                    f"hypothesis {record.hypothesis_id!r} already registered "
                    f"(status {prior[-1].status}) — duplicate preregistration "
                    "refused; a re-test is a NEW hypothesis id")
        else:
            if not prior:
                raise ValueError(
                    f"hypothesis {record.hypothesis_id!r} has no "
                    "HYPOTHESIZED record — lifecycle must start with "
                    "preregistration")
            if prior[-1].status in (VALIDATED, ARCHIVED):
                raise ValueError(
                    f"hypothesis {record.hypothesis_id!r} is terminal "
                    f"({prior[-1].status}) — archived records are immutable")
            if len(prior) != 1 or prior[0].status != HYPOTHESIZED:
                raise ValueError(
                    f"hypothesis {record.hypothesis_id!r} has no single "
                    "HYPOTHESIZED record — lifecycle must start with "
                    "preregistration")

        seq = len(rows) + 1
        prev = rows[-1].digest if rows else GENESIS
        ts = dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="microseconds")
        content = {f: self._json_field(record, f) for f in _HYP_CONTENT_FIELDS}
        digest = _hypothesis_digest(seq, ts, prev, content)
        completed = dataclasses.replace(
            record, seq=seq, ts_utc=ts, prev_digest=prev, digest=digest)
        line = json.dumps(
            {**content, "seq": seq, "ts_utc": ts, "prev_digest": prev,
             "digest": digest},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
        return completed

    def read_all(self) -> list[HypothesisRecord]:
        """All records in archival order — after full-chain verification."""
        return self._parse_verified()

    def latest_by_id(self) -> dict[str, HypothesisRecord]:
        """Latest record per hypothesis_id (archival order wins)."""
        latest: dict[str, HypothesisRecord] = {}
        for row in self.read_all():
            latest[row.hypothesis_id] = row
        return latest

    # -- internals ------------------------------------------------------

    @staticmethod
    def _json_field(record: HypothesisRecord, field: str) -> Any:
        value = getattr(record, field)
        if field == "reasons":
            return list(value)
        return value

    @staticmethod
    def _validate_content(record: HypothesisRecord) -> None:
        if record.status not in HYPOTHESIS_STATUSES:
            raise ValueError(
                f"status must be exactly one of {HYPOTHESIS_STATUSES}, "
                f"got {record.status!r}")
        for field in ("hypothesis_id", "factor_name", "symbol", "statement"):
            value = getattr(record, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be a non-empty string")
        if not isinstance(record.evidence_path, str) \
                or not isinstance(record.note, str):
            raise ValueError("evidence_path/note must be strings")
        reasons = record.reasons
        if not isinstance(reasons, tuple) \
                or not all(isinstance(r, str) and r.strip() for r in reasons):
            raise ValueError("reasons must be a tuple of non-empty strings")
        seq = record.experiment_seq
        if record.status == HYPOTHESIZED:
            if record.verdict is not None or reasons \
                    or seq is not None:
                raise ValueError(
                    "a HYPOTHESIZED record carries no verdict/reasons/"
                    "experiment_seq (those belong to the terminal record)")
        else:
            if record.verdict not in VERDICTS:
                raise ValueError(
                    f"terminal status {record.status} requires verdict in "
                    f"{VERDICTS}, got {record.verdict!r}")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise ValueError(
                    "terminal record requires experiment_seq >= 1 (link to "
                    "the experiments.jsonl row)")
            if record.status == VALIDATED:
                if record.verdict != "PASS":
                    raise ValueError(
                        "VALIDATED means HIST-EXP PASS — FAIL/INCONCLUSIVE "
                        "must be ARCHIVED")
                if reasons:
                    raise ValueError(
                        "VALIDATED carries no reasons (reasons are negative "
                        "evidence)")
            else:                                   # ARCHIVED
                if record.verdict == "PASS":
                    raise ValueError(
                        "PASS must be VALIDATED — ARCHIVED is for "
                        "FAIL/INCONCLUSIVE")
                if not reasons:
                    raise ValueError(
                        "ARCHIVED requires non-empty reasons (S4: failures "
                        "are archived WITH their evidence)")

    def _parse_verified(self) -> list[HypothesisRecord]:
        if not self._path.exists():
            return []
        text = self._path.read_text(encoding="utf-8")
        raw_lines = [line for line in text.splitlines() if line.strip()]
        out: list[HypothesisRecord] = []
        prev = GENESIS
        fields = set(_HYP_CONTENT_FIELDS) | {"seq", "ts_utc", "prev_digest",
                                             "digest"}
        for i, raw in enumerate(raw_lines, start=1):
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RegistryIntegrityError(
                    f"line {i}: malformed JSON ({exc})") from exc
            if not isinstance(row, dict) or set(row) != fields:
                raise RegistryIntegrityError(
                    f"line {i}: record fields do not match the hypothesis "
                    f"schema (expected {sorted(fields)})")
            if row["status"] not in HYPOTHESIS_STATUSES:
                raise RegistryIntegrityError(
                    f"line {i}: status {row['status']!r} outside "
                    f"{HYPOTHESIS_STATUSES} (file written around the API?)")
            recomputed = _hypothesis_digest(
                row["seq"], row["ts_utc"], row["prev_digest"],
                {k: row[k] for k in _HYP_CONTENT_FIELDS})
            if recomputed != row["digest"]:
                raise RegistryIntegrityError(
                    f"line {i}: digest mismatch — content was edited "
                    "after archival")
            if row["seq"] != i:
                raise RegistryIntegrityError(
                    f"line {i}: seq chain broken — expected {i}, "
                    f"got {row['seq']!r}")
            if row["prev_digest"] != prev:
                raise RegistryIntegrityError(
                    f"line {i}: prev pointer broken — chain diverges "
                    f"(expected {prev!r}, got {row['prev_digest']!r})")
            prev = row["digest"]
            row["reasons"] = tuple(row["reasons"])
            out.append(HypothesisRecord(**row))
        return out
