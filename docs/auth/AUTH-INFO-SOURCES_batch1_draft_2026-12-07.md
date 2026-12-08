# AUTH-INFO-SOURCES 批次1草稿 — 逐源数据授权(DRAFT — 未签批)

> Status: **DRAFT — 未签批**。逐源记录(master plan §8.2):访问方式/数据类别/频率/存储/研究使用/保留周期/禁止事项。**无鉴权接口 ≠ 已获访问授权**;所有新增真实访问先取得批准。批次1只含已离线验证的业务切片源,不捆绑无关数据源。

## 源 1: fed_press(美联储新闻稿/RSS)

| 字段 | 值 |
|---|---|
| 访问方式 | HTTPS GET RSS feed(feed URL 与 `apps/info_gateway/fed_releases.py` 一致);浏览器 UA;单次运行 1 次 feed GET + 少量正文页 GET,绝不爬取 |
| 数据类别 | MONETARY, MACRO |
| 频率 | ≥60s 间隔(min_interval_seconds=60);事件驱动,非轮询 |
| 存储 | 允许(storage_allowed=true;公有领域,带时间戳+源URL本地归档) |
| 研究使用 | 允许 |
| LLM 传输 | 允许(PUBLIC_DOMAIN;Fed-only 范围内) |
| 保留周期 | 3650 天 |
| 许可依据 | federalreserve.gov/disclaimer.htm(检索 2026-11-28):"information on Board's website is in the public domain"(印章/logo 除外,从不复制) |
| 禁止事项 | 印章/图像复制;爬虫式抓取;robots.txt 状态:无(404,2026-11-28 验证)——自动化姿态保守 |
| 状态 | **历史上已获批运行**(现役唯一真实源,API_VERIFIED 12-07);本表将其正式登记为逐源记录 |

## 源 2: gdelt_doc(GDELT DOC 2.0 元数据;真实来源身份)

> **身份修订(2026-12-08)**:真实 GDELT DOC 访问以独立身份 `gdelt_doc` 登记,与离线模拟身份 `gdelt_sim` **严格分离**;真实摄取不得使用 `gdelt_sim` 身份,模拟 fixture 不得伪装真实来源。代码层由执行器身份门强制(`SOURCE_IDENTITY_MISMATCH` 即拒)。

| 字段 | 值 |
|---|---|
| 访问方式 | HTTPS GET DOC API(≥5s 节流;共享出口现 429 节流) |
| 数据类别 | INTERNATIONAL |
| 频率 | ≥5s;单次批量查询 |
| 存储 | 待本包签批(PENDING;现 fixture 仅离线模拟,零真实摄取) |
| 研究使用 | 待签批 |
| LLM 传输 | **不允许**(hard-coded False)——须先完成来源许可核查 + AUTH-B-SCOPE 单独扩展;**信息源摄取授权不等于 LLM 传输授权** |
| 保留周期 | 待定(签批时定) |
| 许可依据 | **未完成核查**(GDELT 元数据许可条款需逐条核验;营销描述 ≠ 实测结论) |
| 禁止事项 | 正文抓取进 LLM;EventDate 作为 PIT(DATEADDED 才是锚) |
| 状态 | **PENDING — 未签批,零真实访问** |

## 源 3: edgar(SEC EDGAR)

> **范围修订(2026-12-08)**:正式接入范围限定为**许可明确的公开申报元数据(submissions)与结构化财务事实(company facts)**;`frames` 端点非 PIT 安全,**禁用**。**信息源摄取授权不等于 LLM 传输授权** — 传输仍按源逐项判定。

| 字段 | 值 |
|---|---|
| 访问方式 | HTTPS GET data.sec.gov(efts) submissions/full-text;申报 UA("研究项目名 | 联系邮箱"按 SEC 政策) |
| 数据类别 | CORPORATE, EARNINGS |
| 频率 | ≤10 req/s(SEC 声明上限;自限 5 req/s) |
| 存储 | 允许(美国政府作品;第三方版权内容剥离) |
| 研究使用 | 允许 |
| LLM 传输 | 允许(申报内剥离第三方版权内容后) |
| 保留周期 | 3650 天 |
| 许可依据 | SEC data.gov 开放数据声明(检索待补 URL 与日期——本包签批前补齐) |
| 禁止事项 | frames 端点(非 PIT 安全);acceptanceDateTime 以外的可用性冒充 |
| 状态 | **PENDING_PRECONDITIONS** — 离线适配器已交付(`apps/info_gateway/adapters_r10.py`);真实访问待本包签批 |

## 批次标注与十要素补全(裁决 2026-12-07 §6;草案拟定值,签批时可修改)

**分批**: 源 1 fed_press = **第一批(优先,现役唯一真实源)**;源 2 gdelt_sim 与源 3 edgar(SEC 企业基本面) = **第二批**;BLS/BEA 适配器研发完成后以同格式另立逐源记录(第二批范围)。**第二批不阻塞第一批业务准备**。当前 Fed-only 授权不变;R7 真实 LLM 研究暂停维持。

| 要素 | 值 |
|---|---|
| 主机 | 源1 `www.federalreserve.gov`;源2 `api.gdeltproject.org`(补全);源3 `data.sec.gov`(efts) |
| 接口 | 逐源"访问方式"行已载(RSS/DOC API/EDGAR submissions+full-text) |
| 标的 | 信息源无交易标的;"标的"对应数据类别列(逐源已载) |
| 频率 | 逐源"频率"行已载(fed ≥60s;gdelt ≥5s 节流;edgar ≤5 req/s 自限) |
| 预算 | 全部免费接口($0/月);成本仅本机资源与既有 LLM 预算约束 |
| 存储权限 | 逐源"存储"行已载;研发隔离根 `state_r10_dev` = 研发树内部 **`artifacts/r10_state`**(DevStateRoot 门强制;`C:\shutu\state_r10_dev` 被门以 PRODUCTION_ROOT_FORBIDDEN 拒绝,生产隔离门未放宽 —— 2026-12-08 状态根统一,详见 AUTH-A-RT §2),git 不入库 |
| 保留周期 | 逐源"保留周期"行已载(已批源 3650 天;待批源签批时定) |
| 数据用途 | 逐源"研究使用"行已载;GDELT 元数据进 LLM 另需 AUTH-B-SCOPE |
| 有效期限 | 逐源授权自签批日起 **180 天**,到期未续自动失效(草案拟定值) |
| 停止条件 | (1) robots/ToS 或许可依据变更/失效 → 该源立即停用并记录;(2) 429/403 持续(单日 ≥3 次)→ 暂停并复盘;(3) 签批撤销/到期 → 立即停止;(4) 发现 PIT 冒用(EventDate 当可用时间等)→ 立即停止整改 |
