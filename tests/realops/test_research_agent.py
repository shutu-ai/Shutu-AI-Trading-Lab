"""R7 C线 Phase 1 — research_agent 最小骨架测试.

两个被测面（均预注册于 docs/plans/R7_research_agent_design.md §3）：

1. factor_library 纯函数：3 个预注册确定性因子（20d 动量、5d 均值回复
   z-score、20d 实现波动）。期望值全部为测试内独立手工推导（不是镜像
   实现公式）；同时验证纯度（不修改输入、无状态、确定性）与诚实失败
   语义（样本不足 → None，std=0 → 定义值或 None，非法输入 → ValueError）。
2. experiment_registry append-only 登记簿：只有 append/read_all 两个
   动作（不存在 update/delete/覆盖 API）；哈希链 verify-before-append
   与 verify-before-read；中间行篡改/删除/prev 指针破坏必须被
   RegistryIntegrityError 拒绝。记录本身不可变（frozen）。
"""
from __future__ import annotations

import dataclasses
import json
import math
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.research_agent.experiment_registry import (  # noqa: E402
    GENESIS,
    VERDICTS,
    ExperimentRecord,
    ExperimentRegistry,
    RegistryIntegrityError,
)
from trading_lab.research_agent.factor_library import (  # noqa: E402
    FACTOR_LIBRARY,
    compute_factor,
    list_factors,
    mean_reversion_zscore_5d,
    momentum_20d,
    realized_vol_20d,
)


# ---------------------------------------------------------------------------
# 因子纯函数 — 预注册确定性定义
# ---------------------------------------------------------------------------

class TestMomentum20d:
    def test_twenty_up_days_cumulative(self):
        """20 × +1% 的动量 = (1.01)^20 − 1（测试内用幂运算独立推导，
        与实现的逐项连乘是不同计算路径）。"""
        rets = [0.01] * 20
        expected = 1.01 ** 20 - 1.0
        assert momentum_20d(rets) == pytest.approx(expected, rel=1e-12)

    def test_only_last_twenty_returns_matter(self):
        """窗口只取最近 20 个收益：前面垫 30 个 +50% 不改变结果。"""
        padded = [0.5] * 30 + [0.01] * 20
        assert momentum_20d(padded) == pytest.approx(1.01 ** 20 - 1.0, rel=1e-12)

    def test_negative_momentum(self):
        rets = [-0.01] * 20
        assert momentum_20d(rets) == pytest.approx(0.99 ** 20 - 1.0, rel=1e-12)

    def test_insufficient_returns_none(self):
        """19 个样本不足 20d 窗口 → None（诚实缺数据，不是 0）。"""
        assert momentum_20d([0.01] * 19) is None

    def test_total_loss_in_window_is_none(self):
        """任一 r ≤ −1 使累积毛收益无意义 → None，不报荒谬值。"""
        rets = [0.01] * 19 + [-1.0]
        assert momentum_20d(rets) is None

    def test_non_finite_input_raises(self):
        with pytest.raises(ValueError, match="finite"):
            momentum_20d([0.01] * 19 + [float("nan")])
        with pytest.raises(ValueError, match="finite"):
            momentum_20d([float("inf")] + [0.01] * 19)


class TestMeanReversionZscore5d:
    def test_hand_derived_vector(self):
        """[-0.02,0,0,0,0.02]: mean=0, 样本方差(ddof=1)=0.0002,
        z = 0.02/sqrt(0.0002) = sqrt(2), 因子取负 = −sqrt(2)。"""
        rets = [-0.02, 0.0, 0.0, 0.0, 0.02]
        assert mean_reversion_zscore_5d(rets) == pytest.approx(
            -math.sqrt(2.0), abs=1e-12)

    def test_underperformance_is_positive(self):
        """最新一天跑输（−1% vs 前四天 0）→ 预期回补 → 因子为正。
        独立推导：z = −0.008/sqrt(0.00002) = −1.7888…，因子 = −z 为正。"""
        rets = [0.0, 0.0, 0.0, 0.0, -0.01]
        expected = 0.008 / math.sqrt(2e-5)          # = −z, 正值
        got = mean_reversion_zscore_5d(rets)
        assert got == pytest.approx(expected, abs=1e-12)
        assert got > 0

    def test_zero_dispersion_is_none(self):
        """std=0 的窗口 z-score 无定义 → None（不报 inf/0）。"""
        assert mean_reversion_zscore_5d([0.01] * 5) is None

    def test_insufficient_returns_none(self):
        assert mean_reversion_zscore_5d([0.01, -0.01, 0.02, 0.0]) is None


