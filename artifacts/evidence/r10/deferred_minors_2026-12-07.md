# R10 延期 minor 清单 (2026-12-07)

裁决 §2: "其余已登记 minor 问题可以延期，不再扩大整改范围。"

## 来源与诚实性说明

round-2 独立全分支评审共 16 项发现: 1 Critical + 5 Important 已在评审修复轮 RED→GREEN 修复 (commit `cda7df6`)；**10 项 Minor 如实暂缓**。暂缓明细的可考记录来源: `regression_2026-12-07.md` (汇总级转录)。评审原始逐条 transcript 由子代理会话产生、未逐条入库——本清单只转录有出处的内容，缺失处以"汇总级"标注，不虚构细节。

## 已考可 deferred 项

**来自 round-2 评审 (汇总级, `regression_2026-12-07.md` 第 16 行): 10 项 Minor 如实暂缓** — 逐条明细为汇总级记录，原始 transcript 未入库 (DOCUMENTED 汇总 / 细节 UNAVAILABLE-honest)。性质均为此前评审确认的次要打磨项 (对照同批 16 项中已修复的 Critical/Important: 聚合 premature guard、bar 可见性门、对照窗口边界、model_copy 绕过验证器、naive pubDate、空态 freshness chip)。

**来自 2026-12-07 生产轨缺陷收口 (运维轨, 非本分支范围):**
- M-1 证据文件排序键退化为 glob 序 — `artifacts/evidence/ops/2026-12-07_defect_closure/CLOSURE_REPORT.md:50` (OPERATIONAL 轨记录, 生产冻结轨处理)

## 本轮新增 minor (round-3 执行中登记, 均不影响正确性)

| 项 | 描述 | 状态 |
|---|---|---|
| R3-M1 | `evidence.py:43-44` now_fn 分支表达式冗余 (astimezone 分支永不生效) — 行为正确但可读性欠佳 | deferred |
| R3-M2 | dashboard `_price_chart_svg` 对基线越出 [lo,hi] 数据范围时基线线会越界绘制 — 当前 fixture 数据保证在界内 | deferred |

以上四类均不阻塞合并评审;处置权在签批人。
