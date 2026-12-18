# v2.4.5

Conversion performance improvements without changing attribution rules:

- Call-list badges and conversion totals resolve delayed links using explicit
  incoming promises and successful calls in their complete time span. Calls
  outside the selected reporting period and cross-phone manual links are retained.
- A partial index finds promise boundaries without scanning the complete history.
- Matching uses lightweight metadata objects and drops expired pending candidates.
- Journey pagination formats only the current 25 rows. Settings and ambiguous
  candidate permissions are fetched in batches, without per-row queries or loading
  candidate transcripts.
- Aggregates, operator totals, CSV exports, evidence, access restrictions, manual
  exclusions and reanalysis continue to use fresh data. No cross-request cache,
  new AI requests, billing changes or automatic historical reanalysis are added.

Validation: full Python suite, conversion UI checks, randomized attribution and
pruned/full-history comparisons, pagination query-count guard, additive index
migration checks. Deployment requires identical API responses and performance
measurements on an isolated production database copy, followed by a fresh backup.