class TestRealizedVol20d:
    def test_hand_derived_vector(self):
        """19 个 0 + 中间一个 +10%：mean=0.005，样本平方和 = 0.0095，
        样本方差(ddof=1) = 0.0095/19 = 0.0005，年化 = sqrt(0.0005)×sqrt(252)。
        极值放在窗口中部——均值/方差对位置不变。"""
        rets = [0.0] * 9 + [0.10] + [0.0] * 10
        expected = math.sqrt(0.0005) * math.sqrt(252.0)
        assert realized_vol_20d(rets) == pytest.approx(expected, abs=1e-12)

    def test_constant_returns_zero_vol(self):
        """恒定收益的实现波动是定义值 0.0（区别于样本不足的 None）。"""
        assert realized_vol_20d([0.003] * 20) == 0.0

    def test_insufficient_returns_none(self):
        assert realized_vol_20d([0.01] * 19) is None

    def test_non_finite_input_raises(self):
        with pytest.raises(ValueError, match="finite"):
            realized_vol_20d([0.01] * 19 + [float("nan")])


class TestFactorPurityAndRegistry:
    def test_inputs_not_mutated(self):
        """纯函数纪律：绝不修改输入序列（不可变模式）。"""
        rets = [0.01, -0.02, 0.03, 0.0, 0.01] + [0.01] * 15
        snapshot = list(rets)
        momentum_20d(rets)
        mean_reversion_zscore_5d(rets)
        realized_vol_20d(rets)
        assert rets == snapshot

    def test_deterministic_no_state(self):
        """同一输入两次调用结果相同（无隐藏状态/时钟/随机数）。"""
        rets = [0.02, -0.01] * 10
        for fn in (momentum_20d, mean_reversion_zscore_5d, realized_vol_20d):
            assert fn(rets) == fn(rets)

    def test_preregistered_library_exactly_the_pinned_roster(self):
        """预注册库必须与固定名单完全一致——多一个都是未经 PR 的扩张。
        Phase 1 恰好 3 个；prereg v2（2026-12-13 §4）经本分支 PR 扩张为
        3 + 4（门控动量 ×3 档 + 跨资产确认）。"""
        assert set(list_factors()) == {
            "momentum_20d", "mean_reversion_zscore_5d", "realized_vol_20d",
            "regime_gate_mom20_tau020", "regime_gate_mom20_tau025",
            "regime_gate_mom20_tau030", "xasset_mom20"}
        for name, spec in FACTOR_LIBRARY.items():
            assert spec.preregistered is True
            assert spec.description
            assert callable(spec.fn)

    def test_compute_factor_dispatch_and_unknown(self):
        rets = [0.01] * 20
        assert compute_factor("momentum_20d", rets) == momentum_20d(rets)
        with pytest.raises(KeyError):
            compute_factor("alpha_001", rets)


# ---------------------------------------------------------------------------
# experiment_registry — append-only / 不可变 / 哈希链
# ---------------------------------------------------------------------------

def _record(h="H-001", factor="momentum_20d", verdict="FAIL",
            evidence="artifacts/evidence/r7/h001.json", note="") -> ExperimentRecord:
    return ExperimentRecord(hypothesis_id=h, factor_name=factor,
                            verdict=verdict, evidence_path=evidence, note=note)


class TestRecordImmutability:
    def test_record_is_frozen(self):
        rec = _record()
        with pytest.raises(dataclasses.FrozenInstanceError):
            rec.verdict = "PASS"  # type: ignore[misc]

    def test_verdicts_constrained(self):
        assert VERDICTS == ("PASS", "FAIL", "INCONCLUSIVE")


