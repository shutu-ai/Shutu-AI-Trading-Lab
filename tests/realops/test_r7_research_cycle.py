"""R7 C线 Phase 2 — 自主研究闭环测试（TDD，先于实现）.

三个被测面（预注册于 configs/r7_prereg.yaml 与
docs/plans/R7_research_agent_design.md §3 S1/S3/S4）：

1. 假设生成（research_agent.hypothesis）：预注册模板库覆盖恰好 3 个
   因子；hypothesis_id 是内容的确定性哈希；枚举 = factor_library ×
   universe − 已登记组合（任何状态都算已登记）；每轮试验数上限 12
   如实强制；登记 = HYPOTHESIZED 状态追加进 append-only 生命周期账本。
2. 等基验证（research_agent.validate）：三值判定纯函数（零分母 →
   INCONCLUSIVE，绝不报 100%）；因子规则 arm 在合成 bars 上手工推导
   （动量/波动规则进出场、预热不足不交易）；等基契约 dataset_hash
   不匹配 → BasisMismatch 拒绝出结论；全窗口结果永远标注
   FULL_WINDOW_DEVELOPMENT，结构上不进入判定输入。
3. 假设生命周期账本（experiment_registry.HypothesisLedger）：
   HYPOTHESIZED → VALIDATED(PASS) / ARCHIVED(FAIL/INCONCLUSIVE + reasons)
   的 append-only 状态机 + 哈希链防篡改；闭环运行器一条命令产出
   JSON+HTML 报告与 next_research_inputs。

诚实性：所有判定 HIST-EXP——历史实验 ≠ 策略有效性（UNVERIFIED）。
"""
from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT,
           REPO_ROOT / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from trading_lab.business.research_execution import ResearchEngine  # noqa: E402
from trading_lab.backtest.engine import DEFAULT_COST  # noqa: E402
from trading_lab.business.research import CurveRecorder  # noqa: E402
from trading_lab.contracts import AdjustmentKind, MarketBar  # noqa: E402
from trading_lab.research_agent.experiment_registry import (  # noqa: E402
    GENESIS,
    HYPOTHESIS_STATUSES,
    VERDICTS,
    ExperimentRecord,
    ExperimentRegistry,
    HypothesisLedger,
    HypothesisRecord,
    RegistryIntegrityError,
)
from trading_lab.research_agent.factor_library import list_factors  # noqa: E402
from trading_lab.research_agent.hypothesis import (  # noqa: E402
    MAX_TRIALS_PER_ROUND,
    STATEMENT_TEMPLATES,
    STUDY_PREREG,
    HypothesisSpec,
    enumerate_unverified,
    hypothesis_id_for,
    register_hypotheses,
)
from trading_lab.research_agent.validate import (  # noqa: E402
    FACTOR_RULES,
    FINAL_OOS_START,
    FULL_WINDOW_LABEL,
    RESEARCH_WINDOW_END,
    RESEARCH_WINDOW_START,
    WF_FOLDS,
    ExperimentOutcome,
    SegmentScore,
    assert_equal_basis_hashes,
    evaluate_verdict,
    run_factor_rule,
    run_hypothesis_experiment,
)


# ---------------------------------------------------------------------------
# shared synthetic-bar builders (engine-direct, no snapshot needed)
# ---------------------------------------------------------------------------

UTC = dt.timezone.utc


def _bar(symbol: str, i: int, *, close: str, event_hour: int = 20) -> MarketBar:
    price = Decimal(close)
    event = dt.datetime(2021, 1, 4, event_hour, 0, tzinfo=UTC) \
        + dt.timedelta(days=i)
    return MarketBar(
        asset_id=symbol,
        ts_event_utc=event,
        ts_available_utc=event + dt.timedelta(days=1, hours=17, minutes=30),
        interval="1Day",
        open=price - Decimal("0.50"),
        high=price + Decimal("1.00"),
        low=price - Decimal("1.00"),
        close=price,
        volume=Decimal("1000000"),
        source="FAKE_TRANSPORT",
        adjustment=AdjustmentKind.RAW,
        quality="SYNTHETIC_OK",
    )


def _series(symbol: str, closes: list[str]) -> list[MarketBar]:
    return [_bar(symbol, i, close=c) for i, c in enumerate(closes)]


def _engine(bars, initial: Decimal = Decimal("100000")) -> ResearchEngine:
    return ResearchEngine(bars=bars, initial_cash=initial, seed=0,
                          dataset_hash="synthetic-test-ds",
                          code_hash="synthetic-test-code")


# ---------------------------------------------------------------------------
# 1. hypothesis 模板 / ID / 枚举 / 登记
# ---------------------------------------------------------------------------

