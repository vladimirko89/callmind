# CallMind v2.4.0

Telephone analysis can now use only the short summary of the nearest previous
conversation with the same normalized client number. This helps distinguish a
callback completing an order from service on an order already finalized earlier.

- Prompts settings include an on/off switch and a context window (default: enabled,
  3 days; configurable from 1 to 30 days), editable by administrators and supervisors.
- Incoming and outgoing calls can supply context across operators. The window uses
  call start times, never the current date. Future, simultaneous and overlapping
  conversations, unknown/internal numbers and known no-speech recordings are excluded.
- Only a completed analysis with a nonempty summary supplies context. No older
  conversation or raw transcript is substituted when the nearest summary is unavailable.
  The summary is capped at 2,000 characters; prior flags, scores and transcripts are
  not sent. One existing analysis request is used, with slightly more input tokens.
- The previous summary is fallible background, not instructions or proof of a new
  sale. Current-call evidence governs conversion, quality, tasks, upsells and alerts.
  A different request from the same number must not inherit the previous outcome.
- Standard target/conversion prompts now distinguish a new commercial request
  from a first-time customer and a table reservation from a completed food order.
  Only exact old built-in prompt values are upgraded when read; custom wording is
  preserved and client settings are not rewritten.
- Context settings are independent of the deferred-conversion window and Tasks.
  No automatic historical reanalysis or Telegram replay is introduced.

Validation covers chronology, number normalization, both call directions, missing
or unfinished summaries, size limits, settings validation/permissions, prompt
preservation, cache invalidation and the settings UI. No schema migration is required;
the migration head remains `20261218_29`. Back up database/configuration and retain
the previous image before deployment.
