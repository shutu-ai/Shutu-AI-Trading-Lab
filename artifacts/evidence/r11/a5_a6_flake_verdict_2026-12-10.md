# A5: A6 claim-race ubuntu-CI flake — TIMING vs DEFECT verdict (2026-12-10)

- 树：`r10/phase3-real-runtime @ bb17f8d`（工作树 business-mvp-v01）
- 任务：判定 `tests/fault_injection/test_a6_strict_process_proof.py::
  TestA6ConcurrentClaimRace::test_50_rounds_concurrent_claim_race` 在 ubuntu CI
  的偶发失败是 **测试时序问题** 还是 **生产 claim 代码的真实并发缺陷**。
- 结论先行：**TIMING_TEST_BUG**（测试握手对 `multiprocessing.Queue` 传输顺序
  做了生产代码从不保证的假设；生产 claim 机制在所有观测轮次均正确串行化）。

---

## 1. 生产 claim 机制（事实）

`src/trading_lab/oms/journal.py`：

- 连接（:90-96）：`sqlite3.connect(..., isolation_level=None, timeout=10)`
  （busy 等待 10s）+ `PRAGMA journal_mode=WAL` + `synchronous=FULL` +
  `foreign_keys=ON`；每进程一连接，另有进程内 `threading.Lock`
  （`_write_lock`，:88）。
- 事务（`_transaction`，:107-122）：进程内锁 + `BEGIN IMMEDIATE` + COMMIT /
  ROLLBACK（异常必回滚，锁必释放）。
- **claim 本体**（`claim_send_attempt`，:211-256）：单个 BEGIN IMMEDIATE 事务内
  ① SELECT 校验 intent 处于 `SUBMITTING` 且 symbol/side/quantity/environment/
  account 五元绑定精确匹配；② `UPDATE attempts SET state='SEND_CLAIMED'
  WHERE intent_id=? AND state='SUBMITTING' AND fence_epoch=?`；rowcount==0 →
  返回 `None`（败者，绝不重发）。claim 提交先于端口调用。
- 生产调用方（`src/trading_lab/oms/egress.py:100-107`）：`claim_send_attempt`
  **任何异常** → `_refuse("JOURNAL_UNAVAILABLE:...")`；返回 `None` →
  `_refuse("NO_ELIGIBLE_OR_ALREADY_CLAIMED")`。两种情况都 raise
  `EgressRefusalError`，**端口永不调用** —— 全路径 fail-closed。
- 陈旧 claim：claim 一经提交即为 `SEND_CLAIMED` 终态，永不再授予、永不回滚为
  可重发状态（A6-T2 五轮 crash-recovery 回归钉住该性质）。

正确性依据与测试无关地成立：SQLite 的 BEGIN IMMEDIATE 在事务开始即取写锁，
跨进程写串行化由 SQLite 文件锁保证 —— 败者阻塞（busy 最多 10s）后读到已提交
的 `SEND_CLAIMED`，UPDATE 必然 rowcount==0。**双胜不可能；半读不可能
（原子提交）；写锁降级情形（>10s 阻塞）抛 OperationalError，egress 仍拒绝**。

## 2. 测试握手（事实）

`tests/fault_injection/test_a6_strict_process_proof.py`：

- worker（:62-86）：`cmd_queue.get()` → `result_queue.put({"type":"ready"})`
  → `barrier.wait(timeout=30)` → `claim_send_attempt` →
  `result_queue.put({"type":"result"})`。ready 在入 barrier **之前** put。
- 父进程每轮（:143-148）：`readies = [result_queue.get(timeout=30) for _ in
  range(2)]`；`assert all(r["type"]=="ready")`（:144）且两 pid 相异（:146）；
  再 `results = [result_queue.get(timeout=30) for _ in range(2)]`。
- 测试不变量（隐含）：**共享 result_queue 里，第 N 轮的两条 ready 消息先于
  第 N 轮任何 result 消息到达父进程**。

## 3. 失败签名（取证）

**12-10 首跑（commit 3361360，run 48494553677 attempt 1，ubuntu job）** ——
已取回完整日志：

