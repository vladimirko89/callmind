# CallMind v2.1.0

Based on GitHub v1.11.0 (including Beeline integration).

## Delayed conversion

- The original AI conversion result of each call remains unchanged.
- A target incoming call opens an appeal. A successful later incoming or outgoing
  call can close exactly one appeal, regardless of which operator handled it.
- Settings → Conversion: an administrator can set the attribution window to
  1–90 days. Default: **3 days / 72 hours**, measured from the original call.
- Automatic attribution first uses the callback task's completed-call link,
  then a unique open appeal with the same normalized phone. Multiple candidates
  require manual attribution from the successful call's detail page.
- Phone matching is a heuristic, not semantic proof. Shared phones and unrelated
  purchases can require correction. Managers can link explicitly, suppress
  automatic linking, or restore automatic linking. Short/hidden phone numbers
  are never matched automatically.
- Original and closing calls are linked in the call list and detail pages.
- Conversion has a separate appeal table, pagination, outcome/date/operator
  filters, source/closing operator statistics, mean conversion time and CSV export.
  Its filters are independent of legacy call-level filters.
- Source-date reports show cohort conversion (including still-open appeals).
  Conversion-date reports show completed conversions, without a misleading rate.
- Operator pages and operator dashboard have an additional appeal summary;
  existing call-level metrics, charts and old Excel exports retain their meaning.
- No additional transcription or LLM requests. Historical links are derived from
  existing analysis metadata, without altering calls or triggering notifications.

## Storage and operations

Migration `20261218_28` adds only `conversion_overrides`, storing explicit manager
decisions. Automatic links are calculated from lightweight call metadata on read,
so reanalysis, retention/deletion and window changes are reflected automatically.
The current implementation reads historical call metadata for attribution; large
installations should monitor API latency before rollout. It never loads transcripts
or audio for this calculation.

Before deployment, back up PostgreSQL and client configuration (without audio),
retain the previous application image, then apply migrations and restart only
web/worker services. Preserve `.env`, proxy configuration, database and uploads.
Check health, login, calls, conversion, and the migration head. Respect disabled
features: a 404 for an administratively disabled section is not a deployment failure.

For rollback, an old image cannot start while Alembic points at an unknown revision.
Stop web/worker, use the **new** image to stamp the previously recorded revision,
then restore the old image selection and start web/worker. For the verified upgrade
from v1.10.0, that previous revision is `20261203_26`. Migrations 27 and 28 are
additive, so their columns/table may remain, preserving data. This stamping procedure
is specific to these compatible migrations, not a general rollback technique.
Never restore the database dump automatically over newer customer activity.

Manual links outside a newly shortened window are ignored until the window allows
them again. Existing unprocessed calls are excluded until their analysis completes.

## Verification

GitHub tests and release publishing succeeded. On unagi, the application and worker
run v2.1.0, migration head is `20261218_28`, and the default attribution window is
3 days. Authenticated calls, dashboard and conversion endpoints passed. Attribution
responded in approximately 0.32 seconds on the current dataset. PostgreSQL, ASR,
Telegram proxy and Caddy container identities/start times were unchanged. Client
environment settings were preserved apart from the selected application image.
