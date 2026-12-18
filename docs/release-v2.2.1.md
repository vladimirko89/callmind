# CallMind v2.2.1

- Call outcome is shown immediately above customer emotional analysis. The compact
  card distinguishes the current conversation result, pending determination and
  final outcome with a link to the supporting conversation.
- Conversion replaces the appeal-history table with a paginated list of calls
  awaiting a decision, with dates, operators, deadline and an explanation.
- Only target incoming calls with an explicitly verified operator/company promise
  to call back enter waiting. Other unsuccessful calls retain their call-level result.
- A successful follow-up need not be classified as a new target lead. Client promises
  to call themselves and routine reminders do not qualify as operator promises.
- Default window: 2 days (48 hours). Existing configured values are preserved.
  The delayed-conversion settings card follows the conversion enable/disable card.
- Migration `20261218_29` stores verified callback promise/evidence independently
  of the Tasks feature. Existing AI verification already runs regardless of Tasks;
  persisting its result adds no new AI requests.
- Historical restoration uses saved verification-cache results and transcript
  evidence only. Missing historical evidence remains unknown and does not qualify
  for waiting. It does not trigger reanalysis, notifications or new tasks.
- When the window expires without success, the final negative result means no
  confirmed conversion was found within that window, not a proven client refusal.
  Its link points to the last unambiguous follow-up or the original call when none
  exists. Ambiguous successful follow-ups remain for manual resolution.

Deployment: back up database/configuration, retain previous image, migrate, run
`conversion_journeys.backfill_callback_promises(session)` with the initialized app
context, and restart only web/worker. Validate enabled sections only. For rollback
to v2.1.0, stamp revision `20261218_28` using the new image before starting the old
image (new nullable columns can remain). Do not restore an old dump over new calls.
