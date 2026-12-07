# T0 外部评估报告 — Alpaca SDK/API（行情 + News）

> 检索日期: 2026-12-07 · 生成: R10 T0 尽职调查子代理（AI 生成研究笔记，未删改转录）
> 用途: `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` 证据附件
> 诚实性: 引用带来源 URL；实证探测标注 UTC 时间戳；[D]=文档实证 [I]=推断 [M]=营销口径。生产采用前对 load-bearing 主张复核。

---

# Alpaca SDK/API T0 Evaluation — R10 (all URLs retrieved 2026-12-07 UTC)

Legend: **[D]** documented at cited source · **[I]** my inference · **[M]** vendor marketing.

## 1. Identity & maturity
- **alpaca-py 0.45.0**, released **2026-11-05** (pypi.org/project/alpaca-py). Prior: 0.44.0 (2026-08-11), 0.43.5 (2026-07-02) → roughly monthly-to-quarterly cadence, last release ~1 month old. Python >=3.10. [D]
- **License: Apache-2.0** (PyPI classifiers + GitHub LICENSE). Vendor-official SDK. [D]
- Health: 1.6k stars / 433 forks / 1,083 commits / 47 open issues (github.com/alpacahq/alpaca-py). Master shows recent reconnect-engine work with dedicated tests (`test_streaming_reconnect_issues.py`, `test_stream_startup.py` — repo tree via gh api). Actively maintained. [D]
- Coverage: REST bars/quotes/trades/news via Stock/Crypto/Option/News historical clients; WebSocket via StockDataStream / CryptoDataStream / OptionDataStream / NewsDataStream (README). [D]

## 2. Access model
- Free **Basic** plan = **IEX-only realtime** (`wss://stream.data.alpaca.markets/v2/iex`); paid **Algo Trader Plus $99/mo** = **SIP** (all US exchanges) (docs.alpaca.markets/us/docs/about-market-data-api, /us/docs/market-data-faq). [D]
- 1-min bars available on both feeds (`feed=iex|sip`); without SIP subscription `end` must be ≥15 min old, else error `subscription does not permit querying recent SIP data` (FAQ). [D]
- WebSocket limits: **Basic 30 symbol subscriptions**, ATP "unlimited"; typically **1 connection** per endpoint (error 406); over-limit subscribe rejected with 405, prior subs unchanged (about-market-data-api, /us/docs/streaming-market-data). [D]
- REST: **200 historical calls/min Basic, 10,000/min ATP** (about-market-data-api). News responses carry X-RateLimit-Limit/Remaining/Reset headers (reference/news-3). [D]
- Crypto streams/historical are not SIP-gated; usable on free tier. [I]

## 3. Data rights & LLM-transmission rights
Alpaca Terms & Conditions (files.alpaca.markets/disclosures/library/TermsAndConditions.pdf, retrieved 2026-12-07; PDF metadata dated 2021-08-31 — **predates the Feb-2022 Benzinga News API**, news falls under "Third Party Content"; no news-specific terms surfaced in current docs):
> "Content is provided exclusively for personal and noncommercial access and use. No part of the Service or Content may be copied, reproduced, republished, uploaded, posted, publicly displayed, encoded, translated, transmitted or distributed in any way (including 'mirroring') **to any other computer, server, web site or other medium** for publication or distribution or for any commercial enterprise, without Alpaca's express prior written consent."

> "you agree to use the Services and Content solely for your own personal and non-commercial purposes"; making Content available to others via a "User Application" requires **30 days advance written notice**.

- No AI/LLM clause found anywhere [D]. Sending stored news verbatim to DeepSeek is literally "transmitted … to another computer/server" — strict reading prohibits without consent; personal non-commercial internal processing is a gray zone [I]. **Verdict: UNVERIFIED — do not ship a news→third-party-LLM pipeline without written consent or a confirmed license.**
- News specifics: `GET /v1beta1/news`, limit 1–50/page, `page_token` pagination, `content` "may be empty" (many items URL-only), fields incl. source/author/symbols/images (reference/news-3). Volume 130–160 articles + 600–900 headlines/day is **[M]** (Alpaca blog/Benzinga pages).

