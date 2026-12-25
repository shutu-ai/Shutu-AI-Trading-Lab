# PR #41 夜间脚本退役说明

2026-12-25 复核。停止使用临时脚本 `night_runbook_tmp.py` 及 PR #46 收编的 `scripts/night_runbook.py` 作为合并或部署入口。此决定只更新操作指引，脚本仍在仓库中，技术上仍可执行。

[事故记录](../../artifacts/evidence/ops/2026-12-18_night_runbook_false_block/README.md)中的“正式脚本”描述的是当时的归档情况。[运行 50400436787](https://github.com/shutu-ai/Shutu-AI-Trading-Lab/actions/runs/50400436787) 已成功，旧脚本因大小写误判而阻塞。PR #46 修正了结论比较，但轮询仍只识别大写 `COMPLETED`。截至 `a37c0cd`，另有四项风险。

- 仅凭运行锁过期便继续，无法证明写入进程已经退出。
- 整树恢复可能丢弃他人未提交的修改。
- 自动合并目标固定为 PR #41，可能与本次审核目标不符。
- 仅比对提交号前七位，可能误选 CI 运行。

沿用[版本复核流程](../superpowers/plans/2026-12-04-r5-r7-final-release-freeze.md)及[运营裁决](verification_2026-12-15.md)。分别核对 PR 头和合并后 main 的完整 SHA、事件、分支、工作流及两个平台。将状态和结论统一为小写后，仅接受 `completed` 且 `success`。缺项或不匹配时停止。部署前另行核对授权、窗口、任务结束回执和写入进程。文档合并本身不触发部署，核验运行版本时以冻结提交和任务版本锁为准。
