# T0 外部评估报告 — FRED/ALFRED + Fed 新闻稿

> 检索日期: 2026-12-07 · 生成: R10 T0 尽职调查子代理（AI 生成研究笔记，未删改转录）
> 用途: `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` 证据附件

---

# FRED/ALFRED + Fed Press Releases — T0 Due Diligence (R10)

Retrieved 2026-12-07 unless noted. Facts = quoted/documented from cited pages; inferences labeled. Probes run via curl from this machine (UTC labeled); doc research via harness WebFetch/WebSearch (machine-egress confirmed for all three probed hosts).

## 1. Identity & maturity
FRED (Federal Reserve Economic Data, St. Louis Fed) — government-run macro archive; API v1 (series/category/release/source/tag granularity) plus API v2 for bulk release-level retrieval (https://fred.stlouisfed.org/docs/api/fred/, retrieved 2026-12-07). ALFRED = "Archival FRED", "Economic data time travel since 2006"; "allows you to retrieve each economic data release (vintage) that was available on a specific date in history" (https://alfred.stlouisfed.org/, retrieved 2026-12-07). Maturity: production, stable, decades-old. Documented fact.

## 2. Access model
- Key: free, login-gated at fredaccount.stlouisfed.org (an account is required: "you cannot request or view your API keys without first logging in"); 32-char lowercase alphanumeric (https://fred.stlouisfed.org/docs/api/api_key.html, retrieved 2026-12-07). One key per application.
- Base: api.stlouisfed.org/fred/... Endpoints: categories(6), releases(9 incl. release/dates), series(10 incl. observations, vintagedates, search), sources(3), tags(3), + Maps (docs root, above).
- Rate limit (documented): "Up to 120 requests per minute are allowed before being served a 429"; "Not complying with the throttling can result in a temporary block" (https://fred.stlouisfed.org/docs/api/fred/errors.html, retrieved 2026-12-07). No documented daily cap.
- Pagination: observations limit default 100,000 (range 1–100,000), offset default 0, no documented max; vintagedates limit max 10,000 (https://fred.stlouisfed.org/docs/api/fred/series_observations.html; /series_vintagedates.html, retrieved 2026-12-07).

## 3. Data rights & LLM-transmission rights
Documented (https://fred.stlouisfed.org/docs/api/terms_of_use.html and https://fred.stlouisfed.org/legal, retrieved 2026-12-07; changes announced https://fred.stlouisfed.org/news/2024/06/weve-updated-our-terms-of-use-action-requested):
- Split ownership: series "may be owned by third parties and subject to copyright restrictions"; before non-personal use "you must contact the data owner to obtain permission" (the Bank "cannot give you such permission").
- CRITICAL — June 2024 ToU additions: prohibition on use "in connection with the development or training of any software program or system or machine learning", explicitly naming "large language models, deep learning, generative artificial intelligence"; prohibition on "storing, caching, or archiving any portion of FRED® Services" via the API; prohibition on "providing any stored, cached, or archived portion of FRED® Services or FRED® Content to any third party"; prohibition on incorporating FRED Content "in any database, compilation, archive, cache, or other medium"; prohibition on "wholesale downloading".
- Inference (labeled): training ban targets model training, not querying; FRED itself ships an official MCP Connector for LLM use whose stated ban is only storing/caching/archiving — i.e., live retrieval into a prompt appears contemplated. But sending the platform's locally persisted FRED values/text to DeepSeek matches the literal "providing stored... portion... to any third party" clause → requires user sign-off or written FRED consent. This collides with the platform's persist-everything evidence model; treat as a stage-gate item.
- Attribution: documented format "Source: BLS via FRED"; required app notice "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis."
- Fed press releases (separate source): "information on Board's website is in the public domain and may be copied and distributed without permission"; "Please cite to the Board as the source" (https://www.federalreserve.gov/disclaimer.htm, updated 2024-08-02; retrieved 2026-12-07) → LLM-safe under current Fed-releases-only authorization. No scraping/robots clause in the disclaimer; monitoring notice applies.

## 4. PIT/revision semantics (ALFRED vintages, detailed)
Documented (realtime_period, series_observations, series_vintagedates, alfred /help; retrieved 2026-12-07):
- Real-time period = "when facts were true or when information was known until it changed"; closed interval [realtime_start, realtime_end]; sentinels 1776-07-04 / 9999-12-31; **default = today's date for both** (FRED mode = latest vintage only).
- Vintage = snapshot as released; vintagedates returns "the release dates for a series excluding release dates when the data for the series did not change" (e.g., GNPCA: 162 vintages 1958-12-21→2013-07-31).
- Release-date assignment is three-tier: (1) actual source release date; (2) provider-supplied date; (3) fallback = date series first appeared in FRED — tier 3 degrades PIT fidelity for older/ad-hoc series.
- Revised values enter "typically within one business day" of release → FRED available_at is day-granular; **no time-of-day is exposed**. Pair with release calendars (or Fed RSS pubDate, which is exact GMT) for intraday available_at facts.
- output_type: 1=by realtime period, 2=all vintages, 3=new/revised only, 4=initial-release-only. Every observation row carries (date, value, realtime_start, realtime_end) → revision history is first-class.
- Verdict: genuine point-in-time as first published, full revision history, daily granularity. It is the right gold-standard mechanism, but it is NOT intraday PIT and has coverage gaps where "many sources do not maintain previously published estimates" (filled/verified via third-party data services).

## 5. Python integration + effort
- fredapi 0.5.2 (PyPI, released 2024-05-05), Apache-2.0 (GitHub badge; PyPI license field unpopulated), pandas-only dep, status Beta, classifiers stale (≤3.6), 29 open issues, no GitHub Releases tab; full vintage API (get_series_vintage_dates, get_series_all_releases, get_series_as_of_date) (pypi.org/project/fredapi, github.com/mortada/fredapi; retrieved 2026-12-07). Functional but infrequently maintained.
- Thin adapter over existing guarded-GET client: JSON GETs + api_key header/param + 429 backoff + vintage helpers. **Effort: S** (~0.5–1 day incl. tests). Reusing fredapi would also be S; adds a stale Beta dep for little gain.

## 6. Reachability (3 probes, curl, this machine)
1. 2026-12-07T12:03:19Z — https://api.stlouisfed.org/fred/series/observations?series_id=CPIAUCSL&file_type=json (no key) → HTTP 400 in 0.93s, JSON contract: {"error_code":400,"error_message":"Bad Request. Variable api_key is not set. Read https://fred.stlouisfed.org/docs/api/api_key.html ..."} — API host reachable from China machine.
2. 2026-12-07T12:03:22Z — https://www.federalreserve.gov/feeds/press_all.xml → HTTP 200, 14,541 bytes, 0.73s; RSS 2.0, item pubDate "Fri, 4 Dec 2026 21:30:00 GMT" (exact GMT timestamps = ready-made available_at facts).
3. 2026-12-07T12:03:25Z — https://fred.stlouisfed.org/docs/api/fred/ → HTTP 200, 37,190 bytes.
Notes: web_reader MCP channel failed once (network error, BLOCKED on that channel only); harness WebFetch OK except robots.txt and faqs/money_12848.htm returned 404 via that channel — robots.txt status UNVERIFIED, so treat Fed automated-access posture as unknown-beyond-disclaimer.

## 7. Failure modes / gotchas
- Forgetting realtime_start silently returns current-only values (default = today) — classic PIT footgun; encode as mandatory parameter in the adapter.
- CSV output arrives zipped with README; frequency/units aggregation only via xml/json; `value` returned as string ("1065.9") — parse with care.
- 423 "Locked" error code exists besides 400/404/429/500 (errors.html).
- vintagedates omits no-change releases; vintage fallback tier 3 can misdate true publication.
- Third-party-owned series (copyright note in series text) are personal-use-only without owner permission.
- ToU storage/archiving/redistribution clauses (June 2024) vs the platform's local-persistence design — see §3; this is the biggest non-technical risk.
- FOMC: 8 scheduled 2026 meetings; next Dec 8–9 (SEP); minutes 3 weeks after decision (fomccalendars.htm, retrieved 2026-12-07). 14:00 ET statement timing is convention, not stated on that page — verify against first RSS pubDate observation (inference, unverified).

## 8. Alternatives
Original public-domain agency APIs (BEA, Census, Treasury FiscalData; BLS is 403 from this machine per known fact) — cleaner rights, no FRED ToU overlay, but you rebuild vintage stitching. DBnomics (free aggregator with some revision metadata). Paid PIT vendors (Haver etc.). For US macro PIT-as-published, ALFRED remains the best free archive.

## 9. Recommendation
**THIN_ADAPTER** (effort S) — the API is trivial GETs fitting the existing guarded-GET pattern and fredapi adds a stale Beta dependency; BUT gate integration on a user ruling for §3: FRED-derived stored data stays out of third-party LLM prompts (live-query-only interpretation, or written FRED consent), attribution strings baked in, and Fed press releases remain the designated LLM-safe text source.