## 4. History depth & PIT/revision semantics
- Depth: **"Since 2016"** on BOTH Basic and ATP (about-market-data-api). Free tier: 1-min bars from IEX only in realtime; historical SIP allowed except latest 15 min (FAQ). [D]
- Pagination: bars `limit` 1–**10,000** (total across symbols), `next_page_token` → `page_token` loop (reference/stockbars; corroborated by alpaca-py issue #503). [D]
- PIT: latest endpoints return data "as it was received at the time", "never manipulated"; bar timestamp = **left edge**, SIP trade timestamp truncated to minute; no `adjustment` on latest (exists on historical); symbol renames bridged by `asof` (available the day after rename); WS has `corrections`/`cancelErrors` channels (FAQ, streaming docs). [D]
- No documented `available_at`/revision field → derive available_at at ingestion time. [I]

## 5. Python integration shape
- alpaca-py **already implements**: auto-reconnect; exponential backoff with equal jitter, **min 1.0s / max 30.0s** (`_reconnect_min_backoff/_reconnect_max_backoff`, `reconnect_delay()` in `alpaca/common/utils.py`), retry counter resets on received data; transport keepalive **`ping_interval=10, ping_timeout=180`** (websockets lib); optional `data_timeout` app-level staleness reconnect (default off); **full subscription message re-sent after every reconnect** (`alpaca/data/live/websocket.py` @ master, retrieved 2026-12-07). [D code]
- Given our rules require owning reconnect/backoff/heartbeat anyway: reuse alpaca-py REST clients + pydantic models + pagination, wrap or subclass the stream loop in our own harness. Effort **S–M**.

## 6. Reachability from this machine
- `GET https://data.alpaca.markets/v2/stocks/bars?symbols=AAPL…` → **HTTP 401** (expected, unauthenticated), 2.21 s @ **2026-12-07T12:17:15Z**.
- `GET https://data.alpaca.markets/v1beta1/news?symbols=AAPL&limit=2` → **HTTP 401**, 0.57 s @ **12:17:17Z**.
- API host reachable from this (China-local) machine; WebSocket endpoint not probed. Auth: REST headers `APCA-API-KEY-ID` / `APCA-API-SECRET-KEY`; WS auth message `{"action":"auth","key":…,"secret":…}` within 10 s (streaming docs). Key creation remains our separate approval step — no signup performed. [D]

## 7. Failure modes / gotchas
- **406** connection-limit: 1 connection typical; sharing keys across processes breaks streams [D]. **407 slow client**: disconnect may arrive undelivered → need our own heartbeat/staleness monitor; server publishes no documented ping, SDK keepalive is client-initiated [D/I].
- News items frequently have empty `content` (URL-only) [D]; some plans 403 "Subscription does not permit querying news" (community forum) [D community].
- Free-tier SIP recency error (§2); OTC symbols need broker-partner `feed=otc` [D].
- Several older docs URLs now 404 (docs reorganized under `/us/`) — cite-time slugs may rot [D observation].
- Historic pitfall in SDK <current master: reconnect engine was reworked recently; pin a version and regression-test our stream harness against it [I].

## 8. Alternatives
- **Polygon.io** (rebranded "Massive", massive.com): free tier ~5 req/min, EOD + ~2y history; 15-min delayed/intraday needs paid (comparison-site figures, 2026) — weaker free intraday than Alpaca.
- **Databento**: no free tier — $125 one-time credit (expires 6 mo), institutional tick-level PAYG; overkill for 1-min research start.

## 9. Recommendation
**REUSE_AS_SDK** — alpaca-py for REST + typed models (Apache-2.0, healthy cadence, pagination/PIT semantics documented), with a thin owned streaming wrapper for reconnect/backoff/heartbeat to satisfy our single-implementation rule; **effort S–M**; keep news→DeepSeek transmission **UNVERIFIED** pending written vendor consent.
