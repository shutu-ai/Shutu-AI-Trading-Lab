# NYSE cash equities rollover review, 2026-12-23

**Operational calendar extension blocked.** The deployed 62bd3fa configuration
ends on 2026-12-31 and records LICENSE_UNVERIFIED. This branch leaves it
and both frozen evidence supplies unchanged. The temporary test supply is
only a boundary fixture. It must never be installed.

## Evidence and permission

On 2026-12-23 the [NYSE hours table](https://www.nyse.com/trade/hours-calendars)
and [NYSE Group announcement](https://ir.theice.com/press/news-details/2026/NYSE-Group-Announces-2027-2028-and-2029-Holiday-and-Early-Closings-Calendar/default.aspx)
agreed on the 2027 cash equities schedule (ten full closures, one early
close on November 26, no observed closure December 31). The December 24,
2026 half-day precedes the December 28 session. January 1, 2027 is closed.

The [ICE website terms](https://www.ice.com/privacy-security-center/terms-of-use)
identify nyse.com and restrict collection, copying and compilation under
Permissible Use absent prior written permission. No applicable grant for
the operational dataset was established. The non-sensitive deployment
snapshot under artifacts/evidence/ops/2026-12-12_auth_renewal records
AUTH-A/C expiry metadata through 2027-12-31. That alone establishes neither
calendar reuse rights nor the effective daily record's date scope.

Before activation, the operator must verify a licensed source covering
storage and automated internal use, record its scope, reference, source
URL and retrieval date, and supply reviewed dates through at least the
first open after the last bar needed. Follow configs/current_calendar.yaml,
including overlap checks and an accurate license_note. Keep the authorization
and budget checks independent. Revalidate the effective SPY/QQQ daily scope
through the collection date via the authorized process. Re-run the supply
and wrapper tests against the approved version before any separate freeze.

## Collection boundary

- December 31 already needs January 4 at 14:30 UTC for next-open PIT.
  January 4 needs January 5 at 14:30 UTC. A December 31 expiry can
  certify bars only through December 30.
- Resolve before the December 31 update. Combining December 31 through
  January 4 in one request exceeds the existing three-calendar-day span
  check. Preserve that refusal and the existing request caps.
- The test suite uses a temporary fixture through January 5, synthetic
  scope records, a temporary counter and fake transport. January 5 itself
  cannot be collected with that fixture. No actual data access is proven.
