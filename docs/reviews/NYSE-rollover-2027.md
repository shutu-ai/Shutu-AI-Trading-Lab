# NYSE cash equities rollover review, 2026-12-23

## Operator decision and scope

On 2026-12-23 at 17:47 UTC+02 the operator approved storage and unattended
internal paper use of the independently generated XNYS schedule and deployment
subject to existing authority, passing checks and an idle post-close window.
The [operating configuration](../../configs/current_calendar.yaml) uses
version `xnys-4.13.4-paper-20261223-v1`. Only the version, comments and license
statement differ from the reviewed candidate. The 2026 UTC session digest
from 62bd3fa is pinned separately. Both historical evidence supplies remain
unchanged. Approval does not expand trading, data, budget or redistribution
rights. The calendar statement is OPERATOR_STATED, not exchange attestation.

## Generated candidate and provenance

[xnys-2027.candidate.yaml](xnys-2027.candidate.yaml) is an offline review
artifact. It is outside configs and marked REVIEW_ONLY and LICENSE_UNVERIFIED.
UpdateConfig refuses this marker for live collection before the CLI reserves
quota. Do not copy the review file into the operating path. The temporary
short supply is retained solely for negative boundary and scope tests.

The input is [exchange_calendars 4.13.4](https://pypi.org/project/exchange-calendars/4.13.4/)
by Gerry Manoim and contributors, retrieved 2026-12-23. The wheel SHA256 is
`81527406b14087b12d0b72b4ffed2c2a523e549aadee1f69ee9c41cefd8c1bbd`.
The [source tag](https://github.com/gerrymanoim/exchange_calendars/tree/eb6e13dbd430ab3dfc9770d19a419defa99b626f)
and wheel have identical Git blobs for LICENSE, exchange_calendar.py,
exchange_calendar_xnys.py, us_holidays.py and common_holidays.py. The wheel
declares Apache-2.0. The [license](https://github.com/gerrymanoim/exchange_calendars/blob/4.13.4/LICENSE)
and the base and XNYS module headers credit Copyright 2018 Quantopian, Inc.
Neither holidays module has a separate license header. No NOTICE file was
found in the tagged tree or wheel. Version 4.11.3 was excluded because its
wheel metadata instead declared APSL-2.0.

XNYS calculates regular closures and early closes with US holiday rules,
including pandas holiday functions (pandas 2.3.3, BSD-3-Clause). The
[US rules](https://github.com/gerrymanoim/exchange_calendars/blob/4.13.4/exchange_calendars/us_holidays.py)
credit historical NYSE closings and pandas_market_calendars PR 30.
The [XNYS module](https://github.com/gerrymanoim/exchange_calendars/blob/4.13.4/exchange_calendars/exchange_calendar_xnys.py)
also references historical material. The last ad hoc closure is 2025-01-09
and the last ad hoc early close is in 2003. The generator rejects any such
exceptions in the review period. No web calendar, historical PDF, test CSV,
market bars or existing operator dates enter the generator. Public
announcements below serve only as a separate factual comparison.

Apache-2.0 permits use of the software. Section 4 requires redistributors
of the work or derivatives to provide the license, mark modified files,
preserve applicable notices and carry relevant NOTICE content if supplied.
No upstream code or binaries are bundled here. This software grant does
not establish third-party dataset rights. The operator accepted the independent rule
calculation for this internal purpose. No additional third-party data grant
was obtained. The reference candidate remains blocked for live use.

## Reproduction

Use a disposable CPython 3.13.15 environment. Download the exact wheel
with `python -m pip download --only-binary=:all: --no-deps exchange-calendars==4.13.4`,
verify its digest above, then run the following in that environment from
the repository root. These are generation dependencies only.

```text
python -m pip install --only-binary=:all: ./exchange_calendars-4.13.4-py3-none-any.whl pandas==2.3.3 numpy==2.3.5 tzdata==2025.2 pytz==2026.6 python-dateutil==4.0.0 pyluach==2.3.0 toolz==1.2.0 korean_lunar_calendar==0.4.0
python -I scripts/generate_xnys_candidate.py
```

Expected SHA256 for LF-encoded YAML is
`c4007f5c4c0c0b07159c7c53f1285beb0a23cd38280372260b01334af372a1fc`.
The generator hashes all 733 dates and UTC opens and closes from XNYS
(including null pairs on closed days). The project calendar must reproduce
that digest, agree on all 365 overlapping dates in 2026, and give 251
sessions in 2027. January 3, 2028 supplies the following open for December
31, 2027. January 3 itself needs a further extension for daily collection.
In the normal project test environment run
`python -m pytest tests/m3_h/test_update_session.py tests/realops/test_next_trading_day.py tests/realops/production_wrapper/test_wrapper_temporal.py`.

## Evidence and permission

On 2026-12-23 the [NYSE hours table](https://www.nyse.com/trade/hours-calendars)
and [NYSE Group announcement](https://ir.theice.com/press/news-details/2026/NYSE-Group-Announces-2027-2028-and-2029-Holiday-and-Early-Closings-Calendar/default.aspx)
agreed on the 2027 cash equities schedule (ten full closures, one early
close on November 26, no observed closure December 31). The December 24,
2026 half-day precedes the December 28 session. January 1, 2027 is closed.

The [ICE website terms](https://www.ice.com/privacy-security-center/terms-of-use)
identify nyse.com and restrict collection, copying and compilation under
Permissible Use absent prior written permission. No applicable grant for
reuse of the website dataset was established. The generator does not use it.

## Existing daily authority

The sanitized authorization.scope in the COLLECTED update manifests for
20261218_043002, 20261221_043002 and 20261222_043002 agrees on
`AUTH-A-CONTINUOUS-20261130`, symbols QQQ and SPY, dates 2026-11-30
through 2027-12-31 inclusive and budget 6. Each recorded two requests.
The latest receipt is under
`updates/20261222_043002/historical_research/update_manifest.json`
with SHA256 `dedc1ac7de70ddd2762e03d4062cb6ee14025e193ae9f937f96fb4b1ddf6e23a`.
This is observed execution metadata. The existing record, date, symbol,
three-day span and per-day budget checks remain binding on every run.
January 3, 2028 is only a next-open reference outside the data grant.
No new authorization or change to a signed record is part of this PR.

## Collection boundary

- December 31 already needs January 4 at 14:30 UTC for next-open PIT.
  January 4 needs January 5 at 14:30 UTC. The prior December 31 expiry could
  certify bars only through December 30.
- Deploy before the December 31 update. Combining December 31 through
  January 4 in one request exceeds the existing three-calendar-day span
  check. Preserve that refusal and the existing request caps.
- The test suite uses the operating schedule for collection and scope tests,
  a shortened fixture for supply expiry, synthetic
  scope records, a temporary counter and fake transport. January 5 itself
  cannot be collected with that fixture. No actual data access is proven.
