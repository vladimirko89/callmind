# Question-driven research

New paid orders use `ResearchReport.pipeline_version=2`. Existing orders default
to version 1 and retain their results and lifecycle. No automatic reprocessing
or charging of old reports is performed.

There is no discovery sample and no manual category approval for version 2.
The source query is shared by price preview and snapshot insertion. Filters:
Moscow calendar dates, groups/operators, direction, per-call target/conversion,
emotion, duration, topic, upsell flags and literal transcript phrase. Only
already processed calls with transcripts qualify. Limits stay six months and
30,000 calls. The reserve is still duration / 60 * the saved price.

The existing low-priority worker dispatches bounded v2 steps. Transcripts are
snapshotted, redacted and checkpointed when first read. Calls up to 10,000
characters are assessed whole; longer calls are read in overlapping fragments
without losing their middle. All extracted evidence and contrary context are
then reconciled per call. Each external request is bounded independently of
the number of selected calls. Checkpoint evidence has a 38,000-character safety
limit: exceptional calls exceeding it explicitly fail and are refunded, never
silently truncated. A request carries at most 44,000 characters of call data;
the complete prompt must fit 72,000 characters. Whole transcriptions are not
sent to the final summary.

Evidence must match the submitted text after punctuation/case/ё normalization.
Invalid evidence is retried per call, then failed/refunded. Irrelevant and
insufficient evidence are separate completed verdicts. Successful calls can
produce multiple findings; the unique (item_id,label_key) constraint prevents
double counting per normalized subject. Canonical subject naming is instructed
in the prompt; only spelling normalization is deterministic. Semantic identity
of differently named services is not assumed. The UI discloses this limitation.

SQL aggregates count ALL saved findings, not per-batch top-N lists. The overview
shows requested top-N (up to 50), and all results are accessible with pagination.
Only bounded global aggregates and representative examples go to the final AI
summary. All evidence is inspectable via paginated source calls. Names of
operators are replaced with stable labels for summary generation and restored
locally. Completed analytics are cached as before.

The existing ledger remains authoritative. Retries/chunks/summaries do not
create additional reserve entries. Only fully processed calls count toward
partial capture; cancelled or technically failed calls are refunded using the
existing idempotency key. A completely classified report with failed narrative
summary remains ready_partial and may retry its summary without a second debit.
Each worker request increments the report generation as a fencing token, so a
late response cannot revive a cancelled/deleted job or overwrite a newer lease.

Migration 20261220_32 is additive: one version column and two research-only
tables. No call/conversion/billing/settings data migration. Downgrade refuses
to delete evidence when v2 paid orders exist.

Verification includes old research/ledger tests, per-call quote failure and
refund, in-flight cancellation, long transcript checkpoint/reconciliation,
filter/quote/snapshot identity, a 10,000-call aggregation and UI escaping.
Production deployment additionally requires a database backup, isolated clone
migration, protected-data comparison, legacy endpoint parity and health checks.
