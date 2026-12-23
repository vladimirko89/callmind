# Tasks and notifications

This continues the foundation/export extraction. `main.py` composes the routers
and supplies the remaining group and analysis-context queries. It re-exports
existing task helpers for callers that have not yet moved out of the monolith.

| Module | Responsibility |
| --- | --- |
| `app/modules/tasks/models.py` | Tasks and status history, using the shared ORM registry |
| `app/modules/tasks/constants.py` | Status groups and callback classification rules |
| `app/modules/tasks/service.py` | Transitions, callback validation/creation, automatic closure and historical cleanup |
| `app/modules/tasks/api.py` | Task CRUD, bulk changes, history and a call's automatic task |
| `app/modules/notifications/models.py` | Triggers and notifications, using the shared ORM registry |
| `app/modules/notifications/api.py` | Notification filtering, pagination and deletion |
| `app/modules/notifications/triggers.py` | Capacity checks and historical trigger evaluation |
| `app/modules/notifications/trigger_api.py` | Trigger CRUD and backfill progress API |
| `app/modules/notifications/telegram_models.py` | Existing independent Telegram ORM registry |
| `app/modules/notifications/telegram.py` | Eligibility, deduplication, message formatting, transport, retry queue and retention |
| `app/modules/notifications/telegram_api.py` | Settings, delivery history, trigger switches and worker lifecycle |
| `app/core/values.py` | Shared phone normalization, date formatting and JSON value helpers |

There are no imports of `main.py` or `globals()`/`CTX` installations in these
modules. Router factories receive group queries explicitly; historical trigger
evaluation receives the company context, system prompt and session factory.
Telegram receives its engine/session factory explicitly. Imports do not connect
to the database, create tables, start workers or send requests.

The legacy `app.notification_triggers` and `app.telegram_notifications` files
only re-export implementations for import compatibility. New code and tests
patch the implementation owner under `app.modules.notifications`.

HTTP paths, request/response shapes, authentication dependencies, permission
rules, callback prompts and table definitions are preserved. No schema migration
is introduced. Telegram's separate metadata remains separate; its tables are
initialized during application startup as before. Its router uses a lifespan
context so inclusion starts exactly one delivery worker and awaits cancellation
on shutdown. Retry limits, grace periods, cutoff dates and cleanup rules remain
unchanged. Trigger backfill still creates in-app notifications without enqueuing
historical Telegram messages.

The analysis pipeline, polling loop and startup backfill remain their existing
callers: they call the extracted task service and Telegram service. Other domains
will be migrated separately. This structural change does not claim a measured
startup performance improvement.

## Verification

- Existing tests plus standalone domain tests cover task permissions/history,
  callback closure, notification filtering, trigger backfill/deduplication,
  Telegram eligibility, delivery outcomes, configuration and worker lifecycle.
- Import isolation checks prohibit database connections and importing `main.py`.
- CI runs domain integration tests in separate PostgreSQL schemas.
- `tests/check_module_upgrade.py` starts from the PR's base checkout, captures
  OpenAPI, WebSocket paths, DDL/indexes from both ORM registries and fixture data,
  then verifies the new checkout on the same database. Existing task history and
  notifications survive; an old pending export and Telegram delivery complete.
  All Telegram sends use a fake transport.
- The server Docker build/import smoke test and existing UI checks remain in CI.

This upgrade check follows the actual baseline initialization path. It does not
change or repair the historical Alembic chain for fresh installations, as noted
in the foundation documentation.
