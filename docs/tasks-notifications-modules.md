# Tasks and notifications

The application composition root supplies group and analysis-context queries.
`ApplicationServices.task_application` holds the task use cases; the task router
receives that instance explicitly. `main.py` retains the historical task handlers
and helpers through the compatibility adapter.

| Module | Responsibility |
| --- | --- |
| `app/modules/tasks/models.py` | Tasks and status history, using the shared ORM registry |
| `app/modules/tasks/constants.py` | Status groups and callback classification rules |
| `app/modules/tasks/service.py` | Transitions, callback validation/creation, automatic closure and historical cleanup |
| `app/modules/tasks/api.py` | Eight thin HTTP adapters: unchanged signatures, authentication/session dependencies and route order |
| `app/modules/tasks/application.py` | Task CRUD/bulk use cases, permissions, input validation, transactions and duplicate recovery |
| `app/modules/tasks/queries.py` | Read queries, task filtering/pagination/counts, related display data and history |
| `app/modules/tasks/payloads.py` | Existing task list, automatic-task card and history response shapes |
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

Task HTTP handlers contain no query construction or transaction work. The
application accepts an explicit user and SQLAlchemy session and can be called
without an HTTP request. Existing shared permission/transition helpers retain
their HTTPException contract; query filter errors are translated by the
application to the same 422 responses. Read queries never commit transactions.
The existing task automation service remains responsible for callback creation,
transitions, automatic closure and historical cleanup, including its shared
open-task locking and reopening checks.

The original commit/rollback boundaries and duplicate-insert recovery are kept.
Bulk operations still validate all operator permissions before applying changes;
a later reopening conflict rolls back the request session. List counters are
computed before the requested state/status filter, and legacy date/overdue
parameters remain accepted but ignored. Task deadlines remain unused in responses.

`create_router(group_operator_ids=...)` remains supported for standalone callers;
the composition root uses `create_router(application=...)`. The legacy `_task_ids`
helper forwards to the extracted validator, retaining its original import path.
The new task application is exposed through `ApplicationServices`, without
adding names to the historical `app.main` export dictionary.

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
- `tests/test_task_application.py` verifies all eight HTTP adapters with a session
  that cannot execute SQL, direct use cases, filter/count/pagination behavior,
  error precedence, bulk rollback, duplicate-insert recovery and service binding.
- Import isolation checks prohibit database connections and importing `main.py`.
- CI runs domain integration tests in separate PostgreSQL schemas.
- `tests/check_module_upgrade.py` starts from the PR's base checkout, captures
  OpenAPI, WebSocket paths, DDL/indexes from both ORM registries and fixture data,
  then verifies the new checkout on the same database. Existing task history and
  notifications survive; an old pending export and Telegram delivery complete.
  All Telegram sends use a fake transport.
- The upgrade contract also compares task list/card/history responses and
  rejected writes with the baseline. Only time-dependent age values are excluded.
- The server Docker build/import smoke test and existing UI checks remain in CI.

This upgrade check follows the actual baseline initialization path. It does not
change or repair the historical Alembic chain for fresh installations, as noted
in the foundation documentation.
