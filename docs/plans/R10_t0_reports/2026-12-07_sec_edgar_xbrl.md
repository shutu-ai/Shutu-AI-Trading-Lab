# T0 外部评估报告 — SEC EDGAR & XBRL 工具

> 检索日期: 2026-12-07 · 生成: R10 T0 尽职调查子代理（AI 生成研究笔记，未删改转录）
> 用途: `docs/plans/R10-realtime-market-intelligence-master-plan-20261207.md` 证据附件

---

# T0 Due Diligence — SEC EDGAR APIs & XBRL Tools (R10, evaluated 2026-12-07)

Labels: VERIFIED_TODAY (live probe/fetch), DOCUMENTED (stable published source, URL given), INFERRED.

## 1. Identity & maturity
Source is the SEC itself (primary regulator, not vendor). Surfaces: (i) `data.sec.gov/submissions/CIK{10}.json` filing index; (ii) XBRL facts API `companyfacts`/`companyconcept`; (iii) `frames` cross-sections; (iv) EFTS full-text search `efts.sec.gov`; plus www.sec.gov archives, per-company atom RSS, daily-index bulk, `company_tickers.json` (DOCUMENTED: https://www.sec.gov/os/accessing-edgar-data — live fetch 403 today, see §6).
Tools: **edgartools** PyPI 6.5.0, MIT, requires Python >=3.11 (VERIFIED_TODAY, pypi.org/pypi/edgartools/json); repo 2.9k stars, 4,831 commits, actively maintained (VERIFIED_TODAY, github.com/dgunning/edgartools). **secedgar** 0.6.0, 2025-05-09, Apache-2.0 — filing downloader, no XBRL facts (VERIFIED_TODAY). **"sec-edgar"** 0.0.2, 2019-07-30 — dead. **"xbrl"** (taxdragon) 0.0.1, 2019-11-05, MIT — dormant. **arelle-release** 2.48.0, Apache-2.0, >=3.11 — reference XBRL processor, active; overkill for this scope.

## 2. Access model
No auth/API key. Fair-access policy (DOCUMENTED at URL above; 10-req/s figure corroborated today via edgartools README): declared User-Agent "Company Name AdminContact@email"; ≤10 requests/second; bulk retrieval off-peak (6 p.m.–6 a.m. ET weekdays; weekends/holidays OK); robots.txt rules apply.

## 3. Data rights & LLM-transmission
US federal government works are not copyrighted (17 U.S.C. §105); SEC's Privacy and Security Notice states SEC-created material is public domain (DOCUMENTED: https://www.sec.gov/privacy; page not re-fetched today — probe budget). Caveat: filings embed third-party content (licensed images, reprints) that can carry copyright → strip media before redistribution. LLM transmission: no SEC-side license restriction on sending filing text to third-party LLM APIs; the UA/rate rules govern retrieval, not use (INFERRED, standard reading); binding constraints remain our LLM budget + LLM vendor's own terms.

## 4. PIT / revision semantics
- `submissions` exposes `acceptanceDateTime` per filing = the moment EDGAR accepted → public. Accepted 06:00–17:30 ET posts same day; later → next business day (DOCUMENTED). Use acceptanceDateTime, not `filingDate`, as `available_at`.
- companyconcept facts carry `{end, val, accn, fy, fp, form, filed, frame}` (VERIFIED_TODAY on Apple Assets): same period-end appears under both 10-Q and 10-K accessions, and 10-K/A amendment entries coexist → the facts API is bitemporal at accession grain. As-of query = latest `filed` ≤ t, keyed by `accn`. Instants (no `start`) vs durations (`start`+`end`) distinguishable; frame suffix `I` marks instants (e.g. "CY2026Q3I", VERIFIED_TODAY).
- Amendments (10-K/A, 8-K/A) = new accession, same reportDate, later acceptanceDateTime → revision events.
- `frames` returns only latest recomputed values → NOT PIT-safe; persist raw JSON snapshots in an append-only store (matches repo's retro-mark/next-open memory).
- EFTS hits already carry `adsh`, `file_date`, `items`, `file_type` ("EX-99") (VERIFIED_TODAY) — revision-safe event discovery without extra fetches.

## 5. Python integration shape + effort
- **Route A, thin adapter** (requests + json): `company_tickers.json` (identity map) → `submissions/{CIK}.json` (event stream) → `companyconcept`/`companyfacts` (facts) → EFTS (discovery, incl. EX-99 press releases) → Archives `index.json` (exhibit enumeration only when needed). Dedup: accession number (+ `accn:filename` document-level key = EFTS `_id`) + sha256 content hash. Effort **S** (facts backbone) / **M** (full event pipeline with PIT store, ticker-map refresh, dedup).
- **Route B, edgartools SDK**: effort **M**; MIT, pure Python, Windows/3.11 OK; risks: v6-line API churn, hides acceptance-level semantics, and keeping it alongside our own store duplicates the one-formal-implementation rule.
- **Route C, arelle/xbrl instance parsing**: effort **L**; unnecessary — the facts API removes the need for an XBRL parser for P1.

## 6. Reachability (exactly 3 unauthenticated GETs; declared research UA; no crawl)
1. `https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Assets.json` — HTTP 200, 20,242 B, 0.73s, 2026-12-07T12:04:37Z (VERIFIED_TODAY).
2. `https://efts.sec.gov/LATEST/search-index?q=%22results+of+operations%22&dateRange=custom&startdt=2026-12-01&enddt=2026-12-07&forms=8-K` — HTTP 200, 61,725 B, 1.28s, 2026-12-07T12:04:41Z; 272 hits incl. an Accenture 8-K EX-99 filed same day (VERIFIED_TODAY).
3. `https://www.sec.gov/os/accessing-edgar-data` — HTTP 403 body "SEC.gov | Request Rate Threshold Exceeded", 1,925 B, 0.53s, 2026-12-07T12:05:38Z (VERIFIED_TODAY).
China egress was NOT blocked today; API latencies <1.5s.

## 7. Failure modes / gotchas
- The 403 rate-page (no Retry-After) fired on a single trivial GET → likely shared-egress IP reputation; production client must send the declared contact UA, cap ≤10 req/s, use backoff+jitter, and cache aggressively (companyfacts is MBs per CIK).
- Same fact value under multiple forms + amended values coexisting (VERIFIED_TODAY) → dedup/authority rules required; never treat "latest frame" as truth.
- 17:30 ET acceptance cutoff shifts late earnings 8-Ks to next day — event timestamping must use acceptanceDateTime.
- companyfacts contains only XBRL-tagged facts (~2009/2011+); earlier data absent (DOCUMENTED/INFERRED).
- Ticker↔CIK not 1:1 over time; `company_tickers.json` (~1.3 MB) is current-only → snapshot and version it.
- EFTS covers 2001+; result sets >10k hits not paginated (DOCUMENTED).
- 8-K `items` sometimes blank or "2.02;" variants → normalize.
- PyPI name trap: dead "sec-edgar" vs maintained "secedgar".

## 8. Alternatives (why not for P1)
sec-api.io / Financial Modeling Prep / AlphaVantage / SimFin — re-vend the same public EDGAR facts with added license cost and opaque vendor PIT policies; Capital IQ / FactSet / Bloomberg — add estimates and restated PIT depth, out of scope for P1 filing-event needs.

## 9. Recommendation
**THIN_ADAPTER** — build Route A over submissions + companyconcept/companyfacts + EFTS + company_tickers.json with append-only raw snapshots and accession-grain PIT; keep edgartools as a code reference, not a runtime dependency. Rationale: a zero-auth, public-domain primary source verified reachable today, whose facts are already bitemporal at accession grain — an SDK adds dependency and API-churn risk without adding rights or PIT control. Effort: M full pipeline, S if facts-only.
