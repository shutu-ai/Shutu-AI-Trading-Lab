# Cockpit V2 验收后缺陷收口 总报告 — 2026-12-07(工作单 §8)

分支:`repair/r4-research-integrity-learning`(提交 878744d..本报告);全部修复
最小化、复用既有状态机,无架构变更;工作单 §1 无需动作(现有 UI/图表/主题保留)。

## 逐节收口摘要

| 工作单节 | 结果 | 证据 |
|---|---|---|
| §2 恢复并验证真实自动运营 | 任务 **State=Ready 未停用**(无需恢复授权);12-05 部署日无触发(合规)/12-06 触发失败 0x80070002(当日两次批准修复:WinPS→PS7 绝对路径,rider 在案)/12-07 真实触发 PARTIAL exit 7;无任何手工触发冒充 | `2026-12-07_scheduling_reconciliation/`(现场查询存档) |
| §3 learning_blend_shadow 修复 | 根因=腿权重未按 1e-8 量化→pending 现金向上舍入 +4e-9→`TargetPortfolio` 精确校验拒绝(契约未放宽);次因=challenger repo_root=None。两修复 TDD 完成;**沙箱重放 12-02/12-03:exit 0、wrote=true、ledger_ok、账本连续 [12-01→12-03]、challenger 零错误**;V75 参数消费正常;生产账本补齐 = PENDING_FORWARD(由下一次真实运行闭合);禁止清空账户状态——未清,重放全在沙箱 | Task 2/3 提交、`2026-12-07_blend_fix_replay/REPLAY.md` |
| §4 时序与行情完整性 | 12-03 ✓入合并视图(1598 行 missing=[]);12-04=授权节奏未到期(非源缺失,12-08 采集);五类时间分字段呈现;无补造;**T-1 需授权修订(单运行多会话采集≤6 GET/日),现行授权下稳态 D-2——裁决项呈报** | `TIMING_AND_DATA_RECONCILIATION.md` |
| §5 DeepSeek 研究授权 | **缺口证实**:R7 两轮 12 次真实调用($0.016471)超出书面 scope(仅 Fed 新闻稿);新增 R7 研究调用已暂停;最小补充方案 rider 草案(选项 A 追溯覆盖 / 选项 B 仅历史)待签;Fed 信息分析照常;DeepSeek 启用、月帽关、$20/1000 不变;`auth_states.json` $2.00 过期文本以修正注记处理(原文保留) | `AUTH_B_R7_scope_audit.md`、`AUTH_B_R7_scope_rider_DRAFT.md` |
| §6 Cockpit 数据一致性 | 八项全部落地:统一时间截面 ✓ 顶部 PARTIAL 告警 ✓ 快照↔采集账本对账 ✓ 调度查询时间+Last Run/Result ✓ 真实按时率/补跑/异常(新 ops-quality 块,零分母 INCONCLUSIVE)✓ worktree 依赖披露(生产=冻结 ops_repo,不依赖临时 worktree;主仓库 .git 为冻结树依赖)✓ 14 次/$0.016905 三方一致(budget.sqlite3 直读)✓ 技术详情默认折叠 ✓;新版 HTML+本地 echarts.min.js 已提交,离线渲染验证(无外链资源) | Task 6 提交(aa9a97a)、`cockpit/index.html` |
| §7 R6–R7 联合进化 | 7 个 PASS 候选逐一确定性评估:**7/7 NOT ADMITTED**(四项阻断逐项成立);无晋升;注册表哈希链未被触碰;前向竞争 PENDING_FORWARD(待真实运行验证修复) | `R6_R7_PASS_admission_assessment.md` |
| §8 总体收口 | 仅修实际缺陷;一次性迁移脚本归档至 `scripts/maintenance/`(加 STATUS 头,保留历史);真实历史证据全保留(本地-only 原件不提交,sanitized 副本入库);holdout/paper/live 边界不变 | 本次全部提交 |

## 下一次验收判据(工作单 §8 末条)

**真实自动运行证据,而非截图或单测**:

1. 12-08 06:30(+02:00)真实触发(修复部署在先,见部署门);
2. `runs/production/evidence/acceptance_evidence_*.json` 最新记录:
   `status=COMPLETED`、`learning_blend_sessions` 含会话且 wrote=true、
   freeze_check exit 0(新 sha);
3. 生产 blend 账本(沙箱外)恢复连续:processed 追至目标会话;
4. Cockpit 页面由该运行重生成,ops-quality 块按时率样本 +1。

PARTIAL 计数现状:12-07 = 第 1 个 PARTIAL 交易日;**若部署未在 12-09 06:30 前完成
且 12-08/12-09 连续 PARTIAL,将触发 AUTH-C 停止条件 #5**——因此部署门应尽早裁决。

## 待操作者裁决包(部署门 Task 10)

1. PR 创建 + push(分支 `repair/r4-research-integrity-learning` → main;CI 绿后合并);
2. 重冻结部署:禁用任务 → `C:\shutu\ops_repo` 切至新 main sha → 任务动作令牌
   更新(保持 rider 批准的 PS7 绝对路径宿主)→ VerifyOnly 12 项 → 重新启用;
3. §4 T-1 节奏:维持 D-2 并披露(默认)/ 批准授权修订(单运行多会话采集,
   AUTH-A 日帽 6 GET 不变,需 wrapper 采集循环小改,另行小版本);
4. §5 AUTH-B-R7 rider:选项 A(追溯覆盖+扩展 scope)/ 选项 B(仅历史证据);
5. 可选:启用 Task Scheduler Operational 历史日志(12-06 遗留选项,纯诊断)。