class TestAppendOnlyRegistry:
    def test_roundtrip_preserves_order_and_fields(self, tmp_path):
        reg = ExperimentRegistry(tmp_path / "experiments.jsonl")
        for i, verdict in enumerate(("PASS", "FAIL", "INCONCLUSIVE")):
            reg.append(_record(h=f"H-{i:03d}", verdict=verdict,
                               evidence=f"artifacts/evidence/r7/h{i:03d}.json"))
        rows = reg.read_all()
        assert [r.hypothesis_id for r in rows] == ["H-000", "H-001", "H-002"]
        assert [r.verdict for r in rows] == ["PASS", "FAIL", "INCONCLUSIVE"]
        assert rows[0].evidence_path == "artifacts/evidence/r7/h000.json"

    def test_missing_file_reads_empty(self, tmp_path):
        """尚无实验 = 空登记簿（不是错误）。"""
        assert ExperimentRegistry(tmp_path / "none.jsonl").read_all() == []

    def test_invalid_verdict_refused_nothing_written(self, tmp_path):
        reg = ExperimentRegistry(tmp_path / "experiments.jsonl")
        with pytest.raises(ValueError, match="verdict"):
            reg.append(_record(verdict="pass"))      # 大小写敏感三值
        with pytest.raises(ValueError, match="verdict"):
            reg.append(_record(verdict="MAYBE"))
        assert list(tmp_path.iterdir()) == []        # 未写入任何字节

    def test_empty_required_fields_refused(self, tmp_path):
        reg = ExperimentRegistry(tmp_path / "experiments.jsonl")
        with pytest.raises(ValueError, match="hypothesis_id"):
            reg.append(_record(h="  "))
        with pytest.raises(ValueError, match="evidence_path"):
            reg.append(_record(evidence=""))
        assert list(tmp_path.iterdir()) == []

    def test_caller_cannot_forge_chain_fields(self, tmp_path):
        reg = ExperimentRegistry(tmp_path / "experiments.jsonl")
        forged = dataclasses.replace(_record(), seq=99, digest="deadbeef")
        with pytest.raises(ValueError, match="chain"):
            reg.append(forged)
        assert list(tmp_path.iterdir()) == []

    def test_no_update_or_delete_api_exists(self):
        """append-only 的第一道保证是 API 形状：不存在任何
        更新/删除/覆盖/清空方法。"""
        forbidden = {"update", "delete", "remove", "overwrite", "edit",
                     "rewrite", "truncate", "clear", "pop", "modify",
                     "set", "patch", "amend"}
        public = {n for n in dir(ExperimentRegistry) if not n.startswith("_")}
        assert not public & forbidden
        assert "append" in public and "read_all" in public

    def test_append_only_growth_and_chain_fields(self, tmp_path):
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        first = reg.append(_record())
        assert first.seq == 1 and first.prev_digest == GENESIS
        assert first.ts_utc and first.digest
        second = reg.append(_record(h="H-002"))
        assert second.seq == 2 and second.prev_digest == first.digest
        lines = path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2                          # 只增：两行两记录
        for i, line in enumerate(lines, start=1):
            row = json.loads(line)
            assert row["seq"] == i


class TestTamperDetection:
    def test_verdict_retro_edit_detected(self, tmp_path):
        """把已归档 FAIL 改成 PASS（最典型的作弊）必须被发现。"""
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        reg.append(_record(h="H-001", verdict="FAIL"))
        reg.append(_record(h="H-002", verdict="PASS"))
        lines = path.read_text(encoding="utf-8").splitlines()
        tampered = [json.loads(l) for l in lines]
        assert tampered[0]["verdict"] == "FAIL"
        tampered[0]["verdict"] = "PASS"
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in tampered)
            + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="digest"):
            reg.read_all()

    def test_middle_line_deletion_detected(self, tmp_path):
        """删除中间一条（藏掉一次失败实验）→ seq 断链被拒。"""
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        for i in range(3):
            reg.append(_record(h=f"H-{i:03d}"))
        lines = path.read_text(encoding="utf-8").splitlines()
        del lines[1]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="seq"):
            reg.read_all()

    def test_prev_pointer_corruption_detected(self, tmp_path):
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        reg.append(_record(h="H-001"))
        reg.append(_record(h="H-002"))
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[1])
        row["prev_digest"] = "0" * 64
        lines[1] = json.dumps(row, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="prev"):
            reg.read_all()

    def test_malformed_line_detected(self, tmp_path):
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        reg.append(_record())
        with path.open("a", encoding="utf-8") as fh:
            fh.write("NOT_JSON_LINE\n")
        with pytest.raises(RegistryIntegrityError, match="line 2"):
            reg.read_all()

    def test_unknown_verdict_in_file_detected(self, tmp_path):
        """文件里出现三值之外的 verdict（绕过 API 直写）→ 拒读。"""
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        reg.append(_record())
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[0])
        row["verdict"] = "100%_WIN"
        lines[0] = json.dumps(row, ensure_ascii=False)
        # 连带修 digest 才能到达 verdict 校验层——双重防线
        from trading_lab.security.canonical import canonical_digest
        payload = {k: row[k] for k in
                   ("hypothesis_id", "factor_name", "verdict",
                    "evidence_path", "note", "seq", "ts_utc", "prev_digest")}
        row["digest"] = canonical_digest(payload)
        lines[0] = json.dumps(row, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="verdict"):
            reg.read_all()

    def test_append_refuses_on_unverified_history(self, tmp_path):
        """verify-before-append：历史被篡改后，登记簿拒绝继续写入
        （实验永远不在未验证历史上继续）。"""
        path = tmp_path / "experiments.jsonl"
        reg = ExperimentRegistry(path)
        reg.append(_record(h="H-001"))
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[0])
        row["note"] = "silently edited"
        lines[0] = json.dumps(row, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError):
            reg.append(_record(h="H-002"))
