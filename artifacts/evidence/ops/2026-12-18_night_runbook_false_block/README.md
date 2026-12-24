# 2026-12-18 夜间 runbook 误报 DEPLOY_BLOCKED（授权重冻结延迟四天）

状态：`DOCUMENTED`（全部结论附可点开的文件/字段级证据；账本数字另见 E4 日报）。

## 事件时间线（来源：本目录 `night_runbook_report.json`，sha256 `e832d9e294e5b2608219f923f6fff24018733490335570b1b5eac07106f82411`）

| UTC | 步骤 | 结果 |
|---|---|---|
| 12-18 22:06 | `lock_stale_proceed` | 夜窗 + 生产锁陈旧（age 2188s），开始回归 |
| 12-18 22:19 | `pytest` | 本地全量回归 exit 0（全绿） |
| 12-18 22:19 | `pr_state` | PR#41 OPEN / MERGEABLE / rollup `["SUCCESS","SUCCESS"]` |
| 12-18 22:19 | `merge` | PR#41 自动合并成功（授权：12-16 裁决常设） |
| 12-18 22:19 | `main_head` | `17e11d6543cd522152213bc52b2645993cb1eb97` |
| 12-18 23:20 | `main_ci` | run 50400436787 @ `17e11d6`，`conclusion: "success"`，COMPLETED |
| 12-18 23:20 | **`DEPLOY_BLOCKED`** | **误报**——重冻结被跳过 |

## 根因

前置脚本以字面量大写判定主 CI 闸门：

```python
if not final or final.get("conclusion") != "SUCCESS":   # night_runbook_tmp.py:110
```

而 `gh run list --json conclusion` 返回**小写** `"success"`（GitHub workflow run 结论），比较恒假 → 每次都进入 `DEPLOY_BLOCKED` 分支。同一报告内 `main_ci.conclusion == "success"` 与紧随的 `DEPLOY_BLOCKED` 并存即自证。PR rollup 站位（`gh pr view` 的 check-run 结论为大写 `"SUCCESS"`）恰好未被击中，故合并闸门正常放行。

## 影响轨迹（生产侧实测，来源 `C:/shutu/runs/production/evidence/acceptance_evidence_*.json` 的 `production_git_sha` 字段）

| 会话（UTC） | 生产 sha | 含义 |
|---|---|---|
| 12-18 21:30 → 12-22 04:30 | `336f761` | PR#40 —— PR#41 的资金闸门（A2 预算封顶买腿 / A3 透支闸门）**未在生产生效** |
| 12-23 21:30 | `62bd3fa` | PR#42（含 PR#41 全部内容）—— 闸门自此生效 |
| 12-24 04:30 | `0c0db4d` | PR#43（2027 日历滚动） |

## 损害评估

12-18 → 12-22 期间七账户**无成交**（B1 现金 105.95 自 12-13 起纹丝未动，E4 日报 12-15～12-22 可核），无跳空/缩量/透支场景被触发 → 闸门缺位未造成实际账本损害。判定：`NO_HARM_OBSERVED`（观察性结论，非"不可能受害"证明）。

## 修复与处置

- 修复：`scripts/night_runbook.py`（`ci_success` 大小写不敏感；缺失/待定结论 fail-closed；过程体收进 `main()` 以可导入）+ `tests/realops/test_night_runbook.py`（5 用例，含 12-18 实际触发形态 `"success"`）。
- 处置：本目录收编当时报告原样副本；仓库根目录的临时脚本 `night_runbook_tmp.py` 与报告已删除，由正式脚本取代。
