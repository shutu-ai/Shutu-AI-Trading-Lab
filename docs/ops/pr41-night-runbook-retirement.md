# PR #41 夜间部署误拦截复盘与临时脚本退役记录

2026-12-24 复核。仅供历史查证，不授权合并或部署。

## 发生了什么

PR #41 合并后的 main 提交为 `17e11d6543cd522152213bc52b2645993cb1eb97`。[ci 推送运行 50400436787](https://github.com/shutu-ai/Shutu-AI-Trading-Lab/actions/runs/50400436787) 的 Ubuntu 和 Windows 作业均成功。临时报告记录了同一提交及 `completed`、`success`，最终却记为 `DEPLOY_BLOCKED`。

未入库的 `night_runbook_tmp.py` 第 107、110 行按大写字面值比较运行状态和结论，漏掉已完成状态，又把成功判为阻塞。这能解释本次脚本停在部署前，不能据此推断后续部署时间。

## 退役决定

停止使用该脚本。它还硬编码 PR #41 并自动合并，只匹配提交前七位，凭锁过期继续，且会整树恢复已跟踪文件。修正大小写仍会留下误选版本、并发切换和丢失本地修改的风险。PR #46 随后归档了报告、计划及事故说明，并加入了 scripts/night_runbook.py。该版本也应退役，禁止作为部署入口。它修正了结论大小写，轮询仍按大写 COMPLETED 判断，且保留了上述四项风险。正式任务和冻结入口未引用它，测试仅导入判定函数。如需保留判定逻辑，限于无副作用的完整 SHA、状态与结论检查。

沿用[冻结流程中的版本复核](../superpowers/plans/2026-12-04-r5-r7-final-release-freeze.md)和[运营核查](verification_2026-12-15.md)。PR 头和合并后的 main 分别核对各自完整 SHA。用 `gh run view <run-id> --json workflowName,event,headBranch,headSha,status,conclusion,jobs` 核对对应工作流、事件、分支和两个必需平台。状态与结论统一转小写后只接受 `completed` 和 `success`。缺项、未完成、取消、失败或版本不一致均停止。CI 通过后仍须独立核实授权、窗口、任务结束回执及无并行变更。

## 12 月 13 日资金链与研究计划归档索引

PR #46 已收编计划并增加状态说明。以下指收编前的本地草案 `2026-12-13-fund-chain-and-research-v2.md` 共 276 行，含 A1 至 D1 共 11 个任务和末尾自查。原文件 SHA-256 为 `fffc732d4f208800bca42e71985364af1fc7d19ee52114bafc45ed6ff707f92d`。后续已有分项记录，保留索引以免重复执行草案中的操作步骤。

- A 的资金链审计见[正式链核查](../research/formal_chain_cash_audit_2026-12-13.md)。
- B 的回放、证据替代和候选权重见[Cash V2 记录](../../artifacts/evidence/ops/2026-12-13_cash_v2_supersession/README.md)。候选权重没有生产晋升效力。
- C 的研究范围见[预注册](../../configs/r7_prereg_v2.yaml)和[研究报告](../../artifacts/evidence/r7/cycle_20261213_v2/research_report.json)。研究结果不授权策略启用。
- D 的当日核查见[12 月 14 日核查包](verification_2026-12-14.md)和[执行记录](../../artifacts/evidence/ops/2026-12-14_trading_day_verification/VERIFICATION_2026-12-14.md)。