class TestHypothesisTemplates:
    def test_templates_cover_exactly_the_preregistered_factors(self):
        """模板库恰好覆盖 factor_library 的 3 个预注册因子——模板与因子
        库同源扩张，多一个模板都是未经 PR 的扩张。"""
        assert set(STATEMENT_TEMPLATES) == set(list_factors())

    def test_templates_are_symbol_agnostic_sentences(self):
        """模板是 {symbol} 占位句（假设句子本身不含未绑定符号）。"""
        for tpl in STATEMENT_TEMPLATES.values():
            assert "{symbol}" in tpl
            assert "SPY" not in tpl and "QQQ" not in tpl

    def test_statement_carries_rule_and_window_and_stress(self):
        """每个模板声明：进出场规则、检验窗口=全样本 WF、成本压力
        x1/x2/x3（先声明后执行）。"""
        for tpl in STATEMENT_TEMPLATES.values():
            assert "WF" in tpl
            assert "x1/x2/x3" in tpl
            assert ">" in tpl or "<" in tpl or "<=" in tpl


class TestHypothesisId:
    def test_deterministic_and_content_sensitive(self):
        a = hypothesis_id_for("momentum_20d", "SPY",
                              STATEMENT_TEMPLATES["momentum_20d"].format(
                                  symbol="SPY"))
        b = hypothesis_id_for("momentum_20d", "SPY",
                              STATEMENT_TEMPLATES["momentum_20d"].format(
                                  symbol="SPY"))
        c = hypothesis_id_for("momentum_20d", "QQQ",
                              STATEMENT_TEMPLATES["momentum_20d"].format(
                                  symbol="QQQ"))
        assert a == b
        assert a != c
        assert len(a) == 64                      # sha256 hex

    def test_id_is_a_real_hash_of_the_content(self):
        """hypothesis_id 可独立重算（哈希绑定假设内容，不是随机数）。"""
        statement = STATEMENT_TEMPLATES["momentum_20d"].format(symbol="SPY")
        expected = hashlib.sha256(json.dumps(
            {"factor_name": "momentum_20d", "symbol": "SPY",
             "statement": statement, "study_prereg": STUDY_PREREG},
            ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        got = hypothesis_id_for("momentum_20d", "SPY", statement)
        assert got == expected


class TestEnumerateUnverified:
    def test_full_cross_product_in_deterministic_order(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        # prereg v2 扩张后 7 因子 × 2 标的 = 14；cap 提到 14 以看到全积
        specs, deferred = enumerate_unverified(
            symbols=("SPY", "QQQ"), ledger=ledger,
            trial_cap=2 * len(list_factors()))
        assert deferred == 0
        assert len(specs) == 2 * len(list_factors())
        # factor registration order × sorted symbols
        expected = [(f, s) for f in list_factors() for s in ("QQQ", "SPY")]
        assert [(s.factor_name, s.symbol) for s in specs] == expected

    def test_registered_combos_of_any_status_are_skipped(self, tmp_path):
        """未验证 = 登记簿中没有该 hypothesis_id（HYPOTHESIZED 也算已
        登记——重复预注册被拒绝，枚举侧跳过）。"""
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        first, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        register_hypotheses(ledger, first)
        specs, deferred = enumerate_unverified(symbols=("SPY",),
                                               ledger=ledger)
        assert specs == [] and deferred == 0

    def test_trial_cap_enforced_with_disclosed_deferral(self, tmp_path):
        """每轮试验数上限 12（预注册）：cap 收紧时返回前 cap 个并如实
        披露 deferred 数量（prereg v2 扩张后全积 = 14）。"""
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        total = 2 * len(list_factors())
        specs, deferred = enumerate_unverified(
            symbols=("SPY", "QQQ"), ledger=ledger, trial_cap=4)
        assert len(specs) == 4 and deferred == total - 4
        assert MAX_TRIALS_PER_ROUND == 12        # 预注册上限本身

    def test_specs_bind_statement_symbol_and_prereg(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        spec = specs[0]
        assert isinstance(spec, HypothesisSpec)
        assert spec.study_prereg == STUDY_PREREG
        assert spec.symbol in spec.statement
        assert spec.hypothesis_id == hypothesis_id_for(
            spec.factor_name, spec.symbol, spec.statement)


class TestRegisterHypotheses:
    def test_register_appends_hypothesized_records(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        records = register_hypotheses(ledger, specs)
        assert [r.status for r in records] == ["HYPOTHESIZED"] * len(records)
        assert all(r.verdict is None for r in records)
        assert all(r.seq is not None and r.digest for r in records)
        assert ledger.read_all()[0].prev_digest == GENESIS

    def test_duplicate_registration_refused(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        register_hypotheses(ledger, specs)
        with pytest.raises(ValueError, match="already"):
            register_hypotheses(ledger, specs)


# ---------------------------------------------------------------------------
# 2. 三值判定纯函数（零分母 → INCONCLUSIVE）
# ---------------------------------------------------------------------------

class TestEvaluateVerdict:
    def test_pass_when_sharpe_positive_and_x3_not_negative(self):
        """预注册判据：pooled OOS Sharpe(x1) > 0 且 pooled OOS 收益(x3)
        >= 0 → PASS。手工推导：x1 均值 0.001/std 0.001 → Sharpe≈15.87>0；
        x3 和为 0.0004 → 收益≈0.04%>=0。"""
        rets_x1 = [0.001, 0.002, 0.001, 0.0005, 0.0015]
        rets_x3 = [0.0001, 0.0001, 0.0001, 0.0001]
        verdict, reasons = evaluate_verdict(
            pooled_rets_x1=rets_x1, pooled_rets_x3=rets_x3,
            min_segment_stamps=10)
        assert verdict == "PASS" and reasons == ()

    def test_fail_when_sharpe_not_positive(self):
        rets_x1 = [-0.001, -0.002, -0.001, -0.0005]
        rets_x3 = [0.001, 0.001]
        verdict, reasons = evaluate_verdict(
            pooled_rets_x1=rets_x1, pooled_rets_x3=rets_x3,
            min_segment_stamps=10)
        assert verdict == "FAIL"
        assert any("sharpe" in r for r in reasons)

    def test_fail_when_x3_return_flips_negative(self):
        """x3 下翻负（收益 < 0）→ FAIL，即使 x1 Sharpe > 0。"""
        rets_x1 = [0.001, 0.0015, 0.0008, 0.0012, 0.0009]
        rets_x3 = [-0.01, -0.01, -0.005]
        verdict, reasons = evaluate_verdict(
            pooled_rets_x1=rets_x1, pooled_rets_x3=rets_x3,
            min_segment_stamps=10)
        assert verdict == "FAIL"
        assert any("x3" in r for r in reasons)

    def test_inconclusive_on_too_few_pooled_returns(self):
        verdict, reasons = evaluate_verdict(
            pooled_rets_x1=[0.001], pooled_rets_x3=[0.001, 0.001],
            min_segment_stamps=10)
        assert verdict == "INCONCLUSIVE"
        assert any("DENOMINATOR" in r for r in reasons)

    def test_inconclusive_on_zero_dispersion(self):
        """pooled x1 收益全相等（std=0）→ Sharpe 分母为零 → INCONCLUSIVE
        （如实，不报 0/100%）。"""
        verdict, reasons = evaluate_verdict(
            pooled_rets_x1=[0.0] * 5, pooled_rets_x3=[0.0] * 5,
            min_segment_stamps=10)
        assert verdict == "INCONCLUSIVE"
        assert any("dispersion" in r for r in reasons)

    def test_inconclusive_on_short_segment(self):
        """任一计分段 stamps < 2 → 零分母 → INCONCLUSIVE。"""
        verdict, _ = evaluate_verdict(
            pooled_rets_x1=[0.001] * 5, pooled_rets_x3=[0.001] * 5,
            min_segment_stamps=1)
        assert verdict == "INCONCLUSIVE"

    def test_verdict_is_always_one_of_the_three_values(self):
        for rets in ([0.01] * 3, [-0.01] * 3, [], [0.0] * 2):
            verdict, _ = evaluate_verdict(
                pooled_rets_x1=rets, pooled_rets_x3=rets,
                min_segment_stamps=5)
            assert verdict in VERDICTS


# ---------------------------------------------------------------------------
# 3. 因子规则 arm（engine-direct 合成 bars 手工推导）
# ---------------------------------------------------------------------------

class TestFactorRuleArm:
    def test_rule_library_covers_exactly_the_preregistered_factors(self):
        assert set(FACTOR_RULES) == set(list_factors())

    def test_momentum_rule_rides_an_uptrend(self):
        """连续 30 日 +0.2%：预热 21 收盘后动量 > 0 → 应买入持有；
        手工推导：第 21 根收盘起 factor ≈ (1.002^20 − 1) ≈ 4.08% > 0。
        （步长取 0.2%：决策收盘 → 成交开盘的间隔 < 0.5% 仓位缓冲，
        订单按真实经济成交——REJECT 数如实返回、此处为 0。）"""
        closes = [f"{100 * (1.002 ** i):.4f}" for i in range(30)]
        eng = _engine({"SPY": _series("SPY", closes)})
        rec = CurveRecorder(eng)
        result = run_factor_rule(eng, symbol="SPY", factor_name="momentum_20d",
                                 record=rec)
        assert eng.account.positions.get("SPY", Decimal("0")) > 0
        assert result["decisions"] >= 1
        assert result["rejects"] == 0
        assert len(rec.stamps) >= 25             # 曲线同步记录（先记录后归档）

    def test_momentum_rule_stays_cash_in_a_downtrend(self):
        closes = [f"{100 * (0.995 ** i):.4f}" for i in range(30)]
        eng = _engine({"SPY": _series("SPY", closes)})
        rec = CurveRecorder(eng)
        result = run_factor_rule(eng, symbol="SPY", factor_name="momentum_20d",
                                 record=rec)
        assert eng.account.positions.get("SPY", Decimal("0")) == 0
        assert result["decisions"] == 0
        assert len(rec.stamps) >= 25

    def test_vol_rule_holds_when_calm_flips_cash_when_stressed(self):
        """手工推导波动规则：恒定收益 → 实现波动 0.0 ≤ 0.25 → 持有；
        ±2% 交替 → 0.02×√252 ≈ 0.3175 > 0.25 → 全程现金。"""
        calm = _engine({"SPY": _series("SPY", ["100.00"] * 30)})
        rec_calm = CurveRecorder(calm)
        run_factor_rule(calm, symbol="SPY", factor_name="realized_vol_20d",
                        record=rec_calm)
        assert calm.account.positions.get("SPY", Decimal("0")) > 0

        stressed_closes = ["102.00", "98.00"] * 15
        stressed = _engine({"SPY": _series("SPY", stressed_closes)})
        rec_stressed = CurveRecorder(stressed)
        run_factor_rule(stressed, symbol="SPY",
                        factor_name="realized_vol_20d", record=rec_stressed)
        assert stressed.account.positions.get("SPY", Decimal("0")) == 0

    def test_insufficient_warmup_no_trades_but_curve_recorded(self):
        """预热不足（< 因子窗口+1 收盘）→ 不交易、不猜；曲线仍逐段记录。
        每个交易日只记录一次收盘估值。"""
        closes = [f"{100 + i:.2f}" for i in range(10)]      # < 21 收盘
        eng = _engine({"SPY": _series("SPY", closes)})
        rec = CurveRecorder(eng)
        result = run_factor_rule(eng, symbol="SPY",
                                 factor_name="momentum_20d", record=rec)
        assert result["decisions"] == 0
        assert eng.account.positions.get("SPY", Decimal("0")) == 0
        assert len(rec.stamps) == len({s[0] for s in rec.stamps}) == 10

    def test_arm_is_deterministic(self):
        closes = [f"{100 * (1.003 ** i):.4f}" for i in range(28)]
        runs = []
        for _ in range(2):
            eng = _engine({"SPY": _series("SPY", closes)})
            rec = CurveRecorder(eng)
            run_factor_rule(eng, symbol="SPY", factor_name="momentum_20d",
                            record=rec)
            runs.append([(s[0], s[1]) for s in rec.stamps])
        assert runs[0] == runs[1]

    def test_unknown_factor_refused(self):
        eng = _engine({"SPY": _series("SPY", ["100.00"] * 25)})
        with pytest.raises(KeyError):
            run_factor_rule(eng, symbol="SPY", factor_name="alpha_001",
                            record=CurveRecorder(eng))


# ---------------------------------------------------------------------------
# 4. 等基契约强制（dataset_hash 不匹配 → 拒绝出结论）
# ---------------------------------------------------------------------------

class TestEqualBasisEnforcement:
    def _contract(self):
        return {"dataset_hash": "a" * 64, "code_sha": "b" * 64}

    def _segment(self, ds_hash: str) -> SegmentScore:
        return SegmentScore(
            label="F1", start="2021-01-04", end="2021-02-04",
            metrics=None, daily_log_returns=(), stamps=0,
            dataset_hash=ds_hash, arm="candidate")

    def test_matching_hashes_pass(self):
        contract = self._contract()
        assert_equal_basis_hashes(contract, [self._segment("a" * 64)])

    def test_mismatched_segment_refuses_verdict(self):
        """任一 arm 的 dataset_hash ≠ 契约 → BasisMismatch（不出判定）。"""
        contract = self._contract()
        with pytest.raises(Exception, match="dataset_hash"):
            assert_equal_basis_hashes(
                contract, [self._segment("a" * 64),
                           self._segment("c" * 64)])

    def test_placeholder_contract_refused(self):
        """占位串契约（<8 位）→ BasisMismatch——契约只绑真实哈希。"""
        with pytest.raises(Exception, match="placeholder"):
            assert_equal_basis_hashes(
                {"dataset_hash": "short", "code_sha": "x"},
                [self._segment("short")])


# ---------------------------------------------------------------------------
# 5. 迷你快照 fixture + 端到端 WF 实验（诚实标签 / 判定结构）
# ---------------------------------------------------------------------------

_MANIFEST_SCHEMA = "collection_manifest_v1"


def _write_mini_snapshot(root: Path, sessions: int = 60,
                         start: dt.date = dt.date(2021, 1, 4)) -> Path:
    """手搭探针传输快照（真实 manifest 形状；哈希/行数一致）。
    价格 = base × 1.002^i（0.2%/日温和上行，决策→成交间隔 < 仓位缓冲，
    open = close − 0.10）。"""
    root.mkdir(parents=True, exist_ok=True)
    specs: dict[str, list[MarketBar]] = {}
    for symbol, base in (("SPY", 100), ("QQQ", 200)):
        bars = []
        for i in range(sessions):
            price = (Decimal(str(base)) * Decimal("1.002") ** i) \
                .quantize(Decimal("0.01")) - Decimal("0.10")
            event = dt.datetime.combine(start + dt.timedelta(days=i),
                                        dt.time(20, 0), tzinfo=UTC)
            bars.append(MarketBar(
                asset_id=symbol, ts_event_utc=event,
                ts_available_utc=event + dt.timedelta(hours=17, minutes=30),
                interval="1Day", open=price,
                high=price + Decimal("0.50"), low=price - Decimal("0.50"),
                close=price + Decimal("0.10"), volume=Decimal("1000000"),
                source="FAKE_TRANSPORT", adjustment=AdjustmentKind.RAW,
                quality="SYNTHETIC_OK"))
        specs[symbol] = bars
        directory = root / symbol
        directory.mkdir()
        payload = "\n".join(b.model_dump_json() for b in bars) + "\n"
        (directory / "bars.jsonl").write_text(payload, encoding="utf-8")
    manifest = {
        "schema": _MANIFEST_SCHEMA,
        "status": "COLLECTED",
        "namespace": "historical_research",
        "window": {"start": start.isoformat(),
                   "end": (start + dt.timedelta(days=sessions - 1))
                   .isoformat()},
        "transport": {"mode": "probe", "label": "FAKE_TRANSPORT",
                      "real_network_used": False},
        "calendar_supply": {"version": "TEST-v1", "hash": "a" * 64,
                            "hash_frozen": "b" * 64},
        "symbols": {symbol: {"row_count": len(bars),
                             "bars_sha256": hashlib.sha256(
                                 (root / symbol / "bars.jsonl")
                                 .read_bytes()).hexdigest()}
                    for symbol, bars in specs.items()},
        "license": {"status": "LICENSE_VERIFIED"},
        "pit": {"level": "VERIFIED", "rule": "daily_close_available_next_open"},
        "admission": {"status": "RESEARCH_ADMITTED"},
    }
    (root / "collection_manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return root


class TestRunHypothesisExperiment:
    def test_end_to_end_mini_window_structure_and_honest_labels(
            self, tmp_path):
        """迷你窗口端到端：结构完整（等基契约真实哈希、OOS 分段、
        全窗口单独 FULL_WINDOW_DEVELOPMENT 标注、证据 JSON 落盘）。"""
        snapshot = _write_mini_snapshot(tmp_path / "snap", sessions=60)
        out_dir = tmp_path / "cycle"
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        outcome = run_hypothesis_experiment(
            specs[0], snapshot_dir=snapshot, repo_root=REPO_ROOT,
            output_dir=out_dir,
            window_start=dt.date(2021, 1, 4),
            window_end=dt.date(2021, 3, 4),
            folds=(("F1", dt.date(2021, 2, 1), dt.date(2021, 2, 20)),),
            final_oos_start=dt.date(2021, 2, 20),
            initial_cash=Decimal("100000"))
        assert isinstance(outcome, ExperimentOutcome)
        assert outcome.verdict in VERDICTS
        # 等基契约是真实哈希（占位串不过关）
        assert len(outcome.contract["dataset_hash"]) == 64
        assert len(outcome.contract["code_sha"]) >= 8
        # OOS 分段 = folds + final OOS
        assert len(outcome.oos_segments) == 2
        labels = {seg.label for seg in outcome.oos_segments}
        assert labels == {"F1", "FINAL_OOS"}
        # 全窗口结果永远单独标注，不冒充 OOS
        assert FULL_WINDOW_LABEL == "FULL_WINDOW_DEVELOPMENT"
        assert "note" in outcome.full_window_development
        assert "非 OOS" in outcome.full_window_development["note"]
        assert set(outcome.full_window_development["candidate"]) \
            == {"x1", "x2", "x3"}
        # 证据 JSON 落盘且带契约
        evidence = json.loads(
            (out_dir / "evidence" / f"{specs[0].hypothesis_id}.json")
            .read_text(encoding="utf-8"))
        assert evidence["contract"]["dataset_hash"] == \
            outcome.contract["dataset_hash"]
        assert evidence["hypothesis_id"] == specs[0].hypothesis_id

    def test_zero_denominator_reports_inconclusive_honestly(
            self, tmp_path):
        """迷你窗口（计分段退化：pooled 收益零离散度）→ INCONCLUSIVE，
        附原因——绝不报 100%。"""
        snapshot = _write_mini_snapshot(tmp_path / "snap", sessions=30)
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        outcome = run_hypothesis_experiment(
            specs[0], snapshot_dir=snapshot, repo_root=REPO_ROOT,
            output_dir=tmp_path / "cycle",
            window_start=dt.date(2021, 1, 4),
            window_end=dt.date(2021, 1, 25),
            folds=(("F1", dt.date(2021, 1, 25), dt.date(2021, 1, 25)),),
            final_oos_start=dt.date(2021, 1, 25),
            initial_cash=Decimal("100000"))
        assert outcome.verdict == "INCONCLUSIVE"
        assert outcome.reasons
        assert any("DENOMINATOR" in r or "dispersion" in r
                   for r in outcome.reasons)

    def test_deterministic_outcome_for_same_inputs(self, tmp_path):
        snapshot = _write_mini_snapshot(tmp_path / "snap", sessions=60)
        kw = dict(snapshot_dir=snapshot, repo_root=REPO_ROOT,
                  window_start=dt.date(2021, 1, 4),
                  window_end=dt.date(2021, 3, 4),
                  folds=(("F1", dt.date(2021, 2, 1), dt.date(2021, 2, 20)),),
                  final_oos_start=dt.date(2021, 2, 20),
                  initial_cash=Decimal("100000"))
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        o1 = run_hypothesis_experiment(specs[0], output_dir=tmp_path / "o1",
                                       **kw)
        o2 = run_hypothesis_experiment(specs[0], output_dir=tmp_path / "o2",
                                       **kw)
        assert o1.verdict == o2.verdict
        assert o1.oos_pooled == o2.oos_pooled
        assert o1.contract["dataset_hash"] == o2.contract["dataset_hash"]

    def test_baseline_b1_reported_descriptively_not_in_verdict(
            self, tmp_path):
        """B1 基线同契约运行，只作描述性对照——判定输入里没有 B1。"""
        snapshot = _write_mini_snapshot(tmp_path / "snap", sessions=60)
        ledger = HypothesisLedger(tmp_path / "hypotheses.jsonl")
        specs, _ = enumerate_unverified(symbols=("SPY",), ledger=ledger)
        outcome = run_hypothesis_experiment(
            specs[0], snapshot_dir=snapshot, repo_root=REPO_ROOT,
            output_dir=tmp_path / "cycle",
            window_start=dt.date(2021, 1, 4),
            window_end=dt.date(2021, 3, 4),
            folds=(("F1", dt.date(2021, 2, 1), dt.date(2021, 2, 20)),),
            final_oos_start=dt.date(2021, 2, 20),
            initial_cash=Decimal("100000"))
        assert outcome.baseline_b1_full_window is not None
        evidence = json.loads(
            (tmp_path / "cycle" / "evidence" /
             f"{specs[0].hypothesis_id}.json").read_text(encoding="utf-8"))
        # 判定域只有候选 OOS：verdict_inputs 不含基线/全窗口
        assert set(evidence["verdict_inputs"]) <= {"pooled_rets_x1",
                                                   "pooled_rets_x3",
                                                   "min_segment_stamps"}


# ---------------------------------------------------------------------------
# 6. HypothesisLedger — 生命周期 append-only + 哈希链
# ---------------------------------------------------------------------------

def _hyp_record(h="HYP-1", factor="momentum_20d", symbol="SPY",
                status="HYPOTHESIZED", verdict=None, reasons=(),
                experiment_seq=None, evidence="") -> HypothesisRecord:
    return HypothesisRecord(
        hypothesis_id=h, factor_name=factor, symbol=symbol,
        statement="SPY 20 日动量具有时序预测力", status=status,
        verdict=verdict, reasons=reasons, experiment_seq=experiment_seq,
        evidence_path=evidence)


class TestHypothesisLedgerShape:
    def test_append_only_api(self):
        forbidden = {"update", "delete", "remove", "overwrite", "edit",
                     "rewrite", "truncate", "clear", "pop", "modify",
                     "set", "patch", "amend"}
        public = {n for n in dir(HypothesisLedger) if not n.startswith("_")}
        assert not public & forbidden
        assert {"append", "read_all"} <= public

    def test_statuses_vocabulary(self):
        assert HYPOTHESIS_STATUSES == ("HYPOTHESIZED", "VALIDATED",
                                       "ARCHIVED")

    def test_missing_file_reads_empty(self, tmp_path):
        assert HypothesisLedger(tmp_path / "none.jsonl").read_all() == []

    def test_roundtrip_normalizes_reasons_to_tuple(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record())
        rows = ledger.read_all()
        assert rows[0].seq == 1 and rows[0].prev_digest == GENESIS
        assert isinstance(rows[0].reasons, tuple)


class TestHypothesisLifecycleGuards:
    def test_duplicate_hypothesized_refused(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record())
        with pytest.raises(ValueError, match="already"):
            ledger.append(_hyp_record())

    def test_validated_requires_prior_hypothesized_and_pass(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        with pytest.raises(ValueError, match="HYPOTHESIZED"):
            ledger.append(_hyp_record(status="VALIDATED", verdict="PASS",
                                      experiment_seq=1))
        ledger.append(_hyp_record())
        with pytest.raises(ValueError, match="PASS"):
            ledger.append(_hyp_record(status="VALIDATED", verdict="FAIL",
                                      experiment_seq=1))

    def test_validated_requires_experiment_seq(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record())
        with pytest.raises(ValueError, match="experiment_seq"):
            ledger.append(_hyp_record(status="VALIDATED", verdict="PASS"))

    def test_archived_requires_fail_or_inconclusive_with_reasons(
            self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record())
        with pytest.raises(ValueError, match="reasons"):
            ledger.append(_hyp_record(status="ARCHIVED", verdict="FAIL",
                                      reasons=(), experiment_seq=2))
        with pytest.raises(ValueError, match="ARCHIVED"):
            ledger.append(_hyp_record(status="ARCHIVED", verdict="PASS",
                                      reasons=("x",), experiment_seq=2))

    def test_full_lifecycle_then_terminal_is_final(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record())
        ledger.append(_hyp_record(status="ARCHIVED", verdict="INCONCLUSIVE",
                                  reasons=("DENOMINATOR:pooled<2",),
                                  experiment_seq=3,
                                  evidence="artifacts/evidence/r7/x.json"))
        rows = ledger.read_all()
        assert [r.status for r in rows] == ["HYPOTHESIZED", "ARCHIVED"]
        with pytest.raises(ValueError, match="terminal"):
            ledger.append(_hyp_record(status="VALIDATED", verdict="PASS",
                                      experiment_seq=4))

    def test_unknown_status_refused(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        with pytest.raises(ValueError, match="status"):
            ledger.append(_hyp_record(status="MAYBE"))


class TestHypothesisLedgerTamperDetection:
    def test_status_retro_edit_detected(self, tmp_path):
        """把 ARCHIVED(FAIL) 篡改成 VALIDATED(PASS)（最典型的作弊）→
        digest 失配拒读。"""
        path = tmp_path / "h.jsonl"
        ledger = HypothesisLedger(path)
        ledger.append(_hyp_record())
        ledger.append(_hyp_record(status="ARCHIVED", verdict="FAIL",
                                  reasons=("sharpe<=0",),
                                  experiment_seq=2))
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[1])
        row["status"], row["verdict"] = "VALIDATED", "PASS"
        row["reasons"] = []
        lines[1] = json.dumps(row, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="digest"):
            ledger.read_all()

    def test_middle_deletion_detected(self, tmp_path):
        path = tmp_path / "h.jsonl"
        ledger = HypothesisLedger(path)
        ledger.append(_hyp_record(h="H1"))
        ledger.append(_hyp_record(h="H2"))
        ledger.append(_hyp_record(h="H3"))
        lines = path.read_text(encoding="utf-8").splitlines()
        del lines[1]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError, match="seq"):
            ledger.read_all()

    def test_append_refuses_on_tampered_history(self, tmp_path):
        path = tmp_path / "h.jsonl"
        ledger = HypothesisLedger(path)
        ledger.append(_hyp_record())
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[0])
        row["statement"] = "silently edited"
        lines[0] = json.dumps(row, ensure_ascii=False)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(RegistryIntegrityError):
            ledger.append(_hyp_record(h="H2"))

    def test_latest_status_resolution(self, tmp_path):
        ledger = HypothesisLedger(tmp_path / "h.jsonl")
        ledger.append(_hyp_record(h="H1"))
        ledger.append(_hyp_record(h="H2"))
        ledger.append(_hyp_record(h="H1", status="ARCHIVED",
                                  verdict="FAIL", reasons=("x",),
                                  experiment_seq=9))
        latest = ledger.latest_by_id()
        assert latest["H1"].status == "ARCHIVED"
        assert latest["H2"].status == "HYPOTHESIZED"


# ---------------------------------------------------------------------------
# 7. 闭环运行器（一条命令：枚举→实验→登记→JSON+HTML 报告）
# ---------------------------------------------------------------------------

class TestResearchCycleRunner:
    def _run(self, tmp_path, symbols=("SPY",), factors=None):
        import run_r7_research_cycle as runner
        snapshot = _write_mini_snapshot(tmp_path / "snap", sessions=60)
        registry_dir = tmp_path / "registry"
        out_dir = tmp_path / "cycle"
        report = runner.run_cycle(
            snapshot_dir=snapshot, output_dir=out_dir,
            registry_dir=registry_dir, repo_root=REPO_ROOT,
            symbols=symbols,
            factors=factors or ("momentum_20d",),
            trial_cap=2,
            window_start=dt.date(2021, 1, 4),
            window_end=dt.date(2021, 3, 4),
            folds=(("F1", dt.date(2021, 2, 1), dt.date(2021, 2, 20)),),
            final_oos_start=dt.date(2021, 2, 20),
            initial_cash=Decimal("100000"))
        return report, registry_dir, out_dir

    def test_one_command_produces_registry_and_reports(self, tmp_path):
        report, registry_dir, out_dir = self._run(tmp_path)
        # 登记簿两侧都有真实行（假设生命周期 = 登记 + 终态两行）
        hyp_rows = HypothesisLedger(
            registry_dir / "hypotheses.jsonl").read_all()
        exp_rows = ExperimentRegistry(
            registry_dir / "experiments.jsonl").read_all()
        assert len(hyp_rows) == 2
        assert [r.status for r in hyp_rows] == ["HYPOTHESIZED",
                                                hyp_rows[1].status]
        assert hyp_rows[1].status in ("VALIDATED", "ARCHIVED")
        assert len(exp_rows) == 1
        assert report["verdict_distribution"][exp_rows[0].verdict] == 1
        # 生命周期记录带 reasons（若归档）与 experiment_seq 链接
        assert hyp_rows[1].experiment_seq == exp_rows[0].seq
        if hyp_rows[1].status == "ARCHIVED":
            assert hyp_rows[1].reasons
        # JSON + HTML 报告落盘
        assert (out_dir / "research_report.json").is_file()
        html = (out_dir / "research.html").read_text(encoding="utf-8")
        assert "UNVERIFIED" in html
        assert FULL_WINDOW_LABEL in html

    def test_next_research_inputs_derived_from_archived(self, tmp_path):
        report, _, _ = self._run(tmp_path)
        assert "next_research_inputs" in report
        nri = report["next_research_inputs"]
        assert "falsified" in nri and "open_combinations" in nri
        # 若本轮归档了假设，被证伪方向如实列出
        if report["archived_count"]:
            assert nri["falsified"]
            assert all("factor_name" in f and "reasons" in f
                       for f in nri["falsified"])

    def test_cycle_report_prereg_label_matches_specs(self, tmp_path):
        """审查修复（2026-12-13）：cycle 报告的 prereg 标签必须来自本轮
        specs 的真实 prereg，而不是硬编码 v1 常量——v2 家族轮次的落盘
        报告不得与其自身逐假设证据相互矛盾。"""
        report, _, _ = self._run(
            tmp_path, factors=("regime_gate_mom20_tau025",))
        assert report["study_prereg"] == "r7-c-line-prereg-v2"

    def test_second_round_skips_registered_hypotheses(self, tmp_path):
        """闭环可重复运行：已登记组合（任何状态）不再重复试验。"""
        report1, registry_dir, _ = self._run(tmp_path)
        import run_r7_research_cycle as runner
        snapshot = tmp_path / "snap"
        report2 = runner.run_cycle(
            snapshot_dir=snapshot, output_dir=tmp_path / "cycle2",
            registry_dir=registry_dir, repo_root=REPO_ROOT,
            symbols=("SPY",), factors=("momentum_20d",), trial_cap=2,
            window_start=dt.date(2021, 1, 4),
            window_end=dt.date(2021, 3, 4),
            folds=(("F1", dt.date(2021, 2, 1), dt.date(2021, 2, 20)),),
            final_oos_start=dt.date(2021, 2, 20),
            initial_cash=Decimal("100000"))
        assert report2["trial_budget"]["registered_this_round"] == 0
        assert report2["trial_budget"]["deferred"] == 0

    def test_trial_cap_binding_in_runner(self, tmp_path):
        """运行器如实强制本轮试验上限（>cap 的组合披露为 deferred）。"""
        report, _, _ = self._run(tmp_path, symbols=("SPY", "QQQ"),
                                 factors=("momentum_20d",
                                          "realized_vol_20d"))
        # 4 个组合，cap=2 → 本轮只跑 2 个
        assert report["trial_budget"]["registered_this_round"] == 2
        assert report["trial_budget"]["deferred"] == 2


# ---------------------------------------------------------------------------
# 8. 研究面导入纪律（research_agent 不导入 oms/risk/brokers/data）
# ---------------------------------------------------------------------------

class TestImportDiscipline:
    _FORBIDDEN = ("trading_lab.oms", "trading_lab.risk",
                  "trading_lab.brokers", "trading_lab.data")

    def test_research_agent_never_imports_trading_planes(self):
        pkg_dir = REPO_ROOT / "src" / "trading_lab" / "research_agent"
        for py in sorted(pkg_dir.rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = []
                if isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                for m in modules:
                    for root in self._FORBIDDEN:
                        assert m != root and not m.startswith(root + "."), \
                            f"{py}: forbidden import {m}"

    def test_no_artifacts_or_poc_fragments(self):
        pkg_dir = REPO_ROOT / "src" / "trading_lab" / "research_agent"
        for py in sorted(pkg_dir.rglob("*.py")):
            lowered = str(py).lower()
            assert "artifact" not in lowered and "/poc/" not in lowered
