# A4 — BEA UserID/API-key credential-exposure scan (2026-12-10)

> Incident framing: a past BEA API raw probe echoed the UserID (the BEA
> API key — a 36-char GUID, value prefix `24D`, never spelled out beyond
> 3 chars anywhere in this report). Prior acknowledgment:
> `artifacts/evidence/r10/phase3/CI_REGRESSION_2026-12-10.md:44`
> ("BEA key 建议轮换：一次 raw 响应 dump 曾短暂回显 UserID 于会话日志").
>
> Scan performed by a read-only security subagent on worktree
> `business-mvp-v01`, branch `r10/phase3-real-runtime`. Redaction rule:
> key material quoted only as the 3-char prefix `24D`; no key value was
> transmitted anywhere; nothing was rotated (operator-only action).

## 1. Scope and method

| Surface | Method | Result |
|---|---|---|
| Git history, all refs | `git log --all -S` for 3 key fragments (`24D6B294`-form, mid-fragment `EFD8-4656`-form, tail `76DEF4206400`-form) | 0 commits |
| Entire git object DB, incl. dangling/unreachable objects (shared across all worktrees) | `git cat-file --batch-all-objects --unordered --batch` piped to a count-only grep | 0 objects |
| Working tree (tracked + untracked + gitignored, incl. `artifacts/`, `logs`, JSON, `.pyc`) | ripgrep for the value prefix, the variable names (`BEA_API_KEY`/`BEA_USER_ID`/…), `UserID` case-insensitive, `UserID[=:]<value>` dump forms | 0 value hits; name-only hits as designed |
| Committed evidence files | same greps + manual read of every match | no captured request dump with real values |
| Claude session transcripts (`C:\Users\jabin\.claude\projects\…`) | count-only + context-window greps (context printed ≤3 value chars) | **2 files contain the value — §2** |
| Shell history (PSReadLine `ConsoleHost_history.txt`, `.bash_history`, `.claude/history.jsonl`, `.claude/shell-snapshots/`) | count-only grep | 0 hits |
| Other local spill spots (`.claude/todos/`) | absence + grep | clean |

