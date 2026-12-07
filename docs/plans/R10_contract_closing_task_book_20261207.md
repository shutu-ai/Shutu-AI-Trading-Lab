# Shutu AI Trading Lab — R10 契约收口及首个业务闭环（任务书存档）

> Provenance: 用户裁决指令原文，接收于 2026-12-07（会话粘贴）。远端 0847761 及 PR #11 已核查。存档逐字保留，仅加本行出处说明。

## 1. 验收裁决

远端0847761及PR #11已核查。

契约基础实现原则通过，允许继续A/B/C/D并行研发。

正式契约门尚未全部关闭。

不重新开展架构设计及开源选型。

## 2. P0最小契约修复

### P0-A：PIT修订关系

修复EventStore.effective_view使用全局superseded_by导致历史事件提前消失的问题。

先筛选asof时刻可见事件，再解析可见修订关系。

增加以下测试：

- 修订前查询返回原始版本。
- 修订生效时返回修订版本。
- 多级修订链按时点正确返回。
- 重新打开事件存储后结果一致。
- 不合法的跨来源、跨事件组修订不得静默覆盖。

### P0-B：授权来源绑定

llm_transmission_verdict必须验证：

- activation.source_id与event.source_id一致。
- event.category处于来源授权范围。
- 来源与内容类别的组合满足运行时scope。
- event声明不能单独产生权限。
- 未授权来源及错误授权对象均fail-closed。

EventStore同样验证来源允许采集及存储的数据类别。

补充反例测试。

实际LLM调用前必须执行上述校验，不能仅将其作为独立测试工具。

### P0-C：状态隔离

复用现有生产路径保护机制。

R10应用入口必须强制研发根目录约束。

验证误配置、路径穿越及Windows目录重定向不能导致生产写入。

现有tmp_path测试保留，但不能作为完整生产隔离证明。

### P1-D：分钟Bar时间语义

在R10数据准入层明确完整Bar、未完成Bar、事件时间、实际可用时间及迟到修订语义。

禁止完整1分钟Bar在对应分钟尚未结束时进入历史分析。

保留冻结的MarketBar基础契约，不修改旧研究身份范围。

## 3. CI及证据

补充上述反例测试。

使用标准受支持Python环境或canonical CI完成全量回归。

本机BLOCKED_ENV不得冒充PASS。

使用独立虚拟环境，不修改系统全局Python。

核对原有M3身份冻结及历史证据未发生变化。

新增测试证据不得污染生产状态。

## 4. A/B/C/D并行推进

不要因等待契约修复或CI而暂停独立模块研发。

A线：alpaca-py锁定版本流封装、分钟线聚合及完整性。

B线：Fed/GDELT/SEC等薄适配器及逐源数据授权准备。

C线：六类分析Schema、综合研判、事件影响及后效跟踪。

D线：Market Intelligence页面、实时行情、事件分析及研究结果展示。

研究线：G0–G4统一实验协议及数据接口。

契约修复通过后统一集成。

## 5. 第一条业务闭环

优先完成：

SPY/QQQ模拟分钟行情
→ Fed模拟或合法冻结事件
→ 结构化AI模拟分析
→ 行情交叉验证
→ 事件后效跟踪
→ 研究证据登记
→ Market Intelligence Dashboard。

必须真正贯通各模块，而非仅生成彼此独立的测试报告。

分析结果包含事实、推断、依据、影响方向、置信度、矛盾证据及未知项。

使用模拟LLM和隔离模拟预算账本。

全链明确标注OFFLINE_SIMULATION，不冒充真实行情、真实LLM调用或前向策略有效性。

## 6. 真实数据授权包

与离线研发并行准备AUTH-A-RT、AUTH-INFO-SOURCES和AUTH-B-SCOPE。

已完成离线验证的业务切片可单独申请真实数据授权，不必等待全部适配器完成。

当前Fed-only保持不变。

R7真实LLM研究暂停维持。

禁止新增未经批准的真实网络访问。

## 7. 生产轨

生产冻结e3cb183保持不变。

12-08 06:30计划运行尚未发生，验收以届时实际运行证据为准。

R10不得触碰生产调度、账户、账本及授权正本。

## 8. 交付要求

下轮提交：

MARKET_EVENT_CONTRACT_GATE
PIT_CONTRACT_GATE
DEV_PRODUCTION_ISOLATION_GATE
OFFLINE_VERTICAL_SLICE_GATE

同时交付首个端到端业务样板、实际Dashboard HTML及截图、各线进度和真实数据审批包。

保留有效架构，及时清理无用中间代码。

避免在基础设施细节上反复迭代，始终推进实际市场分析业务目标。

Holdout=SEALED。
PAPER_WRITE=NOT_AUTHORIZED。
LIVE_TRADING=PROHIBITED。

本任务不授权研发代码合并、生产部署及新增真实外部访问。
