# Ops re-freeze deployment record — 2026-12-10 (R11 wave-2)

Sanitized in-repo record; the ops originals live under
`C:\shutu\runs\production\evidence\` and this file's sibling docs.

## What was deployed

| Item | Value |
|---|---|
| Previous frozen tree | `C:\shutu\ops_repo` @ `e3cb183` (detached, clean) |
| New frozen tree | `C:\shutu\ops_repo` @ `3f383ea` (full:
  `3f383ea538ea993743f085e6d2d0895dd9042a4b`, detached, clean) |
| Content provenance | PR #26 merge into main (11 commits wave-1 pre-merge
  already in; wave-2 commits 66c15a4..1238e0f). PR CI: run on
  `1238e0f` — ubuntu SUCCESS + windows SUCCESS; main CI run
  `48538692120` (post-merge confirmation). Merge-base tree == PR head
  tree (no intervening merges), so CI results transfer bitwise. |
| Rollback baseline | `e3cb183` — `git -C C:\shutu\ops_repo checkout
  --detach e3cb183` + restore the task action token `-ExpectedRepoSha
  e3cb183`. No data migration occurred; production state roots are
  untouched by the freeze upgrade. |
| Dependency drift | exactly one NEW pinned dep: `alpaca-py==0.45.0`
  (R10 A-line stream lock, Apache-2.0) installed into the frozen venv;
  all AUTH-C-pinned versions verified UNCHANGED (pydantic 2.14.4 /
  pydantic_core 2.50.5 / PyYAML 6.0.4 / cryptography 50.0.2 /
  tzdata 2026.6). |
| Tree cleanliness | `git status --porcelain` = 0 entries after the
  upgrade AND after the venv install (the venv is ignored; no editable
  install used — no egg-info in the tree). |

## Scheduled task (\ShutuDailyRun)

- Disabled during the upgrade (`schtasks /Change /DISABLE`,
  SUCCESS), action token updated
  `e3cb183 -> 3f383ea` keeping the 12-06 rider-approved PS7 absolute
  host, then VerifyOnly, then re-enabled after the post-merge main CI
  completed (main run 48538692120 SUCCESS; State=Ready).
- FINAL action arguments (deployment-anchored experiment start):
  `-File C:\shutu\ops_repo\scripts\run_production.ps1 -ExpectedRepoSha
  3f383ea -GroupBooksStart 2026-12-09`. The anchor is fixed AT
  DEPLOYMENT TIME deliberately: a per-run date default would move
  forward every night and permanently exclude catch-up sessions each
  run decides (the group-book recovery gap would re-open through the
  anchor itself). The books therefore accumulate from session
  2026-12-09 — the earliest session the post-deployment chain decides.
- Trigger continuity: daily 06:30 (+02:00) CalendarTrigger unchanged;
  StartWhenAvailable / IgnoreNew / P1DT6H / InteractiveToken
  unchanged.

## VerifyOnly (2026-12-10, post-upgrade)

exit 0 — all 12 preflight checks True (creds env names, creds file,
python, base snapshot, AUTH-A record, AUTH-B activation, calendar,
llm state writable, git_sha=3f383ea, repo_sha_match=True,
repo_worktree_clean=True, auth_scope_covers_target=True). Derived
target session at verification time: **2026-12-09**. No network sent,
zero writes.

## First-run expectations (recorded BEFORE the fact)

- 2026-12-11 06:30 firing: CATCHUP, collect range [2026-12-09 ..
  2026-12-10] (ONE range request per symbol, AUTH-A ≤6 unchanged),
  decision target re-derived from the merged view (expected
  2026-12-10), sessions decided oldest-first at bounded frames —
  the D-2 steady state ends in this one run.
- The pending decision from session 2026-12-08 fills at the 2026-12-09
  open during that run's first cycle — the production account's FIRST
  fill, now protected by the persisted broker event counter
  (the cross-process fill fix shipped in this freeze).
- Evidence fields new in schema v3: collect_window, r10_view,
  group_books_start.