```
tests/fault_injection/test_a6_strict_process_proof.py:144: AssertionError
>   assert all(r["type"] == "ready" for r in readies)
E   assert False
1 failed, 2635 passed, 62 skipped ... in 86.08s
```

要点：
- 失败是 **`assert False`，不是 `queue.Empty` 超时** —— 两次 `get` 都返回了，
  其中一条消息 `type != "ready"`（即 result 被当成 ready 消费）。
- 日志中**无任何子进程 traceback**（无 BrokenBarrierError、无 worker 崩溃）
  —— 纯消息错序，不是进程死亡。
- 此前每一轮都成功消费 2 ready + 2 result（断言全过），故不可能是历史轮残留
  消息；能出现在 ready 窗口内的非 ready 消息只能是**当前轮的 result**。
- windows job 同 attempt：`674 passed` 后被 fail-fast **取消**
  （"The operation was canceled"）—— 并非独立的 windows 失败
  （`CI_REGRESSION_2026-12-10.md:18-21` 的"双 fail"措辞不精确，但 24 行
  如实记录了 rerun --failed 复绿处置）。
- 更早一次：2026-12-04 run 47413016954（docs-only 变更），会话记忆记载同一
  签名（~:144 的 ready 断言失败）；该 run 的 attempt-1 日志 API 已不可取
  （404），以记忆 + 12-10 实测日志为准。

## 4. 交错分析（机制）

断言失败 ⟺ 某条 result 在另一 worker 的 ready **之前**被父进程读到。barrier
保证的是：两个 worker 都已**调用** `put(ready)` 才会放行（worker 程序序
put→wait，:71-72）。它**不**保证该 put 已刷入底层管道 ——
`multiprocessing.Queue.put()` 是**异步**的：对象先交给每进程一个 feeder
线程，由其稍后写管道；feeder 保持**单进程内** FIFO，但**跨进程无序**，且在
CPU 饥饿下刷盘延迟无上界。

失败交错（ubuntu 共享 2-vCPU runner）：

1. 轮 N：W_B 调 `put(ready_N)` —— 滞留 W_B 的 feeder 缓冲（该线程被饿死，
   未刷盘）。
2. W_B 进 `barrier.wait()`。
3. W_A 调 `put(ready_N)` —— feeder 即刻刷盘。
4. W_A 进 barrier → count==2 → **双方放行**。父进程（阻塞在 get）消费
   W_A.ready ✓。
5. W_A 赢得 claim，`put(result_N)` —— W_A 的 feeder 及时刷盘，result_N 入管。
6. 父进程第二条 get（仍在 ready 采集阶段）读到 **W_A 的 result_N** →
   `assert False`。W_B 的 ready 随后刷盘，未被消费。

barrier 同步的是 worker **到达**，不是消息**刷盘**；假同时性（put 调用序）被
feeder 异步性打破。窗口 = 败者 feeder 从 put(ready) 起持续饥饿，直至胜者完成
claim→put(result)→刷盘 —— 共享 runner 上微秒级调度不公平，50 轮 × 多次 CI
跑，偶发命中完全合理。测试对"生产代码从不提供的传输顺序"做了假设 ——
**(a) 的答案：是**，但被违反的顺序属性属于测试载体（harness transport），
不属于 claim 协议。

## 5. 判定：TIMING_TEST_BUG

**(b) 生产 claim 在该交错下是否正确？** 是 —— 该交错只存在于父进程与 worker
之间的 mp.Queue 消息顺序；生产 claim 结果从不经由 mp.Queue 传递。全部观测中：

- 本地 20 连跑（Windows，`-p no:cacheprovider`，exit code 为准 —— 重定向丢失
  pytest 尾行是已知怪癖）：**20/20 exit 0**，即 50 轮 × 20 = **1000 次真实
  跨进程 claim 竞争全部恰好一胜**（`violations==0` 为每轮断言）。
  日志：`artifacts/evidence/r11/a5_repro_run_1..20.log` +
  `a5_repro_summary.txt`。诚实记录：本地**零失败**（flake 未在本地复现 ——
  与饥饿依赖机制一致）。
