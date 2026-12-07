# DeepSeek 研究授权审计 — 2026-12-07（工作单 §5）

## 结论(先行)

**缺口成立**:R7 两轮真实 AI 研究(12 次调用,$0.016471)的提示词内容为市场结构
研究(STRUCTURED_DSL 研究假设),而当时有效的唯一书面 LLM scope——
`provider_activation.yaml` 与两轮报告各自携带的 `authorization.scope`——均为
**"Only public-domain Federal Reserve press-release text"**。预算维度(≤1000 次/
$20.00)在 R4-AUTH-B-ADJUSTMENT-20261130 信封内且未超限;**范围维度无独立覆盖**。
按工作单指令:即日起新增 R7 真实 LLM 研究调用**暂停**,最小授权补充方案已起草
(`AUTH_B_R7_scope_rider_DRAFT.md`,待账户所有者裁决/签署);正常 Fed 新闻稿信息
分析不受影响,继续运行。

## 事实链

| 项 | 实测 | 来源 |
|---|---|---|
| 现行书面 scope | "Only public-domain Federal Reserve press-release text (apps/info_gateway/fed_releases.py output). Never: … No order/risk authority. Envelope: <=1000 calls, hard cap $20.00 total; monthly cap … DISABLED …" | `C:\shutu\secrets\provider_activation.yaml`(与运行时一致,`-VerifyOnly` 每晚核对其存在) |
| R7 round1(12-02) | 6 次真实调用,spent $0.006184,verdict PASS 3 / FAIL 1 / INCONCLUSIVE 2;authorization_ref=R4-AUTH-B-ADJUSTMENT-20261130;**scope 字段原文同上(Fed-only)** | `artifacts/evidence/r7/ai_cycle_20261202_round1/ai_research_report.json` |
| R7 round2(12-02) | 6 次真实调用,spent $0.010287,verdict PASS 4 / FAIL 1 / INCONCLUSIVE 1;同上引用、同 Fed-only scope 原文 | `artifacts/evidence/r7/ai_cycle_20261202_round2/ai_research_report.json` |
| 12-01 R7 周期 | `llm_participation = "NONE — 本周期全部结论为预注册模板"`(无调用) | `C:\shutu\runs\r7_evidence\cycle_20261201\research_report.json` |
| 全局账本对账 | `budget.sqlite3` 14 行 SUM(actual_cost_usd)=**0.016905 精确** = 1 legacy(11-28,$0.000217)+ 12 R7(12-02 迁移,$0.016471)+ 1 生产 12-01($0.000217);note 字段逐行携带迁移溯源 | `C:\shutu\state\llm\budget.sqlite3`(mode=ro) |
| 运行日志宣称 | "14 call(s), spent $0.016905 of $20.00" | `daily_cycle_2026-12-03.log`(12-07 运行)✓ 三方一致 |
| 预算文本漂移 | `auth_states.json` basis 写 "$2.00";运行时/激活文件/报告均为 **$20.00**(激活文件内注明 "operator-corrected from the proposed $2.00") | 已在本日以**修正注记**处理(见下),原 $2.00 文本保留不改写 |

## PASS 候选清单(§7 输入,7 个)

round1: `ai_vol_718f8d52a8be`(SPY)、`ai_combo_b0a1445a8ab9`(SPY)、
`ai_vol_3c3b8b4c3f46`(SPY);round2: `ai_vol_1af5e9b093ef`(SPY)、
`ai_combo_7296539f6890`(QQQ)、`ai_combo_7296539f6890`(SPY)、
`ai_vol_00230bfda4cb`(QQQ)。

## 暂停的执行语义

- 生产调度链(`run_production.ps1`)不含任何 R7 研究阶段——暂停无需代码闸门;
  本记录即暂停令:在 rider 获得签署前,**不执行任何新的 R7 真实 LLM 周期**。
- 已产出的两轮报告、注册表(registry/experiments.jsonl + hypotheses.jsonl)与
  账本行**保留原样**——它们是真实历史证据,不删除、不重写(工作单 §8)。

## auth_states.json 修正注记(2026-12-07 已应用)

`C:\shutu\state\llm\auth_states.json` 的 `basis` 增补键
`correction_2026_12_07`(原 "$2.00" 文本逐字保留,仅追加注记,不改写历史):
总额上限以 $20.00 为准,依据 = `provider_activation.yaml` `cost_budget_usd: "20.00"`
(内注 operator-corrected)+ AUTH-C 回执"DeepSeek 授权不变:1000 次 / $20"。
