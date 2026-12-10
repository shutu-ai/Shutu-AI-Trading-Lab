# FULL_SESSION_COVERAGE_GATE — 2026-12-09 全天覆盖核验（收盘后，真实记录）

- 核验时刻：2026-12-10（收盘 21:00Z 已过 ~10 小时，全部数据已落盘）
- 数据源：`stream/bars/2026-12-09.jsonl`（4,751 行）+ 授权 REST 交叉核对
  （每标的一次全天查询，`scripts/run_session_coverage.py --vendor-cross-check`）
- 汇总文件：`stream/coverage_full_session_2026-12-09.json`（机器可读）

## 会话级三分统计（390 分钟/标的 × 20 标的 = 7,800 symbol-minutes）

| 维度 | symbol-minutes | 占比 |
|---|---|---|
| **实时接收（source=alpaca_iex）** | 4,522 | **57.97%** |
| REST 补采（SPY/QQQ 开盘→恢复窗口，D4 授权） | 197 | 2.53%（合并口径） |
| **合并完整度（实时 ∪ 补采）** | 4,715 | **60.45%** |
| 仍缺失 | 3,085 | 39.55% |
| — 其中 vendor 无成交分钟（该分钟 IEX 无任何成交，任何渠道都不存在该 bar） | **1,437** | |
| — 其中 missed（vendor 有 bar、我们未收到） | **1,648** | |

SPY/QQQ（D2 修复 + D4 补采的核心标的）：
- SPY：实时 289 + 补采 98 = **385/390（98.7%）**，missed 仅 3、vendor 缺 2；
- QQQ：实时 286 + 补采 99 = **383/390（98.2%）**，missed 3、vendor 缺 4；
- 其余 6 根缺失集中在恢复交界分钟（16:05–16:08 前后，进程切换窗口）。

18-ETF（16:20Z 才激活，激活前本就无订阅授权）：
- 实时覆盖率 29%–73%（GLD/TLT/UB 等 IEX 薄活跃标的偏低）；
- missed 71–111/标的 ≈ 其开盘→激活窗口（14:30–16:20），该窗口内
  Batch-2 尚未生效 —— 属**授权生效前的缺失**，不是运行缺陷；
- vendor 无成交集中在 DBC(344)/UUP(301)/XLRE(145) —— IEX 薄成交实况。

## 断供与恢复时间线（来自真实记录）

| 时段 (UTC) | 状态 |
|---|---|
| 14:30–16:08 | D2 静默断供（根因见 D2_ROOT_CAUSE；SPY/QQQ 该窗口 197 分钟由授权 REST 补齐） |
| 16:08–16:20 | SPY/QQQ 实时恢复（修复后重启 1）；18-ETF 尚未激活 |
| 16:20–21:00 | 20 标的全部实时交付（修复链重启 2-4 后稳定；19:35Z 后跨零重连） |
| 21:00 | 收盘；隔夜 EXPECTED_QUIET（进程跨日存活 ✓，12-10 开盘前状态正常） |

## 诚实边界

- **60.45% 合并完整度 ≠ 实时覆盖率（57.97%）≠ 100%** —— 三个数字不
  互相冒充（授权 §9 明令）。
- 运行时自身的收盘 sweep 当时因 `_NoWireBackfill` 鸭子类型缺陷未产出
  summary（2f58af7 修复 + 钉住测试）；本文件的核验独立于该缺陷完成。
  修复后今晚（12-10 收盘）运行时将首次自动写出自身日覆盖汇总。
- 18-ETF 激活前窗口的 1,642 missed 分钟：如需补齐，其 REST 读取在
  Batch-2 签批 scope（start=2026-12-09）内，可另行走 D4 同款授权
  补采流程 —— 本批次不擅自扩大执行，仅登记选项。
- vendor 交叉核对消耗：20 次 REST（授权帽内），结果已持久化。

# FUSED_ANALYSIS_GATE: PASS（真实 DeepSeek 综合，扩池后逐资产输出）

- 2026-12-10T00:39:24Z：显著事件触发（fed_press+gdelt_doc 3 条 licensed
  outcomes）→ `run_unified_synthesis` 真实调用（账本 6 次调用自
  16:00Z，累计费用远低于 $20/1000 次总帽 —— 注意该帽为**总量帽**，
  月帽 UNSET，经核实非月费上限）。
- assessment_latest.json：20 标的逐资产 direction+confidence
  （SPY/QQQ UNCERTAIN 0.2、GLD/UUP/EEM NEUTRAL 0.35 等，差异化输出
  即真实模型证据）；证据稀薄处如实 UNCERTAIN/unknowns —— 无数据
  缺失时伪造完整研判的情况不存在（§7 要求）。
- 综合窗口（17:35/19:35/21:35Z）未触发的原因：fresh licensed 事件为空
  （fed 当日帽耗尽 + gdelt 无新内容 + edgar 未接 fetcher）—— 诚实跳过，
  非故障；事件驱动路径已实证可用。