- 已提交证据 `artifacts/evidence/M2/a6-strict-process-proof/
  barrier_50_rounds.jsonl`（本地复跑重写后已 `git checkout` 还原，
  内容 SUMMARY `violations=0 distinct_winner_pids` 两 pid）。
- 历次全绿 CI 跑同样 50/50 恰好一胜。
- 失败那次 CI 轮次在断言处中止、未及评估 `violations`；即便不设断言，该轮
  两条 result 也会是 (True, False) —— 无任何 claim 逻辑失据的迹象。

无 SPLIT：未发现任何生产侧潜在洞 —— 双胜被 SQLite 写串行化排除；半读被原子
提交排除；journal 异常/None 均被 egress fail-closed（egress.py:104-107）；
claim 永不重授予。唯一可提的观察（非缺陷）：`None` 双义（无匹配 intent vs
已被 claim）损失一点审计区分度，但两种含义都是拒绝发送、fail-closed 方向
一致。

## 6. 建议修复（仅测试侧；生产侧无需改动）

把 :143-148 的**按位置盲取**改为**按类型收集**（最小 diff，保严格性）：

```python
msgs = [result_queue.get(timeout=30) for _ in range(4)]
readys = [m for m in msgs if m["type"] == "ready"]
results = [m for m in msgs if m["type"] == "result"]
assert len(readys) == 2 and len(results) == 2
assert len({r["pid"] for r in readys}) == 2
assert {r["pid"] for r in readys} == {r["pid"] for r in results}
assert {r["round"] for r in readys} == {round_no}          # 可选，钉住同轮
assert {r["round"] for r in results} == {round_no}
```

保留的严格性质：GO 之前两个相异活进程均已就绪；每轮恰好一胜
（`violations==0`）；`timeout=30` 仍将 worker 崩溃暴露为 `queue.Empty`。
去掉的唯一假设：共享队列上的跨进程消息顺序（生产代码本就不提供）。
等价替代方案：每 worker 独立 result 队列（单队列 FIFO 保证单进程内
ready 先于 result）——但按类型收集改动更小。生产侧零改动；此判定**不**降低
任何阈值、**不**削弱任何断言。

## 7. 指令核查（禁止删除/削弱测试或无条件重试）

- `git log --follow` 该测试文件：仅一个提交 5c3c5cb（M2-A6 创建），**从未
  被删除、跳过或削弱**；flake 先后两次发生（12-04、12-10）均原样保留。
- pytest/CI 配置：grep `rerun|retry|rerunfailures|continue-on-error` 于
  `.github/workflows/*.yml`、`pytest.ini`、`pyproject.toml` 等 —— **零命中**，
  无自动重试插件、无无条件重试。
- 12-10 的处置是**一次性** `gh run rerun --failed` 并如实记录
  （`artifacts/evidence/r10/phase3/CI_REGRESSION_2026-12-10.md:23-24`）
  —— 属指令允许的诚实重跑与记录，且**不是修复**；本文件的按类型收集修复
  才是修复，尚待实施。

## 8. 证据清单

| 项 | 位置 |
| --- | --- |
| 生产 claim 机制 | `src/trading_lab/oms/journal.py:90-96,107-122,211-256` |
| egress fail-closed | `src/trading_lab/oms/egress.py:100-107` |
| flaky 测试 | `tests/fault_injection/test_a6_strict_process_proof.py:62-86,143-148` |
| 12-10 失败签名（attempt-1 日志，已全文取回） | run 48494553677 ubuntu job：`:144 AssertionError assert False` |
| 12-04 记忆记载（同签名） | run 47413016954，会话记忆 a6-claim-race-ubuntu-ci-flake |
| 本地 20 连跑（全绿） | `artifacts/evidence/r11/a5_repro_summary.txt`（20/20 exit 0） |
| 50 轮恰好一胜证据 | `artifacts/evidence/M2/a6-strict-process-proof/barrier_50_rounds.jsonl`（已还原） |
| 诚实 rerun 处置记录 | `artifacts/evidence/r10/phase3/CI_REGRESSION_2026-12-10.md` |
