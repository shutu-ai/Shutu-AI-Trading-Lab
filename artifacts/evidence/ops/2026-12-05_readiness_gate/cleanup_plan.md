# §6 限定清理方案 — 生产退化账本两条 pytest 合成记录（待操作者批准）

**状态：未执行。** 生产账本现为冻结证据原样（sha256 `DB7BB67D…`，3 条目）。
2026-12-04 曾发生一次测试误执行（见 `INCIDENT_20261204_cleanup_execution.md`），
当日已按操作者批准从备份恢复至冻结态；本方案仍待**新的明确批准**后方可执行。

## 1. 清理对象（仅此两条）

| as_of | 身份指纹 | 内容指纹 | 来源证据 |
|---|---|---|---|
| `2024-01-02` | version=null, stream_last_session=null, status=NOT_EVALUABLE | reason=null, evaluated_at=null | pytest-1583/1599 运行写入；见 2026-12-04 README §1 |
| `2024-09-17` | 同上 | reason 内嵌 pytest 临时路径（`Temp\pytest-of-jabin\pytest-1599\...`） | 同上 |

**保留**：`as_of=2026-12-02`（真实生产运行记录，逐字节原样保留）。

## 2. 前置核验（脚本自动执行，任一不满足即停止退出 2）

1. 实时文件 sha256 **==** 冻结证据 `DB7BB67D…`（不一致即停止并报告，§6）。
2. 解析后 3 条目与冻结快照**逐字段深度相等**（身份+内容精确匹配）。
3. as_of 集合恰为 {2024-01-02, 2024-09-17, 2026-12-02}；schema 恰为
   `learning_degradation_daily_v1`。

## 3. 执行方式（原子、可回滚、留痕）

```powershell
# 预演（不写任何东西）：
.venv\Scripts\python.exe scripts\maintenance\cleanup_degradation_pollution_2026_12_05.py

# 操作者批准后执行（批准依据写入批准文件）：
.venv\Scripts\python.exe scripts\maintenance\cleanup_degradation_pollution_2026_12_05.py `
    --execute --approval-note <操作者批准文件路径> --allow-default-target
```

- 重写前后 sha256、unified diff、批准文件原文 → 写入本证据目录
  `cleanup_executed_<时间戳>.json`。
- 重写前自动备份至同目录（`*.pre_cleanup_<时间戳>`；2026-12-04 事故的备份
  已在本目录另存一份）。
- 原子替换（tmp + os.replace），重写后重读+重哈希校验。
- 顶层结构按生产写入方 `update_degradation_daily_state` 的形状重建：
  镜像保留条目（as_of/status/version/reason/stream_source/evaluated_at），
  `updated_at` = 重写时刻。

## 4. 明确不清理（§6 禁止项）

- DeepSeek LLM 费用账本（`state/llm/llm_calls.jsonl`、budget.sqlite3）
- AUTH-A 账本与 day-counter sqlite
- 订单/OMS 账本（daily_r4 exec、journal、fence）
- 任何其它生产记录

## 5. 清理后重新核实

1. `learning_blend.json` / `learning_shadow_summary.json` 中嵌入的
   degradation_daily 快照为历史镜像（生产下次运行自然覆盖——无需手动改）。
2. 退化判定：对 2026-12-02 条目重跑 `run_daily_degradation`（隔离副本）
   → 输出与保留条目一致（EMPTY_SHADOW_STREAM 判定不受影响）。
3. challenger：`C:\shutu\state\learning\challenger.json` 不存在（无前向
   判定记录）——清理不涉及；页面如实显示 NOT_STARTED。

## 6. 回滚

恢复本目录 `degradation_daily.pre_cleanup_20261204T151144Z.json`（冻结态，
sha256 已核）覆盖回 `C:\shutu\state\learning\`（操作者命令）。

## 7. 批准依据（执行前由操作者填写）

> 批准人：＿＿＿＿　日期：＿＿＿＿　依据：本方案 + 2026-12-04 README §1 +
> readiness-gate 指令 §6
