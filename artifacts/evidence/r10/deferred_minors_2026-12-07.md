# R10 延期 minor 清单 (2026-12-07)

裁决 §2: "其余已登记 minor 问题可以延期，不再扩大整改范围。"

## 来源与诚实性说明

round-2 独立全分支评审共 16 项发现: 1 Critical + 5 Important 已在评审修复轮 RED→GREEN 修复 (commit `cda7df6`)；**10 项 Minor 如实暂缓**。暂缓明细的可考记录来源: `regression_2026-12-07.md` (汇总级转录)。评审原始逐条 transcript 由子代理会话产生、未逐条入库——本清单只转录有出处的内容，缺失处以"汇总级"标注，不虚构细节。

## 已考可 deferred 项

**来自 round-2 评审 (汇总级, `regression_2026-12-07.md` 第 16 行): 10 项 Minor 如实暂缓** — 逐条明细为汇总级记录，原始 transcript 未入库 (DOCUMENTED 汇总 / 细节 UNAVAILABLE-honest)。性质均为此前评审确认的次要打磨项 (对照同批 16 项中已修复的 Critical/Important: 聚合 premature guard、bar 可见性门、对照窗口边界、model_copy 绕过验证器、naive pubDate、空态 freshness chip)。

**来自 2026-12-07 生产轨缺陷收口 (运维轨, 非本分支范围):**
- M-1 证据文件排序键退化为 glob 序 — `artifacts/evidence/ops/2026-12-07_defect_closure/CLOSURE_REPORT.md:50` (OPERATIONAL 轨记录, 生产冻结轨处理)

## 本轮新增 minor (round-3 执行与终审, 均不影响正确性)

| 项 | 描述 | 状态 |
|---|---|---|
| R3-M1 | `evidence.py:43-44` now_fn 分支表达式冗余 (astimezone 分支永不生效) — 行为正确但可读性欠佳 | deferred |
| R3-M3 | `SIM_RECORD_DISCIPLINE` 经 `model_copy`/`model_construct` 可绕过且 evidence 池不重验 SIM_ANALYSIS payload(独立终审 F6;无在库调用方,潜伏;廉价 closure: register_evidence 对 SIM_ANALYSIS 重验) | deferred |
| R3-M4 | `bars_rejected` 仅计数、无逐条审计;dashboard 只显示 admitted KPI(终审 F8;证据五键已含计数) | deferred |
| R3-M5 | llm.analyze 抛异常时预算行残留 RESERVED-未-COMMITTED(按 est_cost 占用)(终审 F11b;analyze.py 无 try/except 回滚) | deferred |
| R3-M6 | 价格路径 SVG 边缘:基线越界被视口裁切而非标注、单点渲染空 svg、长前文挤压后窗(终审 F14) | deferred |
| R3-M7 | `completeness` 不校验 bar interval(5m bar 可充 1m 槽)且"非法交易时段"按结构性非法实现,不含交易日历语义(终审 F12/F13 前半;repo 有 calendar.py 可后续加固) | deferred |
| R3-M9 | POSIX 上 `PRODUCTION_STATE_ROOTS` 为惰性相对路径,entry 平台测试经 OUTSIDE_DEV_TREE 拒绝(终审 F16;Windows 行为正常) | deferred |
| R3-M10 | 计划 Task 2 的 `test_bind_reads_dev_tree_from_nowhere` 未写(源码字符串匹配测试弱而不写,实质由签名+env-var 测试覆盖;裁决已补记台账)(终审 F15a) | resolved-by-ruling |

**终审 (round-3 独立全分支评审) 处置汇总**: 0 Critical;Important ×5 全部本轮 RED→GREEN 修复(F1 槽位级后效覆盖、F2 前导缺口、F3 场景状态隔离、F4 加载期修订校验、F5 对照覆盖分钟诚实化;另按效果升级修复 F13 重复槽位聚合桶);Minor 如上全部台账延期;其余 Declined-to-judge 项见台账 Final Ruling。

## 已修复 (原列本清单, 终审后升级)

| 项 | 描述 | 处置 |
|---|---|---|
| R3-M8 | 聚合桶按成员条数而非去重槽位数判定——重复槽位可伪造"完整"5m 桶(终审 F13,pre-existing) | **已修复**(re-grade 按数据捏造效果升级;`test_duplicate_slot_bucket_not_fabricated` RED→GREEN) |

以上四类均不阻塞合并评审;处置权在签批人。