False positives ruled out: `artifacts/evidence/M3.5/replay-state/journal.jsonl:96-97`
matches are `efd849` inside hex hashes (not the key's `EFD8-…` dash form);
base64 blobs containing `…N24D…`; `docs/plans/R10_t0_reports/2026-12-07_bls_bea.md:18`
documents only the API contract ("36-char UserID emailed").

## 2. Findings

| # | Location | Exposure type | Risk |
|---|---|---|---|
| F1 | `C:\Users\jabin\.claude\projects\C--dev-projects-Shutu-AI-Trading-Lab--claude-worktrees-business-mvp-v01\4a82f8ed-7323-4674-9f8e-eddadaa4a845.jsonl` (2 transcript lines) | **Full key value in a session transcript**: a raw BEA response dump whose `Request.RequestParam[].ParameterValue` (USERID) echoes the key, plus prose quoting that dump. BEA returns the caller's UserID inside every response's `Request` node — the runtime parser suppresses it (`apps/info_gateway/bea_fetcher.py:43-62`), but a raw probe/dump surfaced it into the session. The session payload was transmitted to the model API, i.e. the value left the machine boundary. | **HIGH** (rotate now; impact bounded — see §5) |
| F2 | `…\5226f090-c678-4c1c-9ffd-f6662c33efb6\subagents\agent-aedebcaaa54feb92e.jsonl` (17 hits, all self-referential) | Scan-session fragments only: this A4 scan's own search patterns, counts and one context view (≤13 value chars) written into the current session transcript during the scan. No new exposure class; folds into the same purge step. | LOW |
| F3 | `apps/info_gateway/real_http.py:77` — `URL_NOT_HTTPS: {url[:48]}` | **Code echo risk (latent)**: 48 chars into a keyed BEA URL = `https://apps.bea.gov/api/data?UserID=` + **11 key chars** into the exception message → logs. Not triggered in normal operation (BEA URLs are always HTTPS) but any misuse fires it. | MED |
| F4 | `apps/info_gateway/real_http.py:121-125` — `SOURCE_AUTH_INTERFACE_MISMATCH: URL {host}/{path[:32]}` | **Code echo risk (latent)**: `path[:32]` = `/api/data?UserID=` + **15 key chars**. Fires only on host/prefix mismatch (wired fetchers bind canonically), but a future mis-binding dumps partial key into the exception/log. | MED |
| F5 | `scripts/probe_bea_api.py:80` — `"refused": str(exc)[:200]` | **Code echo risk**: exception text is passed through to stdout unsanitized; combined with F3/F4 a gate `ValueError` would carry partial key into probe output (which operators paste into sessions — the F1 pattern). Also `scripts/probe_bea_api.py:39-42` materializes the keyed URL (`UserID=key` in query — required by the BEA contract; the report dict itself never prints it today). | MED |
| F6 | `apps/info_gateway/bea_fetcher.py:162-179` — keyed URL built once at construction, held in the closure | **Code echo risk (latent)**: safe today (never logged; doc `source_url` at line 202 is query-free by construction), but any future debug log of `url` leaks the whole key in one line. | LOW-MED |
| F7 | `artifacts/evidence/r10/phase3/P1_GATES_2026-12-09.md:43` | Honesty discrepancy, not an exposure: claims "值从未被输出/记录/提交" ("never output/recorded/committed") — the "never recorded" part is contradicted by F1 (recorded in a session log). Commit itself contains no value. | LOW (fix the claim) |
| F8 | Git (all refs + all objects), working tree, committed evidence | **none-found** — no key value anywhere in the repository. | none-found |
| F9 | `artifacts/evidence/ops/2026-12-05_readiness_gate/task_definition_before_disable.xml:15` and `task_definition_before_freeze_deployment.xml:8` | Adjacent, out of BEA scope: raw Windows Task Scheduler user SIDs committed while the third file in the same dir is `.sanitized`. No BEA material; flagging for hygiene follow-up. | LOW (separate item) |

Note on the protocol itself: the BEA API contract puts `UserID` in the
**query string** (no header/body auth option — DOCUMENTED,
`docs/plans/R10_t0_reports/2026-12-07_bls_bea.md:14,18`). Keyed URLs on
the wire are therefore unavoidable; the control is redaction at every
logging/exception boundary, which is what F3–F6 harden.

## 3. Exact sanitization fixes (code level)

1. **`apps/info_gateway/real_http.py` `HttpGate.check` (line 77)** — never
   quote the query of a foreign URL:
   ```python
   raise ValueError(
       f"URL_NOT_HTTPS: {url.split('?', 1)[0][:48]} — real fetches are HTTPS-only")
   ```
2. **`apps/info_gateway/real_http.py` `_fetch_guarded` (lines 121-125)** —
   strip the query before slicing:
   ```python
   bare_path = path.split("?", 1)[0]
   f"... URL {host}/{bare_path[:32]} outside the record's bound interface ..."
   ```
3. **`scripts/probe_bea_api.py` (line 80)** — redact before capture:
   ```python
   report[label] = {"table": table,
                    "refused": str(exc).replace(key, "[REDACTED]")[:200]}
   ```
   (`key` is already in scope in `_get`; alternatively
   `re.sub(r"UserID=[^&\\s]+", "UserID=[REDACTED]", str(exc))`.)
4. **`apps/info_gateway/bea_fetcher.py` (defense in depth, lines 169-179)** —
   either keep `params` separate and `urlencode` at wire time inside
   `fetch()`, or add a `key`-stripping helper used by any future logging;
   minimum bar: the new regression test (§6) pins the invariant.
5. **Discipline (process)**: never paste raw BEA response dumps or keyed
   URLs into agent sessions; if a dump is needed, pre-strip the
   `Request.RequestParam` node (one `jq/sed` pass) — this was the F1
   root cause.

## 4. Rotation runbook — OPERATOR-ONLY (do not delegate to any agent)

Priority: HIGH but not an emergency. The key's only powers are
public-domain US macro statistics with hard caps (100 req/min, 100 MB/min,
30 errors/min → 1 h lockout — DOCUMENTED, T0 report §2). Worst case of
misuse is rate-limit burning / ToS strike against the operator's email
identity; no financial or private-data risk.

1. **Register a NEW key** at `https://apps.bea.gov/API/signup/`
   (name + email + ToS click; the 36-char UserID arrives by email —
   DOCUMENTED). Optionally use a dedicated email alias to decouple
   future rotations.
2. **Verify the new key manually** (outside any agent session):
   ```powershell
   curl.exe -s -o NUL -w "%{http_code}" "https://apps.bea.gov/api/data?UserID=<NEW_KEY>&method=getDatasetList&ResultFormat=JSON"
   ```
   Expect `200`. Do not paste the response into a chat.
3. **Update the secret file** `C:\shutu\secrets\bea.env.ps1` — replace the
   `$env:BEA_API_KEY` value with the new UserID. Keep the variable name
   (all code is value-blind; nothing else changes). Preserve the file's
   existing encoding convention (BOM-less UTF-8).
4. **Restart everything that read the old key at process start**:
   - the R10 realtime runtime process (the BEA fetcher builds the keyed
     URL at **construction** — `bea_fetcher.py:162-179` — so the old URL
     is held in memory until restart);
   - the ShutuDailyRun scheduled task / cockpit `refresh.ps1` cycle;
   - any open shells that dot-sourced `bea.env.ps1` (close and reopen).
5. **Old-key retirement**: BEA exposes **no documented self-service
   revoke endpoint** (UNVERIFIED whether email support can deactivate;
   the DOCUMENTED channel is the signup/contact page at
   `https://apps.bea.gov/API/`). Minimum acceptable: stop using the old
   key everywhere (verified — only `bea.env.ps1` carries it). Belt-and-braces:
   request deactivation of the old UserID via BEA API support, citing a
   credential-hygiene rotation.
6. **Transcript hygiene** (after steps 1-4 make the old value dead):
   delete or redact `4a82f8ed-7323-4674-9f8e-eddadaa4a845.jsonl` and the
   `5226f090-…/subagents/agent-aedebcaaa54feb92e.jsonl` session (F1/F2).
   Never edit transcripts of live sessions.
7. **Record**: append one evidence line (date + "rotated per A4 runbook")
   to the r11 evidence dir. No key material, not even a prefix, in the
   rotation record.

## 5. Recommendation — regression test (RED first: fails against current F3/F4)

**Primary home: `tests/security/test_secret_scan.py`** (existing layout:
tree-wide secret guard + `scripts/scan_secrets.py` pattern table at
lines 20-38). Add a `bea_userid` pattern to `_PATTERNS`:

```python
("bea_userid_echo",
 re.compile(r"(?i)\bUserID[=:]\s*[\"']?[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-"
            r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b"),
 0),
```

(BEA UserIDs are 36-char GUIDs — DOCUMENTED, T0 report §2. Decoy in the
test built by runtime concatenation, per that file's no-literal rule;
`TestTrackedTree::test_repo_has_no_secrets` then guards the whole tracked
tree automatically, including future probe evidence.)

**Secondary home: `tests/r10_sources/test_bea_fetcher.py`** — add
`test_no_credential_material_in_rows_or_errors`:
- rows parsed from the existing `_doc()` fixture (whose `Request` node
  carries `ECHOED-KEY`) must not contain the value:
  `assert "ECHOED-KEY" not in json.dumps(rows)` (pins the parser's
  Request-node suppression);
- with `monkeypatch.setenv("BEA_API_KEY", "test-bea-key-1234567890")`,
  force `HttpGate` refusal and an interface mismatch on a keyed URL and
  assert `"test-bea-key" not in str(exc)` — **expected RED** until fixes
  §3.1/§3.2 land, which is the point (test-first).

## 6. Honesty labels

- Repository surfaces: scanned exhaustively (all refs, all objects incl.
  dangling; tracked + untracked + ignored tree) — claims above are
  VERIFIED by the listed commands.
- Transcript surfaces: value presence verified by count/context greps;
  full transcript contents were NOT read (privacy + redaction rule).
- BEA signup/no-revoke-revocation semantics: DOCUMENTED for issuance,
  UNVERIFIED for deactivation (no public API) — runbook step 5 says so.
- This file intentionally contains no key material beyond the 3-char
  prefix `24D`. Uncommitted by design (stage-gate discipline): the
  operator reviews then commits.
