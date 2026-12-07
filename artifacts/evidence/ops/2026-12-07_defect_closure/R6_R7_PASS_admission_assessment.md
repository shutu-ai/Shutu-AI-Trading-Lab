# R6–R7 七个 PASS 候选独立准入评估 — 2026-12-07(工作单 §7)

- 评估方式:**纯确定性核对**(既有准入阻断清单逐项比对),离线、零 LLM 调用。
- 输入:`artifacts/evidence/r7/registry/hypotheses.jsonl`(哈希链注册表,只读)、
  两轮 `ai_research_report.json`(verdict PASS 3 + 4 = 7)。
- **注册表保持只读**:hypotheses/experiments.jsonl 是 digest/prev_digest 哈希链
  (追加必须经 R7 周期工具计算链摘要);本评估属运维证据,记入本目录,不手追
  链上文件——未来任何准入状态变更经 R7 工具链上追加。

## 逐候选评估(7/7)

| # | 注册 seq | 因子 | 标的 | 初筛 | 准入阻断(逐项) | 结论 |
|---|---|---|---|---|---|---|
| 1 | 20 | ai_vol_718f8d52a8be(vol15 低波闸) | SPY | PASS | ADMISSION_NOT_RELEASED ✓ LICENSE_NOT_VERIFIED ✓ PIT_ASSUMED_NOT_VERIFIED ✓ 研究授权缺口(§5)✓ | **NOT ADMITTED** |
| 2 | 21 | ai_combo_b0a1445a8ab9(mom20/vol20 组合) | SPY | PASS | 同上四项 ✓ | **NOT ADMITTED** |
| 3 | 24 | ai_vol_3c3b8b4c3f46(vol30 低波闸) | SPY | PASS | 同上四项 ✓ | **NOT ADMITTED** |
| 4 | 32 | ai_vol_1af5e9b093ef(vol20 低波闸 0.22) | SPY | PASS | 同上四项 ✓ | **NOT ADMITTED** |
| 5 | 33 | ai_combo_7296539f6890(mom20/vol20 w2v1) | QQQ | PASS | 同上四项 ✓ | **NOT ADMITTED** |
| 6 | 34 | ai_combo_7296539f6890(同因子 SPY 侧) | SPY | PASS | 同上四项 ✓ | **NOT ADMITTED** |
| 7 | 35 | ai_vol_00230bfda4cb(vol40 低波闸 0.28) | QQQ | PASS | 同上四项 ✓ | **NOT ADMITTED** |

四项阻断因子的含义与解除前置:

1. **ADMISSION_NOT_RELEASED** — 研究数据准入门未发布(生产运行
   `data_admission.research_admitted=false` 全程)。解除:操作者对研究数据
   准入的显式发布决定(当前无该申请;授权边界不变)。
2. **LICENSE_NOT_VERIFIED** — 行情/日历数据源许可仅操作者声明,未经核证
   (`nyse-2026-current-operator-v1` 附 LICENSE_UNVERIFIED 占位)。解除:
   对照许可来源完成核证并记录。
3. **PIT_ASSUMED_NOT_VERIFIED** — PIT 等级为 ASSUMED(次开可得性假设)。
   解除:以真实前向运行核证可用性假设(与 §4 的 T-1 节奏裁决项联动)。
4. **R7 研究授权缺口(2026-12-07 §5 审计)** — 产生这些候选的 LLM 研究调用
   超出书面 scope,新增调用已暂停;rider 未签。解除:AUTH-B-R7 rider 签署
   (选项 A)或候选改经非 LLM 路径重新独立推导(选项 B 路线)。

## 前向竞争(Champion–Challenger)

- 现状:blend 账本修复已完成沙箱验证(见 `2026-12-07_blend_fix_replay/`),
  challenger 每会话真实评估恢复(重放中 INCUMBENT_LEADING,真实 sharpe 比较)。
- **前向策略竞争 = PENDING_FORWARD**:待修复代码经真实调度运行验证
  (12-08 运行,blend 会话 wrote=true)后,按既有 Champion–Challenger 机制
  开展;竞争仅记录状态,**禁止任何未经验证的自动晋升**
  (`challenger.py PROMOTION_NOTE` + lifecycle 机器独立签批要求,未变)。
- 上述 7 个候选在获得准入前**不进入**任何竞争/晋升路径。

## 结论

7/7 NOT ADMITTED(确定性核对,无例外);无晋升;注册表未被本评估修改;
HOLDOUT=SEALED / PAPER_WRITE=NOT_AUTHORIZED / LIVE=PROHIBITED 不变。
