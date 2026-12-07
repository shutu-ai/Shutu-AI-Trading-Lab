# AUTH-B-SCOPE 最小扩展草稿 — GDELT 元数据进 LLM(DRAFT — 未签批)

> Status: **DRAFT — 未签批**。现状 Fed-only 维持(rider 选项 B:暂停维持、历史证据保留)。本包是 **最小扩展方案**:GDELT DOC 元数据(仅元数据)进入 LLM 传输范围。Alpaca News 正文、FRED 数据**不在扩展路线内**(master plan §8.3)。

## 1. 扩展对象

- 新增 attested `(source_id, category)` pair: `("gdelt_sim", "INTERNATIONAL")` 进入运行时 scope(现 `SLICE_SCOPE` 仅含 fed_press 两对)。
- 机制面已就绪:scope 为 pair 集合(P0-B),`llm_transmission_verdict` 双门校验 + EventStore 逐类别授权在环;未授权事件在真实运行中被拒(geo-0001 TRANSMISSION_REFUSED,dashboard 可见)。

## 2. 签批前置条件(缺一不可)

1. **来源许可核查完成**:GDELT DOC 元数据的许可条款逐条核验并记录来源 URL + 检索日期(营销描述 ≠ 实测结论)。
2. **AUTH-INFO-SOURCES 中 gdelt_sim 记录签批**(存储/研究使用先获授权)。
3. attested provider_activation 文档提交(本包转正式)。

## 3. 传输内容边界(签批后仍适用)

- 仅 DOC API 元数据字段(DATEADDED/组织/地点/语气分等);**正文永不抓取、永不进 LLM**。
- Machine-coded 事件的 occurred_at 保持 UNKNOWN(不冒充已知发生时间)。
- 每次 LLM 调用前运行时校验(P0-B 已实现);来源侧声明只是必要条件。

## 4. 回滚

- scope 移除该 pair 即回滚(运行时即时生效,历史证据保留);无需代码变更以外操作。

## 5. 当前状态

**PENDING — 未签批,零真实 GDELT 访问,零 GDELT 内容进 LLM。**
